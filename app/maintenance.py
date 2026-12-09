"""Maintenance portal: transactional outbox and short-lived, role-bound sessions."""
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlsplit
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from app import database
from app.telephone import DEFAULT_ROLES, assignment, message, routine_safe

router = APIRouter()
COOKIE = 'sare_maintenance_session'
SESSION_SECONDS = 8 * 60 * 60
ALL_TEAMS = 'All maintenance teams'
_sessions = {}
_attempts = {}


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 310000).hex()
    return f'pbkdf2_sha256$310000${salt}${digest}'


def verify_password(password, encoded):
    try:
        kind, rounds, salt, digest = encoded.split('$')
        if kind != 'pbkdf2_sha256' or rounds != '310000' or len(salt) != 32 or len(digest) != 64:
            return False
        return hmac.compare_digest(password_hash(password, salt), encoded)
    except (ValueError, TypeError, AttributeError):
        return False


def users():
    try:
        data = json.loads(os.getenv('SARE_MAINTENANCE_USERS_JSON', '{}'))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    valid_roles = set(DEFAULT_ROLES.values()) | {assignment(category) for category in DEFAULT_ROLES} | {ALL_TEAMS}
    return {name: value for name, value in data.items()
            if isinstance(name, str) and 0 < len(name) <= 80 and isinstance(value, dict)
            and value.get('role') in valid_roles and isinstance(value.get('password_hash'), str)}


def _same_origin(scope):
    origin = scope.headers.get('origin', '')
    try:
        parsed = urlsplit(origin)
        host = scope.headers.get('host', '')
        expected_scheme = 'https' if scope.url.scheme in ('https', 'wss') else 'http'
        return (parsed.scheme == expected_scheme and parsed.netloc.lower() == host.lower()
                and not parsed.path and not parsed.query and not parsed.fragment
                and (parsed.scheme == 'https' or parsed.hostname in ('localhost', '127.0.0.1', '::1')))
    except ValueError:
        return False


def _session(token):
    if not token:
        return None
    session = _sessions.get(token)
    remembered = False
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    if session is None:
        with database._connect() as conn:
            row = conn.execute('SELECT username, role, credential_fingerprint, expires_at FROM maintenance_remembered_sessions WHERE token_hash=?', (token_hash,)).fetchone()
        if row is None:
            return None
        session = dict(row)
        remembered = True
    expired = (session['expires_at'] <= time.time()) if remembered else (session['expires'] <= time.monotonic())
    current = users().get(session['username'])
    fingerprint = hashlib.sha256(current['password_hash'].encode()).hexdigest() if current else ''
    expected = session['credential_fingerprint'] if remembered else hashlib.sha256(session['password_hash'].encode()).hexdigest()
    if expired or not current or current['role'] != session['role'] or not hmac.compare_digest(fingerprint, expected):
        _sessions.pop(token, None)
        if remembered:
            with database._connect() as conn:
                conn.execute('DELETE FROM maintenance_remembered_sessions WHERE token_hash=?', (token_hash,))
        return None
    return session


def remembered_seconds():
    try:
        days = int(os.getenv('SARE_MAINTENANCE_REMEMBER_DAYS', '7'))
    except ValueError:
        raise HTTPException(503, 'Remembered sessions unavailable')
    if not 1 <= days <= 30:
        raise HTTPException(503, 'Remembered sessions unavailable')
    return days * 24 * 60 * 60


def require_session(request):
    session = _session(request.cookies.get(COOKIE))
    if not session:
        raise HTTPException(401, 'Authentication required')
    return session


def notification_role(notification_id, session):
    if session['role'] != ALL_TEAMS:
        return session['role']
    with database._connect() as conn:
        row = conn.execute('SELECT role FROM maintenance_notifications WHERE id=?', (notification_id,)).fetchone()
    return row['role'] if row else ''


def complaint_role(conn, complaint_id, session):
    if session['role'] != ALL_TEAMS:
        return session['role']
    row = conn.execute('SELECT maintenance_role FROM complaints WHERE id=?', (complaint_id,)).fetchone()
    return row['maintenance_role'] if row else None


def enqueue_notification(conn, complaint):
    """Called in the same transaction as confirmation, never before commit."""
    if not routine_safe(complaint.get('description'), complaint.get('source_text'), complaint.get('original_transcript')):
        return
    language = os.getenv('SARE_MAINTENANCE_LANGUAGE', 'english').lower()
    if language not in ('tamil', 'english'):
        language = 'english'
    cursor = conn.execute('''INSERT OR IGNORE INTO maintenance_notifications
        (complaint_id, role, language, message, created_at)
        VALUES (?, ?, ?, ?, ?)''',
        (complaint['complaint_id'], assignment(complaint['category']), language,
         message(complaint, language), database.utc_now()))
    if cursor.rowcount:
        from app.tts import queue_new
        queue_new(conn, cursor.lastrowid)


def pending(role, acknowledged=False):
    with database._connect() as conn:
        rows = conn.execute('''SELECT n.id, n.complaint_id, n.role,
            n.language, n.message, n.created_at, n.delivery_state, n.acknowledged_at,
            c.category, c.location, c.reported_duration_text AS duration, c.status AS complaint_status, c.work_completed_at, c.updated_at AS assignment_revision,
            c.description AS _description, c.source_text AS _source, c.original_transcript AS _transcript,
            c.routine_notification_blocked AS _blocked
            FROM maintenance_notifications n JOIN complaints c ON c.id=n.complaint_id
            WHERE (n.role=? OR ?=?) AND c.maintenance_role=n.role AND (n.acknowledged_at IS NOT NULL)=? ORDER BY n.id DESC''', (role, role, ALL_TEAMS, int(acknowledged))).fetchall()
    result=[]
    for row in rows:
        item=dict(row)
        blocked=item.pop('_blocked')
        safe=routine_safe(item.pop('_description'),item.pop('_source'),item.pop('_transcript'))
        if blocked != 1 and safe:
            result.append(item)
    return result


def mark_sent(notification_id, role):
    with database._connect() as conn:
        conn.execute("""UPDATE maintenance_notifications SET delivery_state='SENT_TO_SOCKET'
            WHERE id=? AND role=? AND acknowledged_at IS NULL AND delivery_state='QUEUED'""",
            (notification_id, role))


def acknowledge(notification_id, session):
    from app.lifecycle import transition
    role = notification_role(notification_id, session)
    with database.immediate_transaction() as conn:
        row = conn.execute('SELECT complaint_id FROM maintenance_notifications WHERE id=? AND role=?', (notification_id, role)).fetchone()
        if row is None:
            raise HTTPException(404, 'Notification not found')
        transition(conn, row['complaint_id'], 'ACKNOWLEDGED', session['username'], role)
        return dict(conn.execute('SELECT id, acknowledged_at, acknowledged_by FROM maintenance_notifications WHERE id=?', (notification_id,)).fetchone())


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=512)
    remember: bool = False


@router.get('/maintenance', include_in_schema=False)
async def portal():
    with open(os.path.join(os.path.dirname(__file__), 'static', 'maintenance.html'), encoding='utf-8') as file:
        html = file.read()
    return HTMLResponse(html, headers={'Cache-Control': 'no-store'})


@router.post('/maintenance/api/login')
async def login(request: Request, credentials: Login):
    if not _same_origin(request):
        raise HTTPException(403, 'Origin rejected')
    client = request.client.host if request.client else 'unknown'
    now = time.monotonic()
    attempts = [t for t in _attempts.get(client, []) if now - t < 300]
    if len(attempts) >= 10:
        raise HTTPException(429, 'Try again later')
    user = users().get(credentials.username)
    # Use the same expensive check for unknown accounts.
    dummy = 'pbkdf2_sha256$310000$' + '00' * 16 + '$' + '00' * 32
    valid = verify_password(credentials.password, user['password_hash'] if user else dummy)
    if not user or not valid:
        attempts.append(now)
        _attempts[client] = attempts
        raise HTTPException(401, 'Invalid credentials')
    _attempts.pop(client, None)
    if credentials.remember and request.url.scheme != 'https':
        raise HTTPException(400, 'Remembering a device requires HTTPS')
    max_age = remembered_seconds() if credentials.remember else None
    old_token = request.cookies.get(COOKIE)
    if old_token:
        _sessions.pop(old_token, None)
        with database._connect() as conn:
            conn.execute('DELETE FROM maintenance_remembered_sessions WHERE token_hash=?',
                         (hashlib.sha256(old_token.encode()).hexdigest(),))
    token = secrets.token_urlsafe(32)
    response = JSONResponse({'username': credentials.username, 'role': user['role']})
    if credentials.remember:
        fingerprint = hashlib.sha256(user['password_hash'].encode()).hexdigest()
        with database._connect() as conn:
            conn.execute('DELETE FROM maintenance_remembered_sessions WHERE expires_at<=?', (time.time(),))
            conn.execute('INSERT INTO maintenance_remembered_sessions VALUES (?, ?, ?, ?, ?)',
                (hashlib.sha256(token.encode()).hexdigest(), credentials.username, user['role'], fingerprint, time.time() + max_age))
        response.set_cookie(COOKIE, token, max_age=max_age, httponly=True, secure=True, samesite='strict', path='/maintenance')
    else:
        _sessions[token] = {'username': credentials.username, 'role': user['role'],
                            'password_hash': user['password_hash'], 'expires': now + SESSION_SECONDS}
        response.set_cookie(COOKIE, token, httponly=True, secure=request.url.scheme == 'https', samesite='strict', path='/maintenance')
    response.headers['Cache-Control'] = 'no-store'
    return response


@router.post('/maintenance/api/logout')
async def logout(request: Request):
    if not _same_origin(request):
        raise HTTPException(403, 'Origin rejected')
    token = request.cookies.get(COOKIE)
    _sessions.pop(token, None)
    if token:
        with database._connect() as conn:
            conn.execute('DELETE FROM maintenance_remembered_sessions WHERE token_hash=?', (hashlib.sha256(token.encode()).hexdigest(),))
    response = JSONResponse({'ok': True})
    response.delete_cookie(COOKIE, path='/maintenance')
    return response


@router.get('/maintenance/api/session')
async def session_info(request: Request):
    session = require_session(request)
    return JSONResponse({'username': session['username'], 'role': session['role']}, headers={'Cache-Control': 'no-store'})


@router.get('/maintenance/api/notifications')
async def notifications(request: Request, view: Literal['new', 'acknowledged'] = 'new'):
    rows = pending(require_session(request)['role'], acknowledged=(view == 'acknowledged'))
    return JSONResponse(rows, headers={'Cache-Control': 'no-store'})


@router.post('/maintenance/api/notifications/{notification_id}/acknowledge')
async def acknowledge_route(notification_id: int, request: Request):
    if not _same_origin(request):
        raise HTTPException(403, 'Origin rejected')
    return acknowledge(notification_id, require_session(request))



class WorkAction(BaseModel):
    action: Literal['IN_PROGRESS', 'WORK_COMPLETED', 'RESOLVED']
    comment: str | None = Field(default=None, max_length=2000)


@router.post('/maintenance/api/complaints/{complaint_id}/work')
async def update_work(complaint_id: int, data: WorkAction, request: Request):
    if not _same_origin(request):
        raise HTTPException(403, 'Origin rejected')
    session = require_session(request)
    from app.lifecycle import transition
    with database.immediate_transaction() as conn:
        status = transition(conn, complaint_id, data.action, session['username'], complaint_role(conn, complaint_id, session), comment=data.comment)
    return {'status': status, 'action': data.action}


@router.post('/maintenance/api/notifications/{notification_id}/audio/start')
async def start_audio(notification_id: int, request: Request):
    if not _same_origin(request):
        raise HTTPException(403, 'Origin rejected')
    from app import tts
    session = require_session(request)
    result = tts.schedule(notification_id, notification_role(notification_id, session))
    if result is None:
        raise HTTPException(404, 'Notification not found')
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.get('/maintenance/api/notifications/{notification_id}/audio/status')
async def audio_status(notification_id: int, request: Request):
    from app import tts
    session = require_session(request)
    result = tts.status(notification_id, notification_role(notification_id, session))
    if result is None:
        raise HTTPException(404, 'Notification not found')
    return JSONResponse(result, headers={'Cache-Control': 'no-store'})


@router.get('/maintenance/api/notifications/{notification_id}/audio')
async def notification_audio(notification_id: int, request: Request):
    from app import tts
    session = require_session(request)
    result = tts.status(notification_id, notification_role(notification_id, session), include_audio=True)
    if result is None:
        raise HTTPException(404, 'Notification not found')
    audio = result.pop('audio', None)
    if result['state'] != 'READY' or audio is None:
        return JSONResponse(result, status_code=202 if result['state'] in ('QUEUED', 'PROCESSING') else 409,
                            headers={'Cache-Control': 'no-store'})
    return Response(content=audio, media_type='audio/mpeg', headers={'Cache-Control': 'private, no-store',
                    'X-Content-Type-Options': 'nosniff'})

@router.websocket('/maintenance/ws')
async def websocket_notifications(websocket: WebSocket):
    token = websocket.cookies.get(COOKIE)
    session = _session(token)
    if not session or not _same_origin(websocket) or 'role' in websocket.query_params:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    sent = set()
    sent_versions = {}
    acknowledged_signature = None
    initial = True
    try:
        while True:
            if not _session(token):
                await websocket.close(code=1008)
                return
            # Each session reads committed rows only. A reconnect starts with a fresh snapshot.
            rows = pending(session['role'])
            active = {row['id'] for row in rows}
            if initial:
                await websocket.send_json({'type': 'snapshot', 'notifications': rows})
                sent.update(active)
                sent_versions.update({row['id']: row['assignment_revision'] for row in rows})
                for row in rows:
                    mark_sent(row['id'], row['role'])
                initial = False
            for removed_id in sent - active:
                await websocket.send_json({'type': 'removed', 'id': removed_id})
            sent.intersection_update(active)
            sent_versions = {key: value for key, value in sent_versions.items() if key in active}
            for row in rows:
                if row['id'] not in sent or sent_versions.get(row['id']) != row['assignment_revision']:
                    await websocket.send_json({'type': 'notification', 'notification': row})
                    sent.add(row['id'])
                    sent_versions[row['id']] = row['assignment_revision']
                    mark_sent(row['id'], row['role'])
            ack_rows = pending(session['role'], acknowledged=True)
            signature = tuple((row['id'], row['complaint_status'], row['work_completed_at']) for row in ack_rows)
            if acknowledged_signature is not None and signature != acknowledged_signature:
                await websocket.send_json({'type': 'acknowledged_changed'})
            acknowledged_signature = signature
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=1.0)
            except asyncio.TimeoutError:
                pass
    except WebSocketDisconnect:
        pass
