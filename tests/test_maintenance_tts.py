import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from app import database, main, maintenance, tts
from google.api_core.exceptions import DeadlineExceeded


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'tts.db'))
    monkeypatch.setenv('SARE_MAINTENANCE_LANGUAGE', 'tamil')
    monkeypatch.setenv('SARE_TTS_ENABLED', 'true')
    monkeypatch.setenv('SARE_TTS_MODE', 'mock')
    for key in ('SARE_TTS_DAILY_CHAR_LIMIT', 'SARE_TTS_MONTHLY_CHAR_LIMIT', 'SARE_TTS_TAMIL_VOICE', 'SARE_TTS_SPEAKING_RATE'):
        monkeypatch.delenv(key, raising=False)
    pwd = maintenance.password_hash('correct horse battery staple', '01' * 16)
    monkeypatch.setenv('SARE_MAINTENANCE_USERS_JSON', json.dumps({
        'water': {'role':'Water maintenance','password_hash':pwd},
        'lift': {'role':'Lift technician','password_hash':pwd}}))
    maintenance._sessions.clear()
    maintenance._attempts.clear()
    main._chat_sessions.clear()
    database.init_db()


def register():
    text = 'B block la thanni 3 naala varla'
    session = main.chat_start(main.ChatStart(description=text, language='tamil'))
    main.chat_review(session['session'], main.ChatReview(description=text, language='tamil', category='WATER', location='B Block', duration_text='3 days'))
    result = main.chat_confirm(session['session'], main.Confirmation(confirmed=True))
    with database._connect() as conn:
        notification = conn.execute('select * from maintenance_notifications where complaint_id=?', (result['complaint_id'],)).fetchone()
    return dict(notification)


def usage():
    with database._connect() as conn:
        return [dict(row) for row in conn.execute('select * from tts_usage_daily')]


def test_automatic_job_is_durable_and_mock_mp3_cached(setup):
    item = register()
    assert tts.status(item['id'], item['role'])['state'] == 'QUEUED'
    database.init_db()
    assert tts.process_one()
    database.init_db()
    first = tts.status(item['id'], item['role'], include_audio=True)
    assert first['state'] == 'READY' and first['audio'].startswith(b'ID3')
    assert tts.schedule(item['id'], item['role'])['state'] == 'READY'
    assert not tts.process_one()
    assert len(usage()) == 1 and usage()[0]['request_count'] == 1
    assert tts.status(item['id'], item['role'], include_audio=True)['audio'] == first['audio']


def test_disabled_no_generation_and_existing_notification_on_demand(setup, monkeypatch):
    monkeypatch.setenv('SARE_TTS_ENABLED', 'false')
    item = register()
    assert tts.schedule(item['id'], item['role'])['state'] == 'DISABLED'
    assert not tts.process_one()
    assert not usage()
    monkeypatch.setenv('SARE_TTS_ENABLED', 'true')
    assert tts.schedule(item['id'], item['role'])['state'] == 'QUEUED'
    assert tts.process_one()
    assert tts.status(item['id'], item['role'])['state'] == 'READY'


def test_concurrent_requests_generate_once(setup, monkeypatch):
    monkeypatch.setenv('SARE_TTS_ENABLED', 'false')
    item = register()
    monkeypatch.setenv('SARE_TTS_ENABLED', 'true')
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(result['state'] == 'QUEUED' for result in pool.map(lambda _: tts.schedule(item['id'], item['role']), range(8)))
    calls = []
    class Provider:
        def synthesize(self, text, language, settings):
            calls.append((text, language))
            return b'mock audio'
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(lambda _: tts.process_one(Provider()), range(8))) == 1
    assert calls == [(item['message'], 'tamil')]
    assert usage()[0]['request_count'] == 1


@pytest.mark.parametrize('which', ['DAILY_LIMIT','MONTHLY_LIMIT'])
def test_quota_blocks_provider_atomically(setup, monkeypatch, which):
    item = register()
    monkeypatch.setenv('SARE_TTS_DAILY_CHAR_LIMIT' if which == 'DAILY_LIMIT' else 'SARE_TTS_MONTHLY_CHAR_LIMIT', '1')
    class Forbidden:
        def synthesize(self, *args):
            pytest.fail('provider called after quota exhausted')
    assert tts.process_one(Forbidden())
    state = tts.status(item['id'], item['role'])
    assert state['state'] == 'QUOTA_EXCEEDED' and state['error_code'] == which
    assert not usage()


def test_monthly_quota_counts_prior_days(setup, monkeypatch):
    item = register()
    date = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    monkeypatch.setenv('SARE_TTS_MONTHLY_CHAR_LIMIT', str(len(item['message'])))
    with database._connect() as conn:
        conn.execute("insert into tts_usage_daily values ('2026-12-01', 1, 1)")
    assert tts.process_one(now=date)
    assert tts.status(item['id'], item['role'])['error_code'] == 'MONTHLY_LIMIT'


@pytest.mark.parametrize('exc,state', [(TimeoutError(), 'UNKNOWN_OUTCOME'), (DeadlineExceeded('private'), 'UNKNOWN_OUTCOME'), (RuntimeError('sensitive'), 'FAILED')])
def test_provider_error_not_retried_and_reservation_retained(setup, exc, state):
    item = register()
    class Broken:
        def synthesize(self, *args):
            raise exc
    assert tts.process_one(Broken())
    assert tts.status(item['id'], item['role'])['state'] == state
    assert tts.schedule(item['id'], item['role'])['state'] == state
    assert not tts.process_one(Broken())
    assert usage()[0]['characters_reserved'] == len(item['message'])
    assert database.get_complaint(item['complaint_id'])['status'] == 'OPEN'


def test_interrupted_claim_is_not_retried(setup):
    item = register()
    with database._connect() as conn:
        conn.execute("update maintenance_audio set state='PROCESSING' where notification_id=?", (item['id'],))
    tts.recover_interrupted()
    assert tts.status(item['id'], item['role'])['state'] == 'UNKNOWN_OUTCOME'
    assert not tts.process_one()


def test_google_adapter_uses_one_bounded_request_without_retry(setup, monkeypatch):
    from google.cloud import texttospeech
    calls = []
    class FakeClient:
        def synthesize_speech(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(audio_content=b'mp3')
    monkeypatch.setattr(texttospeech, 'TextToSpeechClient', FakeClient)
    settings = tts.Settings.from_env()
    assert tts.GoogleTTSProvider().synthesize('வணக்கம்', 'tamil', settings) == b'mp3'
    assert len(calls) == 1 and calls[0]['retry'] is None and calls[0]['timeout'] == 15
    request = calls[0]['request']
    assert request.input.text == 'வணக்கம்' and request.voice.language_code == 'ta-IN'
    assert request.voice.name == 'ta-IN-Standard-A' and request.audio_config.speaking_rate == .95
    assert request.audio_config.audio_encoding == texttospeech.AudioEncoding.MP3


def test_audio_endpoints_require_role_and_reuse_cache(setup):
    item = register()
    async def run():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://localhost') as water, httpx.AsyncClient(transport=transport, base_url='http://localhost') as lift:
            base = f"/maintenance/api/notifications/{item['id']}/audio"
            assert (await water.get(base)).status_code == 401
            for c, name in [(water,'water'), (lift,'lift')]:
                assert (await c.post('/maintenance/api/login', headers={'origin':'http://localhost'}, json={'username':name,'password':'correct horse battery staple'})).status_code == 200
            assert (await lift.get(base)).status_code == 404
            assert (await lift.post(base+'/start', headers={'origin':'http://localhost'})).status_code == 404
            assert (await water.post(base+'/start', headers={'origin':'http://evil'})).status_code == 403
            assert (await water.post(base+'/start', headers={'origin':'http://localhost'})).json()['state'] == 'QUEUED'
            assert (await water.get(base)).status_code == 202
            assert tts.process_one()
            first = await water.get(base)
            assert first.status_code == 200 and first.headers['content-type'] == 'audio/mpeg' and first.headers['cache-control'] == 'private, no-store'
            assert (await water.get(base)).content == first.content
            assert (await water.post(base+'/start', headers={'origin':'http://localhost'})).json()['state'] == 'READY'
            assert usage()[0]['request_count'] == 1
    asyncio.run(run())


def test_registration_and_delivery_do_not_wait_for_slow_provider(setup, monkeypatch):
    import threading
    entered, release = threading.Event(), threading.Event()
    def slow(self, text, language, settings):
        entered.set()
        assert release.wait(5)
        return b'fake mp3'
    monkeypatch.setattr(tts.MockTTSProvider, 'synthesize', slow)
    stop, thread = tts.start_worker()
    try:
        item = register()
        assert entered.wait(3)
        assert database.get_complaint(item['complaint_id'])['status'] == 'OPEN'
        assert maintenance.pending(item['role'])[0]['id'] == item['id']
        assert tts.status(item['id'], item['role'])['state'] == 'PROCESSING'
    finally:
        release.set()
        stop.set()
        thread.join(timeout=5)
    assert tts.status(item['id'], item['role'])['state'] == 'READY'


def test_concurrent_distinct_jobs_obey_shared_daily_limit(setup, monkeypatch):
    first, second = register(), register()
    monkeypatch.setenv('SARE_TTS_DAILY_CHAR_LIMIT', str(len(first['message'])))
    calls = []
    class Provider:
        def synthesize(self, text, language, settings):
            calls.append(text)
            return b'mp3'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(lambda _: tts.process_one(Provider()), range(2))) == 2
    assert sorted(tts.status(item['id'], item['role'])['state'] for item in (first, second)) == ['QUOTA_EXCEEDED', 'READY']
    assert len(calls) == 1 and usage()[0]['request_count'] == 1


def test_disabled_live_mode_never_calls_provider(setup, monkeypatch):
    monkeypatch.setenv('SARE_TTS_MODE', 'live')
    monkeypatch.setenv('SARE_TTS_ENABLED', 'false')
    item = register()
    monkeypatch.setattr(tts.GoogleTTSProvider, 'synthesize', lambda *args: pytest.fail('live provider called'))
    assert tts.schedule(item['id'], item['role'])['state'] == 'DISABLED'
    assert not tts.process_one()
    assert usage() == []


def test_existing_notification_can_be_requested_via_authorized_endpoint(setup, monkeypatch):
    monkeypatch.setenv('SARE_TTS_ENABLED', 'false')
    item = register()
    monkeypatch.setenv('SARE_TTS_ENABLED', 'true')
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://localhost') as c:
            assert (await c.post('/maintenance/api/login', headers={'origin':'http://localhost'}, json={'username':'water','password':'correct horse battery staple'})).status_code == 200
            base = f"/maintenance/api/notifications/{item['id']}/audio"
            assert (await c.get(base+'/status')).json()['state'] == 'NOT_REQUESTED'
            assert (await c.post(base+'/start', headers={'origin':'http://localhost'})).json()['state'] == 'QUEUED'
            assert tts.process_one()
            assert (await c.get(base)).status_code == 200
    asyncio.run(run())


def test_maintenance_audio_browser_states_and_replay():
    import subprocess
    from pathlib import Path
    harness = Path(__file__).with_name('maintenance_audio_harness.js')
    script = Path(main.STATIC_DIR) / 'maintenance.js'
    subprocess.run(['node', str(harness), str(script)], check=True, timeout=5)
