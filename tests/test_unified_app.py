import asyncio
import json
import httpx
from app import admin, database, main, maintenance


def test_unified_workflow_and_role_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'unified.db'))
    database.init_db()
    main._chat_sessions.clear(); admin._sessions.clear(); maintenance._sessions.clear()
    admin_hash = maintenance.password_hash('admin-test-password')
    worker_hash = maintenance.password_hash('worker-test-password')
    restricted_hash = maintenance.password_hash('restricted-test-password')
    monkeypatch.setenv('SARE_ASSOCIATION_ADMIN_USERS_JSON', json.dumps({'admin': {'password_hash': admin_hash}}))
    monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON', json.dumps({
        'worker': {'role': maintenance.ALL_TEAMS, 'password_hash': worker_hash},
        'water': {'role': 'Water maintenance', 'password_hash': restricted_hash}}))

    async def exercise():
        transport = httpx.ASGITransport(app=main.app)
        origin = {'origin': 'http://localhost'}
        async with httpx.AsyncClient(transport=transport, base_url='http://localhost') as resident, \
                   httpx.AsyncClient(transport=transport, base_url='http://localhost') as manager, \
                   httpx.AsyncClient(transport=transport, base_url='http://localhost') as worker, \
                   httpx.AsyncClient(transport=transport, base_url='http://localhost') as water:
            home = await resident.get('/')
            assert home.status_code == 200
            assert all(text in home.text for text in ('Register a complaint', 'Track my complaint', 'Staff login'))
            assert (await resident.get('/resident')).status_code == 200
            assert (await resident.get('/staff')).status_code == 200
            start = (await resident.post('/chat/sessions', json={'description':'B Block lift is broken', 'language':'english'})).json()
            review = await resident.put('/chat/sessions/'+start['session'], json={'description':start['original_description'], 'language':'english','category':'LIFT','location':'B Block'})
            assert review.status_code == 200
            created = (await resident.post('/chat/sessions/'+start['session']+'/confirm', json={'confirmed':True})).json()
            cid, code = created['complaint_id'], created['access_code']
            assert (await resident.post('/chat/track', json={'complaint_id':cid,'access_code':'wrong'})).status_code == 404
            assert (await resident.get('/admin/api/complaints')).status_code == 401
            assert (await manager.post('/staff/api/login', headers=origin, json={'username':'admin','password':'wrong'})).status_code == 401
            logged = await manager.post('/staff/api/login', headers=origin, json={'username':'admin','password':'admin-test-password'})
            assert logged.status_code == 200 and logged.json()['destination'] == '/admin'
            assert (await manager.post(f'/admin/api/complaints/{cid}/assignment', headers=origin, json={'role':'Lift technician'})).status_code == 200
            logged = await worker.post('/staff/api/login', headers=origin, json={'username':'worker','password':'worker-test-password'})
            assert logged.status_code == 200 and logged.json()['destination'] == '/maintenance'
            assert (await worker.get('/admin/api/complaints')).status_code == 401
            await water.post('/staff/api/login', headers=origin, json={'username':'water','password':'restricted-test-password'})
            assert (await water.get('/maintenance/api/notifications')).json() == []
            notifications = (await worker.get('/maintenance/api/notifications')).json()
            notice = next(x for x in notifications if x['complaint_id']==cid)
            assert (await water.post(f'/maintenance/api/notifications/{notice["id"]}/acknowledge', headers=origin)).status_code == 404
            assert (await worker.post(f'/maintenance/api/notifications/{notice["id"]}/acknowledge', headers=origin)).status_code == 200
            assert (await worker.post(f'/maintenance/api/complaints/{cid}/work', headers=origin, json={'action':'IN_PROGRESS'})).status_code == 200
            assert (await worker.post(f'/maintenance/api/complaints/{cid}/work', headers=origin, json={'action':'RESOLVED','comment':'Repaired the lift'})).json()['status'] == 'RESOLVED'
            assert (await resident.post('/chat/track', json={'complaint_id':cid,'access_code':code})).json()['status'] == 'RESOLVED'
            history = (await manager.get(f'/admin/api/complaints/{cid}/history')).json()
            assert any(row['comment'] == 'Repaired the lift' for row in history)
            database.init_db()
            assert (await resident.post('/chat/track', json={'complaint_id':cid,'access_code':code})).json()['status'] == 'RESOLVED'
            assert (await worker.post('/maintenance/api/logout', headers=origin)).status_code == 200
            assert (await worker.get('/maintenance/api/session')).status_code == 401
    asyncio.run(exercise())
