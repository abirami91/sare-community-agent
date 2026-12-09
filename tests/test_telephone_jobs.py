import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from app import database, main
from app.telephone import MockTelephoneProvider, assignment, message
from app.telephone_jobs import process_one


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'calls.db'))
    monkeypatch.delenv('SARE_MAINTENANCE_ROLES_JSON', raising=False)
    database.init_db()


def register(text='Water not available in B block', category='WATER', mode='typed'):
    data = main.ChatStart(description=text, language='english', intake_mode=mode)
    session = main.chat_start(data)
    candidate = main.chat_review(session['session'], main.ChatReview(description=text, language='english', category=category, location='B Block', intake_mode=mode))
    assert candidate['draft_id']
    result = main.chat_confirm(session['session'], main.Confirmation(confirmed=True))
    return session['session'], result


def jobs():
    with database._connect() as conn:
        return [dict(row) for row in conn.execute('select * from telephone_jobs')]


def test_assignment_config_and_unknown(monkeypatch):
    assert assignment('LIFT') == 'Lift technician'
    assert assignment('STREETLIGHT') == 'Electrical maintenance'
    assert assignment('unknown') == 'Community administrator'
    monkeypatch.setenv('SARE_MAINTENANCE_ROLES_JSON', json.dumps({'WATER': 'Team water'}))
    assert assignment('WATER') == 'Team water'


def test_registration_is_atomic_and_job_survives_restart(db):
    token, result = register()
    assert database.get_complaint(result['complaint_id'])['maintenance_role'] == 'Water maintenance'
    assert len(jobs()) == 1 and jobs()[0]['status'] == 'PENDING'
    database.init_db()
    assert jobs()[0]['status'] == 'PENDING'
    with pytest.raises(main.HTTPException):
        main.chat_confirm(token, main.Confirmation(confirmed=True))
    assert len(jobs()) == 1
    assert process_one()
    assert jobs()[0]['status'] == 'COMPLETED'
    assert jobs()[0]['provider'] == 'mock'
    assert not process_one()


@pytest.mark.parametrize('outcome,expected', [('completed','COMPLETED'), ('no_answer','NO_ANSWER'), ('failed','FAILED')])
def test_mock_outcomes(db, outcome, expected):
    register()
    process_one(MockTelephoneProvider(outcome))
    assert jobs()[0]['status'] == expected
    assert 'Simulated' in jobs()[0]['failure_detail']


def test_concurrent_claim_and_uncertain_failure(db):
    register()
    class Broken:
        def call(self, _):
            raise TimeoutError('secret resident details')
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(lambda _: process_one(Broken()), range(2))) == 1
    assert jobs()[0]['status'] == 'UNKNOWN_OUTCOME'
    assert 'secret' not in jobs()[0]['failure_detail']
    assert not process_one()


def test_emergency_isolation_even_if_edited(db):
    c = main.chat_start(main.ChatStart(description='Smoke near B block', language='english', intake_mode='voice'))
    main.chat_review(c['session'], main.ChatReview(description='Smoke near B block', language='english', category='OTHER', location='B Block', intake_mode='voice'))
    main.chat_review(c['session'], main.ChatReview(description='Water issue in B block', language='english', category='WATER', location='B Block', intake_mode='voice'))
    result = main.chat_confirm(c['session'], main.Confirmation(confirmed=True))
    record = database.get_complaint(result['complaint_id'])
    assert record['description'] == 'Water issue in B block'
    assert record['original_transcript'] == 'Smoke near B block'
    assert not jobs()


def test_message_does_not_repeat_free_text_or_invent_location():
    text = message({'category': 'WATER', 'location': 'Apartment 7', 'description': 'private details'}, 'english')
    assert 'private' not in text and 'Apartment 7' not in text
    assert 'பிளாக்கில்' in message({'category': 'LIFT', 'location':'B Block'}, 'tamil')


def test_controlled_call_guards(monkeypatch, capsys):
    from app import call_test
    monkeypatch.delenv('SARE_LIVE_CALL_OPT_IN', raising=False)
    monkeypatch.setenv('SARE_TEST_RECIPIENT_ALLOWLIST', '+919876543210')
    monkeypatch.setattr(call_test.TwilioControlledProvider, 'call', lambda *_: pytest.fail('must not call'))
    assert call_test.main(['--live', '--consent', '--recipient', '+919876543210']) == 2
    monkeypatch.setenv('SARE_LIVE_CALL_OPT_IN', 'YES')
    assert call_test.main(['--live', '--recipient', '+919876543210']) == 2
    assert call_test.main(['--live', '--consent', '--recipient', '+91112']) == 2
    assert call_test.main(['--live', '--consent', '--recipient', '+919876543211']) == 2
    assert call_test.main(['--outcome', 'no_answer']) == 0
    assert 'mock: NO_ANSWER' in capsys.readouterr().out


def test_controlled_provider_sends_one_request_without_retry(monkeypatch):
    from io import BytesIO
    from app.call_test import TwilioControlledProvider
    attempts = []
    class Response(BytesIO):
        def __enter__(self): return self
        def __exit__(self, *_): self.close()
    class Opener:
        def open(self, request, timeout):
            attempts.append(request)
            return Response(b'{"sid":"CA00000000000000000000000000000000"}')
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    provider = TwilioControlledProvider('AC' + '0'*32, 'dummy', '+12025550123', '+916000000000', 'tamil')
    result = provider.call('புகார்')
    assert result.status == 'CALL_INITIATED'
    assert len(attempts) == 1
    assert attempts[0].get_method() == 'POST'


def test_typed_emergency_remains_blocked_after_edit(db):
    c = main.chat_start(main.ChatStart(description='Smoke near B block', language='english'))
    main.chat_review(c['session'], main.ChatReview(description='Water issue in B block', language='english', category='WATER', location='B Block'))
    main.chat_confirm(c['session'], main.Confirmation(confirmed=True))
    assert not jobs()


def test_background_worker_processes_pending_after_restart(db):
    import time
    from app.telephone_jobs import start_worker
    register()
    database.init_db()
    stop, thread = start_worker()
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and jobs()[0]['status'] != 'COMPLETED':
            time.sleep(.02)
        assert jobs()[0]['status'] == 'COMPLETED'
        assert jobs()[0]['provider'] == 'mock'
    finally:
        stop.set()
        thread.join(timeout=3)
