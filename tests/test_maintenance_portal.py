import json
import asyncio
import httpx

import pytest

from app import database, main, maintenance
from app.telephone import message
from app.telephone_jobs import process_one


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'maintenance.db'))
    monkeypatch.setenv('SARE_MAINTENANCE_LANGUAGE', 'tamil')
    monkeypatch.delenv('SARE_MAINTENANCE_ROLES_JSON', raising=False)
    pwd = maintenance.password_hash('correct horse battery staple', '01' * 16)
    monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON', json.dumps({
        'water': {'role': 'Water maintenance', 'password_hash': pwd},
        'lift': {'role': 'Lift technician', 'password_hash': pwd},
    }))
    maintenance._sessions.clear()
    maintenance._attempts.clear()
    main._chat_sessions.clear()
    database.init_db()
    yield
    maintenance._sessions.clear()


def register(category='WATER', description='Water not available in B block', duration='3 days'):
    data = main.ChatStart(description=description, language='tamil')
    candidate = main.chat_start(data)
    main.chat_review(candidate['session'], main.ChatReview(description=description, language='tamil',
        category=category, location='B Block', duration_text=duration))
    result = main.chat_confirm(candidate['session'], main.Confirmation(confirmed=True))
    return candidate['session'], result['complaint_id']


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://localhost')


async def login(c, user='water'):
    return await c.post('/maintenance/api/login', headers={'origin': 'http://localhost'},
                  json={'username': user, 'password': 'correct horse battery staple'})


class Socket:
    def __init__(self, token=None, query=b''):
        self.incoming, self.outgoing = asyncio.Queue(), asyncio.Queue()
        headers = [(b'host', b'localhost'), (b'origin', b'http://localhost')]
        if token:
            headers.append((b'cookie', f'{maintenance.COOKIE}={token}'.encode()))
        self.scope = {'type':'websocket', 'asgi':{'version':'3.0'}, 'scheme':'ws',
                      'path':'/maintenance/ws', 'raw_path':b'/maintenance/ws',
                      'query_string':query, 'headers':headers, 'client':('127.0.0.1', 123),
                      'server':('localhost', 80), 'subprotocols':[]}
        self.task = None

    async def open(self):
        await self.incoming.put({'type':'websocket.connect'})
        self.task = asyncio.create_task(main.app(self.scope, self.incoming.get, self.outgoing.put))
        return await asyncio.wait_for(self.outgoing.get(), 3)

    async def receive(self):
        value = await asyncio.wait_for(self.outgoing.get(), 3)
        assert value['type'] == 'websocket.send'
        return json.loads(value['text'])

    async def close(self):
        if not self.task.done():
            await self.incoming.put({'type':'websocket.disconnect', 'code':1000})
        await asyncio.wait_for(self.task, 3)

def all_notifications():
    with database._connect() as conn:
        return [dict(row) for row in conn.execute('select * from maintenance_notifications')]


@pytest.mark.parametrize('category,role', [
    ('WATER', 'Water maintenance'), ('LIFT', 'Lift technician'),
    ('ELECTRICAL', 'Electrician'), ('CLEANLINESS', 'Housekeeping'),
    ('PLUMBING', 'Plumber'), ('SECURITY', 'Community administrator'),
    ('OTHER', 'Community administrator'),
])
def test_registration_routing_persistence_and_mock_compatibility(setup, category, role):
    token, complaint_id = register(category)
    database.init_db()
    row, = all_notifications()
    assert row['complaint_id'] == complaint_id and row['role'] == role
    assert row['language'] == 'tamil' and row['delivery_state'] == 'QUEUED'
    assert 'வணக்கம்' in row['message'] and 'B பிளாக்கில்' in row['message']
    with pytest.raises(main.HTTPException):
        main.chat_confirm(token, main.Confirmation(confirmed=True))
    assert len(all_notifications()) == 1
    with database._connect() as conn:
        assert conn.execute('select count(*) from telephone_jobs').fetchone()[0] == 1
    assert process_one()
    with database._connect() as conn:
        assert conn.execute('select status from telephone_jobs').fetchone()[0] == 'COMPLETED'


def test_authentication_origin_authorization_and_acknowledgement(setup):
    register()
    async def run():
        async with client() as water, client() as lift:
            assert (await water.get('/maintenance/api/notifications')).status_code == 401
            assert (await water.post('/maintenance/api/login', json={'username':'water','password':'wrong'})).status_code == 403
            assert (await water.post('/maintenance/api/login', headers={'origin':'http://localhost'}, json={'username':'water','password':'wrong'})).status_code == 401
            response = await login(water)
            assert response.status_code == 200 and (await login(lift, 'lift')).status_code == 200
            assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=strict' in response.headers['set-cookie']
            rows = (await water.get('/maintenance/api/notifications')).json()
            assert len(rows) == 1 and 'access_code' not in rows[0] and 'description' not in rows[0]
            assert (await lift.get('/maintenance/api/notifications')).json() == []
            endpoint = f"/maintenance/api/notifications/{rows[0]['id']}/acknowledge"
            assert (await lift.post(endpoint, headers={'origin':'http://localhost'})).status_code == 404
            assert (await water.post(endpoint, headers={'origin':'http://evil.example'})).status_code == 403
            first = await water.post(endpoint, headers={'origin':'http://localhost'})
            second = await water.post(endpoint, headers={'origin':'http://localhost'})
            assert first.status_code == 200 and first.json() == second.json()
            assert first.json()['acknowledged_by'] == 'water'
            assert (await water.get('/maintenance/api/notifications')).json() == []
            assert all_notifications()[0]['delivery_state'] == 'ACKNOWLEDGED'
            assert database.get_complaint(rows[0]['complaint_id'])['status'] == 'ACKNOWLEDGED'
    asyncio.run(run())


def test_websocket_auth_role_isolation_live_delivery_and_reconnect(setup):
    async def run():
        anonymous = Socket()
        assert (await anonymous.open())['type'] == 'websocket.close'
        await anonymous.close()
        async with client() as water, client() as lift:
            assert (await login(water)).status_code == 200 and (await login(lift, 'lift')).status_code == 200
            water_token = water.cookies.get(maintenance.COOKIE)
            lift_token = lift.cookies.get(maintenance.COOKIE)
            rejected = Socket(water_token, b'role=Lift%20technician')
            assert (await rejected.open())['type'] == 'websocket.close'
            await rejected.close()
            register('LIFT', 'Lift broken in B block')
            ws = Socket(water_token)
            assert (await ws.open())['type'] == 'websocket.accept'
            assert (await ws.receive())['notifications'] == []
            _, complaint_id = register()
            event = await ws.receive()
            assert event['notification']['complaint_id'] == complaint_id
            assert event['notification']['role'] == 'Water maintenance'
            other = Socket(water_token)
            assert (await other.open())['type'] == 'websocket.accept'
            snapshot = await other.receive()
            notification_id = snapshot['notifications'][0]['id']
            assert (await water.post(f'/maintenance/api/notifications/{notification_id}/acknowledge', headers={'origin':'http://localhost'})).status_code == 200
            assert (await ws.receive()) == {'type':'removed', 'id':notification_id}
            assert (await other.receive()) == {'type':'removed', 'id':notification_id}
            await other.close()
            await ws.close()
            _, complaint_id = register()
            ws = Socket(water_token)
            assert (await ws.open())['type'] == 'websocket.accept'
            assert (await ws.receive())['notifications'][0]['complaint_id'] == complaint_id
            await ws.close()
            ws = Socket(lift_token)
            assert (await ws.open())['type'] == 'websocket.accept'
            assert (await ws.receive())['notifications'][0]['role'] == 'Lift technician'
            await ws.close()
            assert all_notifications()[1]['delivery_state'] == 'ACKNOWLEDGED'
            assert all_notifications()[2]['delivery_state'] == 'SENT_TO_SOCKET'
    asyncio.run(run())


def test_emergency_isolation_and_tamil_message(setup):
    register('OTHER', 'Smoke near B block')
    assert all_notifications() == []
    msg = message({'category':'WATER','location':'B Block','reported_duration_text':'3 days','description':'secret'}, 'tamil')
    assert 'தண்ணீர்' in msg or 'குடிநீர்' in msg
    assert 'B பிளாக்கில்' in msg and '3 நாட்களாக' in msg and 'secret' not in msg


def test_rollback_does_not_publish(setup):
    with pytest.raises(RuntimeError):
        with database.immediate_transaction() as conn:
            maintenance.enqueue_notification(conn, {'complaint_id':123, 'category':'WATER', 'location':'B Block'})
            raise RuntimeError('rollback')
    assert all_notifications() == []


def test_voice_adapter_uses_tamil_voice_or_reports_unavailable():
    import subprocess
    from pathlib import Path
    adapter = Path(main.STATIC_DIR) / 'maintenance_voice.js'
    script = r"""
      global.window={};
      global.SpeechSynthesisUtterance=function(text){this.text=text};
      window.SpeechSynthesisUtterance=global.SpeechSynthesisUtterance;
      let spoken=[], missing=0, voices=[{lang:'en-IN'}];
      window.speechSynthesis={getVoices:()=>voices,cancel:()=>{},speak:u=>spoken.push(u)};
      require(process.argv[1]);
      window.SareMaintenanceVoice.speak('tamil','தமிழ்',()=>missing++);
      if(missing!==1 || spoken.length) throw Error('English voice used as Tamil fallback');
      voices.push({lang:'ta-IN'});
      window.SareMaintenanceVoice.speak('tamil','தமிழ்',()=>missing++);
      if(spoken.length!==1 || spoken[0].voice.lang!=='ta-IN' || spoken[0].lang!=='ta-IN') throw Error('Tamil voice was not selected');
      spoken[0].onerror();
      if(missing!==2) throw Error('voice failure not reported');
    """
    subprocess.run(['node', '-e', script, str(adapter)], check=True, timeout=5)


def test_https_cookie_and_logout_revokes_socket(setup):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://demo.test') as c:
            bad = await c.post('/maintenance/api/login', headers={'origin':'http://demo.test'}, json={'username':'water','password':'correct horse battery staple'})
            assert bad.status_code == 403
            response = await c.post('/maintenance/api/login', headers={'origin':'https://demo.test'}, json={'username':'water','password':'correct horse battery staple'})
            assert response.status_code == 200 and 'Secure' in response.headers['set-cookie']
            token = c.cookies.get(maintenance.COOKIE)
            assert maintenance._session(token)
            assert (await c.post('/maintenance/api/logout', headers={'origin':'https://demo.test'})).status_code == 200
            assert maintenance._session(token) is None
            assert (await c.get('/maintenance/api/notifications')).status_code == 401
    asyncio.run(run())


def test_edited_emergency_never_enqueues_routine_notification(setup):
    start = main.chat_start(main.ChatStart(description='Smoke near B Block', language='english'))
    main.chat_review(start['session'], main.ChatReview(description='Water issue in B Block', language='english', category='WATER', location='B Block'))
    main.chat_confirm(start['session'], main.Confirmation(confirmed=True))
    assert all_notifications() == []
    with database._connect() as conn:
        assert conn.execute('select count(*) from telephone_jobs').fetchone()[0] == 0


def test_remembered_session_persists_expires_and_is_revoked(setup, monkeypatch):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://demo.test') as c:
            credentials={'username':'water','password':'correct horse battery staple','remember':True}
            response=await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)
            assert response.status_code==200
            cookie=response.headers['set-cookie']
            assert 'Secure' in cookie and 'HttpOnly' in cookie and 'Max-Age=604800' in cookie
            token=c.cookies.get(maintenance.COOKIE)
            with database._connect() as conn:
                row=conn.execute('select * from maintenance_remembered_sessions').fetchone()
                assert token not in tuple(str(value) for value in row)
            maintenance._sessions.clear()
            assert (await c.get('/maintenance/api/session')).status_code==200
            with database._connect() as conn:
                conn.execute('update maintenance_remembered_sessions set expires_at=0')
            assert (await c.get('/maintenance/api/session')).status_code==401
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==200
            monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON','{}')
            assert (await c.get('/maintenance/api/session')).status_code==401
    asyncio.run(run())


def test_remembered_logout_and_http_restriction(setup, monkeypatch):
    async def run():
        credentials={'username':'water','password':'correct horse battery staple','remember':True}
        async with client() as insecure:
            assert (await insecure.post('/maintenance/api/login',headers={'origin':'http://localhost'},json=credentials)).status_code==400
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='https://demo.test') as c:
            monkeypatch.setenv('SARE_MAINTENANCE_REMEMBER_DAYS','3')
            response=await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)
            assert 'Max-Age=259200' in response.headers['set-cookie']
            token=c.cookies.get(maintenance.COOKIE)
            assert (await c.post('/maintenance/api/logout',headers={'origin':'https://demo.test'})).status_code==200
            assert maintenance._session(token) is None
    asyncio.run(run())


def test_acknowledged_view_is_role_scoped_and_not_resolved(setup):
    _, complaint=register()
    async def run():
        async with client() as water, client() as lift:
            assert (await login(water)).status_code==200
            assert (await login(lift,'lift')).status_code==200
            item=(await water.get('/maintenance/api/notifications')).json()[0]
            assert (await water.post(f"/maintenance/api/notifications/{item['id']}/acknowledge",headers={'origin':'http://localhost'})).status_code==200
            rows=(await water.get('/maintenance/api/notifications?view=acknowledged')).json()
            assert len(rows)==1 and rows[0]['complaint_id']==complaint and rows[0]['acknowledged_at']
            assert (await lift.get('/maintenance/api/notifications?view=acknowledged')).json()==[]
            assert database.get_complaint(complaint)['status']=='ACKNOWLEDGED'
    asyncio.run(run())


def test_remembered_session_revoked_by_password_or_role_change(setup, monkeypatch):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='https://demo.test') as c:
            credentials={'username':'water','password':'correct horse battery staple','remember':True}
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==200
            old_token=c.cookies.get(maintenance.COOKIE)
            users=json.loads(__import__('os').environ['SARE_MAINTENANCE_USERS_JSON'])
            users['water']['role']='Lift technician'
            monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON',json.dumps(users))
            assert (await c.get('/maintenance/api/session')).status_code==401
            assert maintenance._session(old_token) is None
            users['water']['role']='Water maintenance'
            monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON',json.dumps(users))
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==200
            users['water']['password_hash']=maintenance.password_hash('different-password', '02'*16)
            monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON',json.dumps(users))
            assert (await c.get('/maintenance/api/session')).status_code==401
    asyncio.run(run())


def test_invalid_remember_duration_fails_closed(setup, monkeypatch):
    monkeypatch.setenv('SARE_MAINTENANCE_REMEMBER_DAYS','365')
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='https://demo.test') as c:
            credentials={'username':'water','password':'correct horse battery staple','remember':True}
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==503
            assert not c.cookies.get(maintenance.COOKIE)
            with database._connect() as conn:
                assert conn.execute('select count(*) from maintenance_remembered_sessions').fetchone()[0]==0
    asyncio.run(run())


def test_signing_in_again_revokes_previous_remembered_session(setup):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='https://demo.test') as c:
            credentials={'username':'water','password':'correct horse battery staple','remember':True}
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==200
            old=c.cookies.get(maintenance.COOKIE)
            assert (await c.post('/maintenance/api/login',headers={'origin':'https://demo.test'},json=credentials)).status_code==200
            assert c.cookies.get(maintenance.COOKIE)!=old
            assert maintenance._session(old) is None
    asyncio.run(run())
