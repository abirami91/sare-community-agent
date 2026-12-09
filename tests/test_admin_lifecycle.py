import asyncio
import json
import httpx
import pytest
from app import admin, database, main, maintenance


@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setattr(database,'DB_PATH',str(tmp_path/'test.db'))
    monkeypatch.setenv('SARE_TTS_ENABLED','false')
    pwd=maintenance.password_hash('correct horse battery staple','01'*16)
    monkeypatch.setenv('SARE_ASSOCIATION_ADMIN_USERS_JSON',json.dumps({'admin':{'password_hash':pwd}}))
    monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON',json.dumps({'water':{'role':'Water maintenance','password_hash':pwd},'lift':{'role':'Lift technician','password_hash':pwd}}))
    database.init_db();admin._sessions.clear();admin._attempts.clear();maintenance._sessions.clear();maintenance._attempts.clear();main._chat_sessions.clear()


def register(text='B Block water is broken'):
    c=main.chat_start(main.ChatStart(description=text,language='english'))
    main.chat_review(c['session'],main.ChatReview(description=text,language='english',category='WATER',location='B Block'))
    result=main.chat_confirm(c['session'],main.Confirmation(confirmed=True))
    with database._connect() as conn:
        row=conn.execute('select * from maintenance_notifications where complaint_id=?',(result['complaint_id'],)).fetchone()
    return result, dict(row) if row else None


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),base_url='http://localhost')


async def login(c,path,user):
    return await c.post(path,headers={'origin':'http://localhost'},json={'username':user,'password':'correct horse battery staple'})


def test_admin_role_isolation_lifecycle_tracking_and_stats(setup):
    result,n=register();cid=result['complaint_id'];headers={'origin':'http://localhost'}
    async def run():
        async with client() as admin_client,client() as worker:
            assert (await worker.get('/admin/api/dashboard')).status_code==401
            assert (await login(worker,'/maintenance/api/login','water')).status_code==200
            assert (await worker.get('/admin/api/dashboard')).status_code==401
            assert (await login(admin_client,'/admin/api/login','water')).status_code==401
            assert (await login(admin_client,'/admin/api/login','admin')).status_code==200
            assert (await admin_client.get('/maintenance/api/notifications')).status_code==401
            assert (await worker.post(f'/admin/api/complaints/{cid}/status',headers=headers,json={'status':'RESOLVED'})).status_code==401
            assert (await admin_client.post(f'/admin/api/complaints/{cid}/status',headers={'origin':'http://evil'},json={'status':'RESOLVED'})).status_code==403
            listing=(await admin_client.get('/admin/api/complaints')).json()
            assert len(listing)==1 and 'access_code' not in listing[0] and 'token_hash' not in listing[0]
            initial=(await admin_client.get('/admin/api/dashboard')).json()
            assert initial['total']==1 and initial['unacknowledged']==1 and initial['categories']['WATER']==1
            assert (await admin_client.post(f'/admin/api/complaints/{cid}/status',headers=headers,json={'status':'CLOSED'})).status_code==409
            ack=f"/maintenance/api/notifications/{n['id']}/acknowledge"
            assert (await worker.post(ack,headers=headers)).status_code==200
            assert (await worker.post(ack,headers=headers)).status_code==200
            work=f'/maintenance/api/complaints/{cid}/work'
            assert (await worker.post(work,headers=headers,json={'action':'WORK_COMPLETED'})).status_code==409
            assert (await worker.post(work,headers=headers,json={'action':'IN_PROGRESS'})).status_code==200
            assert main.chat_track(main.TrackingRequest(complaint_id=cid,access_code=result['access_code']))['status']=='IN_PROGRESS'
            assert (await admin_client.post(f'/admin/api/complaints/{cid}/status',headers=headers,json={'status':'RESOLVED'})).status_code==409
            assert (await worker.post(work,headers=headers,json={'action':'WORK_COMPLETED'})).status_code==200
            assert (await worker.post(work,headers=headers,json={'action':'WORK_COMPLETED'})).status_code==200
            assert (await admin_client.post(f'/admin/api/complaints/{cid}/status',headers=headers,json={'status':'RESOLVED'})).status_code==200
            assert (await admin_client.post(f'/admin/api/complaints/{cid}/status',headers=headers,json={'status':'CLOSED'})).status_code==200
            assert main.chat_track(main.TrackingRequest(complaint_id=cid,access_code=result['access_code']))['status']=='CLOSED'
            dashboard=(await admin_client.get('/admin/api/dashboard')).json()
            assert dashboard['counts']['CLOSED']==1
            history=(await admin_client.get(f'/admin/api/complaints/{cid}/history')).json()
            assert [x['event'] for x in history]==['REGISTERED','ASSIGNED','ACKNOWLEDGED','IN_PROGRESS','WORK_COMPLETED','RESOLVED','CLOSED']
            assert all(x['created_at'] for x in history)
    asyncio.run(run())


def test_reassignment_authorization_and_no_duplicate(setup):
    result,n=register();cid=result['complaint_id'];headers={'origin':'http://localhost'}
    async def run():
        async with client() as a,client() as water,client() as lift:
            await login(a,'/admin/api/login','admin');await login(water,'/maintenance/api/login','water');await login(lift,'/maintenance/api/login','lift')
            url=f'/admin/api/complaints/{cid}/assignment'
            assert (await a.post(url,headers=headers,json={'role':'Lift technician'})).status_code==200
            assert (await a.post(url,headers=headers,json={'role':'Lift technician'})).status_code==200
            assert (await water.post(f"/maintenance/api/notifications/{n['id']}/acknowledge",headers=headers)).status_code==404
            assert (await water.get(f"/maintenance/api/notifications/{n['id']}/audio")).status_code==404
            assert len((await lift.get('/maintenance/api/notifications')).json())==1
            assert (await lift.post(f"/maintenance/api/notifications/{n['id']}/acknowledge",headers=headers)).status_code==200
            history=(await a.get(f'/admin/api/complaints/{cid}/history')).json()
            assert sum(h['event']=='REASSIGNED' for h in history)==1
            with database._connect() as conn:
                assert conn.execute('select count(*) from maintenance_notifications').fetchone()[0]==1
                assert conn.execute('select count(*) from telephone_jobs').fetchone()[0]==1
    asyncio.run(run())


def test_emergency_cannot_be_reassigned(setup):
    result,n=register('Smoke near B Block');assert n is None
    async def run():
        async with client() as a:
            await login(a,'/admin/api/login','admin')
            assert (await a.post(f"/admin/api/complaints/{result['complaint_id']}/assignment",headers={'origin':'http://localhost'},json={'role':'Lift technician'})).status_code==409
    asyncio.run(run())


def test_legacy_migration_preserves_rows_and_has_no_invented_history(tmp_path,monkeypatch):
    import sqlite3
    path=str(tmp_path/'legacy.db')
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE complaints (id INTEGER PRIMARY KEY, category TEXT NOT NULL, location TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL)')
        conn.execute("INSERT INTO complaints VALUES (5,'WATER','B Block','water unavailable','OPEN')")
    monkeypatch.setattr(database,'DB_PATH',path)
    database.init_db();database.init_db()
    with database._connect() as conn:
        row=conn.execute('select * from complaints where id=5').fetchone()
        assert row['description']=='water unavailable' and row['created_at'] is None
        assert conn.execute('select count(*) from complaint_status_history').fetchone()[0]==0
        from app.lifecycle import effective
        assert effective(conn,row)=='REGISTERED'


def test_reassignment_preserves_original_recorded_timestamps(setup):
    result,n=register();cid=result['complaint_id'];headers={'origin':'http://localhost'}
    async def run():
        async with client() as a,client() as worker:
            await login(a,'/admin/api/login','admin');await login(worker,'/maintenance/api/login','water')
            await worker.post(f"/maintenance/api/notifications/{n['id']}/acknowledge",headers=headers)
            await worker.post(f'/maintenance/api/complaints/{cid}/work',headers=headers,json={'action':'IN_PROGRESS'})
            before=database.get_complaint(cid)
            assert (await a.post(f'/admin/api/complaints/{cid}/assignment',headers=headers,json={'role':'Lift technician'})).status_code==200
            after=database.get_complaint(cid)
            assert after['acknowledged_at']==before['acknowledged_at']
            assert after['work_started_at']==before['work_started_at']
            assert after['status']=='OPEN'
    asyncio.run(run())


def test_reassignment_preserves_recorded_legacy_notification_ack(setup):
    result,n=register();cid=result['complaint_id']
    timestamp='2025-01-02T03:04:05+00:00'
    with database._connect() as conn:
        conn.execute('UPDATE maintenance_notifications SET acknowledged_at=?, acknowledged_by=? WHERE id=?',(timestamp,'old-team',n['id']))
    async def run():
        async with client() as a:
            await login(a,'/admin/api/login','admin')
            assert (await a.post(f'/admin/api/complaints/{cid}/assignment',headers={'origin':'http://localhost'},json={'role':'Lift technician'})).status_code==200
            history=(await a.get(f'/admin/api/complaints/{cid}/history')).json()
            saved=[h for h in history if h['event']=='NOTIFICATION_ACKNOWLEDGED']
            assert len(saved)==1 and saved[0]['created_at']==timestamp and saved[0]['actor']=='old-team'
    asyncio.run(run())
