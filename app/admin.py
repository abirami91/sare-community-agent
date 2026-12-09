"""Association administrator portal with a separate, role-bound session."""
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from app import database, lifecycle
from app.maintenance import verify_password, _same_origin

router=APIRouter()
COOKIE='sare_association_admin'
_sessions={}
_attempts={}


def users():
    try:
        data=json.loads(os.getenv('SARE_ASSOCIATION_ADMIN_USERS_JSON','{}'))
    except ValueError:
        return {}
    if not isinstance(data,dict):
        return {}
    return {k:v for k,v in data.items() if isinstance(k,str) and 0<len(k)<=80 and isinstance(v,dict) and isinstance(v.get('password_hash'),str)}


def require(request):
    token=request.cookies.get(COOKIE)
    session=_sessions.get(token or '')
    current=users().get(session['username']) if session else None
    if not session or session['expires']<=time.monotonic() or not current or not hmac.compare_digest(current['password_hash'],session['password_hash']):
        if token:
            _sessions.pop(token,None)
        raise HTTPException(401,'Administrator authentication required')
    return session


def origin(request):
    if not _same_origin(request):
        raise HTTPException(403,'Origin rejected')


class Login(BaseModel):
    username:str=Field(min_length=1,max_length=80)
    password:str=Field(min_length=1,max_length=512)


class Action(BaseModel):
    status: str


class Assignment(BaseModel):
    role: str


@router.get('/admin',include_in_schema=False)
async def portal():
    html=(Path(__file__).parent/'static'/'admin.html').read_text(encoding='utf-8')
    return HTMLResponse(html,headers={'Cache-Control':'no-store'})


@router.post('/admin/api/login')
async def login(data:Login,request:Request):
    origin(request)
    ip=request.client.host if request.client else 'unknown'
    now=time.monotonic()
    attempts=[v for v in _attempts.get(ip,[]) if now-v<300]
    if len(attempts)>=10:
        raise HTTPException(429,'Try again later')
    user=users().get(data.username)
    dummy='pbkdf2_sha256$310000$'+'00'*16+'$'+'00'*32
    valid=verify_password(data.password,user['password_hash'] if user else dummy)
    if not user or not valid:
        attempts.append(now);_attempts[ip]=attempts
        raise HTTPException(401,'Invalid credentials')
    _attempts.pop(ip,None)
    _sessions.pop(request.cookies.get(COOKIE),None)
    token=secrets.token_urlsafe(32)
    _sessions[token]={'username':data.username,'password_hash':user['password_hash'],'expires':now+8*60*60}
    response=JSONResponse({'username':data.username},headers={'Cache-Control':'no-store'})
    response.set_cookie(COOKIE,token,httponly=True,secure=request.url.scheme=='https',samesite='strict',path='/admin')
    return response


@router.post('/admin/api/logout')
async def logout(request:Request):
    origin(request)
    _sessions.pop(request.cookies.get(COOKIE),None)
    response=JSONResponse({'ok':True});response.delete_cookie(COOKIE,path='/admin');return response


@router.get('/admin/api/session')
async def session(request:Request):
    return JSONResponse({'username':require(request)['username']},headers={'Cache-Control':'no-store'})


def records():
    with database._connect() as conn:
        rows=conn.execute('''SELECT id AS complaint_id,category,location,block,reported_duration_text AS duration,
            COALESCE(original_transcript,source_text,description) AS original_description,maintenance_role,
            status,created_at,updated_at,work_completed_at FROM complaints ORDER BY id DESC''').fetchall()
        result=[]
        for row in rows:
            item=dict(row)
            raw=conn.execute('SELECT * FROM complaints WHERE id=?',(item['complaint_id'],)).fetchone()
            item['status']=lifecycle.effective(conn,raw)
            result.append(item)
        return result


@router.get('/admin/api/dashboard')
async def dashboard(request:Request):
    require(request)
    rows=records(); counts={key:0 for key in ('REGISTERED','ASSIGNED','ACKNOWLEDGED','IN_PROGRESS','RESOLVED','CLOSED')};categories={};blocks={}
    for row in rows:
        counts[row['status']]=counts.get(row['status'],0)+1
        categories[row['category']]=categories.get(row['category'],0)+1
        block=row['block'] or row['location'] or 'Not provided';blocks[block]=blocks.get(block,0)+1
    with database._connect() as conn:
        activity=[dict(r) for r in conn.execute('SELECT complaint_id,event,actor,actor_role,created_at,from_value,to_value FROM complaint_status_history ORDER BY id DESC LIMIT 20')]
    return JSONResponse({'total':len(rows),'unacknowledged':counts['REGISTERED']+counts['ASSIGNED'],'counts':counts,'categories':categories,'blocks':blocks,'activity':activity,'roles':lifecycle.roles()},headers={'Cache-Control':'no-store'})


@router.get('/admin/api/complaints')
async def complaints(request:Request):
    require(request);return JSONResponse(records(),headers={'Cache-Control':'no-store'})


@router.get('/admin/api/complaints/{complaint_id}/history')
async def history(complaint_id:int,request:Request):
    require(request)
    with database._connect() as conn:
        if not conn.execute('SELECT 1 FROM complaints WHERE id=?',(complaint_id,)).fetchone():
            raise HTTPException(404,'Complaint not found')
        rows=[dict(r) for r in conn.execute('SELECT event,actor,actor_role,created_at,from_value,to_value,comment FROM complaint_status_history WHERE complaint_id=? ORDER BY created_at,id',(complaint_id,))]
    return JSONResponse(rows,headers={'Cache-Control':'no-store'})


@router.post('/admin/api/complaints/{complaint_id}/status')
async def status(complaint_id:int,data:Action,request:Request):
    origin(request);user=require(request)
    with database.immediate_transaction() as conn:
        value=lifecycle.transition(conn,complaint_id,data.status,user['username'],admin=True)
    return {'status':value}


@router.post('/admin/api/complaints/{complaint_id}/assignment')
async def assign(complaint_id:int,data:Assignment,request:Request):
    origin(request);user=require(request)
    return lifecycle.reassign(complaint_id,data.role,user['username'])
