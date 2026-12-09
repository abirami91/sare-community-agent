import pytest
from fastapi import HTTPException
from app import database, main

@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'test.db'))
    database.init_db()
    main._chat_sessions.clear()

def start(text, language='english'):
    return main.chat_start(main.ChatStart(description=text, language=language))

def review(candidate, **changes):
    values = dict(description=candidate['original_description'], language=candidate['language'], category=candidate['category'], location=candidate['location'], duration_text=candidate['duration_text'])
    values.update(changes)
    return main.chat_review(candidate['session'], main.ChatReview(**values))

@pytest.mark.parametrize('text,language', [('B Block lift is broken for 2 days','english'), ('B block la lift 2 naala vela pannala','tamil'), ('பி பிளாக் லிஃப்ட் இரண்டு நாட்களாக வேலை செய்யவில்லை','tamil')])
def test_submission_and_tracking(text, language):
    c=start(text, language); assert c['category']=='LIFT' and c['location']=='B Block'; assert c['duration_text']=='2 days'
    review(c); result=main.chat_confirm(c['session'], main.Confirmation(confirmed=True))
    assert database.get_complaint(result['complaint_id'])['description']==text
    assert main.chat_track(main.TrackingRequest(complaint_id=result['complaint_id'], access_code=result['access_code']))['status']=='ASSIGNED'
    with pytest.raises(HTTPException): main.chat_track(main.TrackingRequest(complaint_id=result['complaint_id'], access_code='wrong'))
    with pytest.raises(HTTPException): main.chat_confirm(c['session'], main.Confirmation(confirmed=True))

def test_clarification_correction_cancel_and_isolation():
    first=start('The lift is broken'); second=start('A Block water and lift are broken')
    assert first['follow_up'] and not first['location']
    assert second['suggestions']['category_status']=='ambiguous'
    saved=review(first, location='B Block'); assert saved['draft_id']
    fixed=review(first, description='C Block water is broken', location='C Block', category='WATER'); assert fixed['category']=='WATER'
    main.chat_cancel(first['session'])
    with pytest.raises(HTTPException): main.chat_confirm(first['session'], main.Confirmation(confirmed=True))
    assert main._chat_sessions[second['session']]['state']=='review'
    assert not database.get_all_complaints()

def test_explicit_confirmation_required():
    from pydantic import ValidationError
    with pytest.raises(ValidationError): main.Confirmation(confirmed=False)
    c=start('B Block lift broken')
    with pytest.raises(HTTPException): main.chat_confirm(c['session'], main.Confirmation(confirmed=True))
    assert not database.get_all_complaints()

def test_voice_intake_with_mock_provider(monkeypatch):
    import asyncio
    from starlette.requests import Request
    monkeypatch.setattr(main, '_transcribe_resident_audio', lambda audio, request, model, language: {
        'transcript': 'B block la lift 2 naala vela pannala', 'duration_seconds': 2,
        'model': model, 'provider': 'mock', 'detected_language': 'ta'})
    async def receive():
        return {'type': 'http.request', 'body': b'fake audio', 'more_body': False}
    request = Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', b'audio/wav')]}, receive)
    result = asyncio.run(main.prepare_resident_voice_intake(request, language='tamil'))
    assert result['transcript'] == 'B block la lift 2 naala vela pannala'
    assert result['category'] == 'LIFT' and result['location'] == 'B Block'
    assert not database.get_all_complaints()

def test_lifespan_without_credentials(monkeypatch):
    import asyncio
    for key in ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_WHATSAPP_NUMBER'):
        monkeypatch.delenv(key, raising=False)
    async def run():
        async with main.lifespan(main.app):
            pass
    asyncio.run(run())
