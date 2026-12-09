import asyncio
import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from app import assisted_extraction, database, main
from evaluations.complaint_understanding.gemini_adapter import QuotaExceeded, ProviderUnavailable, InvalidModelResponse
from evaluations.complaint_understanding.schema import ComplaintUnderstanding


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'test.db'))
    database.init_db()
    main._chat_sessions.clear()
    monkeypatch.setenv('SARE_GEMINI_EXTRACTION_ENABLED', 'true')


def install(monkeypatch, duration='romba naala', risk='none'):
    value = ComplaintUnderstanding(category='LIFT', location='B Block', duration=duration, emergency_risk=risk, required_clarification=[])
    adapter = SimpleNamespace(understand=lambda text: SimpleNamespace(understanding=value, input_tokens=12, output_tokens=3, estimated_usd=.001))
    monkeypatch.setattr(assisted_extraction, 'get_adapter', lambda: adapter)


def test_text_review_edit_confirmation_and_duplicate(monkeypatch, caplog):
    install(monkeypatch)
    text = 'B block lift romba naala broken'
    with caplog.at_level(logging.INFO, logger='sare.extraction'):
        c = main._resident_candidate(text, 'tamil')
    c['session'] = main.chat_start(main.ChatStart(description=text, language='tamil'))['session']
    assert c['duration_text'] == 'romba naala' and c['normalized_duration'] is None
    assert text not in caplog.text and 'input_tokens' in caplog.text
    r = main.chat_review(c['session'], main.ChatReview(description=text, language='tamil', category='LIFT', location='B Block', duration_text='few days'))
    assert r['duration_text'] == 'few days'
    result = main.chat_confirm(c['session'], main.Confirmation(confirmed=True))
    assert database.get_complaint(result['complaint_id'])['description'] == text
    with pytest.raises(HTTPException): main.chat_confirm(c['session'], main.Confirmation(confirmed=True))


@pytest.mark.parametrize('error,reason', [(QuotaExceeded('private'), 'quota_exceeded'), (ProviderUnavailable('private'), 'provider_unavailable'), (InvalidModelResponse('private'), 'invalid_output'), (TimeoutError('private'), 'timeout')])
def test_fallback_does_not_log_error_or_text(monkeypatch, caplog, error, reason):
    def fail(text): raise error
    monkeypatch.setattr(assisted_extraction, 'get_adapter', lambda: SimpleNamespace(understand=fail))
    with caplog.at_level(logging.INFO, logger='sare.extraction'):
        c = main._resident_candidate('B Block lift broken', 'english')
    assert c['category'] == 'LIFT' and c['location'] == 'B Block'
    assert reason in caplog.text and 'private' not in caplog.text and 'B Block' not in caplog.text


def test_reject_ungrounded_duration(monkeypatch):
    install(monkeypatch, duration='3 days')
    assert assisted_extraction.extract('B block lift romba naala broken') is None


def test_voice_uses_same_extraction(monkeypatch):
    install(monkeypatch, duration='ಎರಡು ದಿನಗಳಿಂದ')
    monkeypatch.setattr(main, '_transcribe_resident_audio', lambda *args: {'transcript':'B Block lift ಎರಡು ದಿನಗಳಿಂದ', 'duration_seconds':2, 'model':'mock'})
    async def receive(): return {'type':'http.request', 'body':b'audio', 'more_body':False}
    req = Request({'type':'http','method':'POST','path':'/','headers':[(b'content-type',b'audio/wav')]}, receive)
    c = asyncio.run(main.prepare_resident_voice_intake(req, language='kannada'))
    assert c['duration_text'] == 'ಎರಡು ದಿನಗಳಿಂದ' and c['normalized_duration'] == '2 days'
    assert c['original_description'] == c['transcript'] and c['language'] == 'kannada'


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv('SARE_GEMINI_EXTRACTION_ENABLED')
    monkeypatch.setattr(assisted_extraction, 'get_adapter', lambda: pytest.fail('called'))
    assert main.chat_start(main.ChatStart(description='B Block lift broken', language='english'))['category'] == 'LIFT'


def test_model_risk_does_not_control_local_screen(monkeypatch):
    import subprocess
    install(monkeypatch, duration=None, risk='none')
    c = main._resident_candidate('B Block lift gas leak', 'english')
    assert c['category'] == 'LIFT'
    risk = subprocess.check_output(['node', '-e', "process.stdout.write(require('./app/static/emergency.js').detect(process.argv[1]))", c['original_description']], text=True)
    assert risk == 'suspected'
