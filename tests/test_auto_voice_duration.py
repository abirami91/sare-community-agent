import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest
from app import main, assisted_extraction
from app.extraction import suggest_details
from app.speech import GoogleSpeechV2Transcriber, SpeechSettings, TranscriptionError
from evaluations.complaint_understanding.schema import ComplaintUnderstanding


def request_voice(monkeypatch, language=None, detected='ta-IN'):
    seen = []
    async def direct_threadpool(fn, *args, **kwargs):
        return fn(*args, **kwargs)
    monkeypatch.setattr('starlette.concurrency.run_in_threadpool', direct_threadpool)
    def transcribe(audio, request, model, selected):
        seen.append(selected)
        return {'transcript': 'B block la thanni 3 nala varla', 'detected_language': detected,
                'duration_seconds': 1, 'model': 'chirp_3', 'provider': 'mock'}
    monkeypatch.setattr(main, '_transcribe_resident_audio', transcribe)
    async def send():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            params = {} if language is None else {'language': language}
            return await client.post('/resident-intake/voice', params=params, content=b'audio', headers={'Content-Type': 'audio/wav'})
    return asyncio.run(send()), seen


def test_automatic_voice_route_accepts_missing_language_and_detects_tamil(monkeypatch):
    response, seen = request_voice(monkeypatch)
    assert response.status_code == 200
    assert seen == [None]
    result = response.json()
    assert result['language'] == 'tamil' and result['detected_language'] == 'ta-IN'
    assert result['duration_text'] == '3 days'


def test_explicit_auto_and_manual_override(monkeypatch):
    response, seen = request_voice(monkeypatch, 'auto')
    assert response.status_code == 200 and seen == [None]
    response, seen = request_voice(monkeypatch, 'tamil', detected='en-IN')
    assert response.status_code == 200 and seen == ['tamil']
    assert response.json()['language'] == 'tamil'


@pytest.mark.parametrize('detected', [None, '', 'fr-FR'])
def test_unknown_detection_does_not_invent_english(monkeypatch, detected):
    response, seen = request_voice(monkeypatch, detected=detected)
    assert response.status_code == 200 and seen == [None]
    assert response.json()['language'] is None
    assert response.json()['language_supported'] is False
    assert response.json()['transcript']


def test_invalid_language_rejected_before_provider(monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        response, seen = request_voice(monkeypatch, 'private-unsupported-language')
    assert response.status_code == 422 and not seen
    assert 'stage=route_validation result=invalid_language' in caplog.text
    assert 'private-unsupported-language' not in caplog.text


@pytest.mark.parametrize('duration,expected', [
    ('3 nala','3 days'), ('3 naala','3 days'), ('3 naal','3 days'),
    ('moonu naala','3 days'), ('2 3 nala','2 3 nala'), ('2 3 naala','2 3 naala'),
])
def test_romanized_tamil_duration(duration, expected):
    suggestion = suggest_details('b block la thanni ' + duration + ' varla')
    assert (suggestion.category, suggestion.location, suggestion.duration_text) == ('WATER', 'B Block', expected)


def test_decimal_and_complex_ranges_not_reduced():
    assert suggest_details('B block water 1.3 nala').duration_text is None
    assert suggest_details('B block water 1 2 3 nala').duration_text is None


@pytest.mark.parametrize('source,quoted,expected', [('3 nala','3 nala','3 days'), ('3 nala',None,'3 days'), ('2 3 nala','3 nala','2 3 nala')])
def test_gemini_duration_keeps_deterministic_range(monkeypatch, source, quoted, expected):
    monkeypatch.setenv('SARE_GEMINI_EXTRACTION_ENABLED', 'true')
    value = ComplaintUnderstanding(category='WATER', location='B Block', duration=quoted, emergency_risk='none', required_clarification=[])
    monkeypatch.setattr(assisted_extraction, 'get_adapter', lambda: SimpleNamespace(understand=lambda _: SimpleNamespace(understanding=value, input_tokens=1, output_tokens=1, estimated_usd=0)))
    candidate = main._resident_candidate('b block la thanni ' + source + ' varla', 'tamil')
    assert candidate['duration_text'] == expected


def test_google_auto_error_logs_stage_without_content(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'sensitive-project')
    monkeypatch.setenv('SARE_GOOGLE_STT_LOCATION', 'us')
    monkeypatch.setenv('SARE_GOOGLE_STT_MODEL', 'chirp_3')
    path = tmp_path / 'recording.wav'
    path.write_bytes(b'private audio')
    class Client:
        def recognize(self, request):
            assert list(request.config.language_codes) == ['auto']
            assert request.recognizer.endswith('/locations/us/recognizers/_')
            raise RuntimeError('private transcript or credential')
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: Client())
    with caplog.at_level(logging.INFO), pytest.raises(TranscriptionError):
        transcriber.transcribe(path, 'chirp_3')
    assert 'stage=provider_call result=started mode=auto' in caplog.text
    assert 'stage=provider_call result=failed mode=auto' in caplog.text
    assert 'private transcript' not in caplog.text and 'sensitive-project' not in caplog.text


def test_disabled_gemini_diagnostic_is_visible_and_sanitized(monkeypatch, caplog):
    monkeypatch.delenv('SARE_GEMINI_EXTRACTION_ENABLED', raising=False)
    with caplog.at_level(logging.WARNING, logger='sare.extraction'):
        main._resident_candidate('private B block thanni 3 nala', 'tamil')
    assert '"selected_backend": "deterministic"' in caplog.text
    assert '"fallback_reason": "disabled"' in caplog.text
    assert 'private B block' not in caplog.text


def test_automatic_http_request_reaches_single_mock_google_call(monkeypatch, tmp_path):
    from app import database
    from app.speech import transcribe_upload
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'speech.db'))
    database.init_db()
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'test-project')
    monkeypatch.setenv('SARE_GOOGLE_STT_LOCATION', 'us')
    monkeypatch.setenv('SARE_GOOGLE_STT_MODEL', 'chirp_3')
    seen = []
    class Client:
        def recognize(self, request):
            seen.append(request)
            return SimpleNamespace(results=[SimpleNamespace(language_code='ta-IN', alternatives=[SimpleNamespace(transcript='B block la thanni 3 nala varla')])])
    provider = GoogleSpeechV2Transcriber(client_factory=lambda _: Client())
    monkeypatch.setattr(main, 'get_speech_transcriber', lambda: provider)
    def upload(*args, **kwargs):
        return transcribe_upload(*args, **kwargs, duration_reader=lambda _: 1)
    monkeypatch.setattr(main, 'transcribe_upload', upload)
    async def direct_threadpool(fn, *args, **kwargs): return fn(*args, **kwargs)
    monkeypatch.setattr('starlette.concurrency.run_in_threadpool', direct_threadpool)
    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
            return await client.post('/resident-intake/voice', content=b'audio', headers={'Content-Type': 'audio/wav'})
    response = asyncio.run(send())
    assert response.status_code == 200 and len(seen) == 1
    assert list(seen[0].config.language_codes) == ['auto']
    assert seen[0].config.model == 'chirp_3'
    assert not list(seen[0].config_mask.paths)
    assert seen[0].recognizer.endswith('/locations/us/recognizers/_')
    assert response.json()['language'] == 'tamil'


def test_browser_transcript_only_does_not_repeat_extraction(monkeypatch):
    seen = []
    monkeypatch.setattr(main, '_transcribe_resident_audio', lambda audio, request, model, selected: {
        'transcript': 'B block thanni 3 nala', 'detected_language': 'ta-IN',
        'duration_seconds': 1, 'model': 'chirp_3'})
    monkeypatch.setattr(main, '_resident_candidate', lambda *_args, **_kwargs: pytest.fail('duplicate extraction'))
    async def send():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
            return await client.post('/resident-intake/voice?transcript_only=true', content=b'audio', headers={'Content-Type': 'audio/wav'})
    response = asyncio.run(send())
    assert response.status_code == 200 and response.json()['language'] == 'tamil'
    assert response.json()['language_supported'] is True


def test_exact_romanized_hindi_fallback_and_native_tamil_duration(monkeypatch):
    monkeypatch.delenv('SARE_GEMINI_EXTRACTION_ENABLED', raising=False)
    candidate = main._resident_candidate('B block mein pani 3 din se nahin a raha.', 'hindi')
    assert (candidate['category'], candidate['location'], candidate['duration_text']) == ('WATER', 'B Block', '3 days')
    tamil = suggest_details('பி பிளாக் தண்ணி 3 நாளா வரல')
    assert (tamil.category, tamil.location, tamil.duration_text) == ('WATER', 'B Block', '3 days')
    assert suggest_details('B block la pani irukku').category is None


def test_google_response_passes_raw_text_and_safe_diagnostics(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'secret-project')
    monkeypatch.setenv('SARE_GOOGLE_STT_LOCATION', 'us')
    monkeypatch.setenv('SARE_GOOGLE_STT_MODEL', 'chirp_3')
    path = tmp_path / 'recording.wav'
    path.write_bytes(b'audio')
    original = 'B block mein pani 3 din se nahin a raha.'
    class Client:
        def recognize(self, request):
            assert list(request.config.language_codes) == ['auto']
            assert not request.config._pb.HasField('translation_config')
            return SimpleNamespace(results=[SimpleNamespace(language_code='hi-IN', alternatives=[SimpleNamespace(transcript=original)])])
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: Client())
    with caplog.at_level(logging.INFO):
        output = transcriber.transcribe(path, 'chirp_3')
    assert output['transcript'] == original
    assert output['detected_language'] == 'hi-IN'
    assert 'stage=provider_response mode=auto language_report=single detected=hi' in caplog.text
    assert 'translation=disabled' in caplog.text
    assert original not in caplog.text and 'secret-project' not in caplog.text


def test_conflicting_google_languages_are_not_assigned_automatically(tmp_path, monkeypatch):
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'test-project')
    monkeypatch.setenv('SARE_GOOGLE_STT_LOCATION', 'us')
    monkeypatch.setenv('SARE_GOOGLE_STT_MODEL', 'chirp_3')
    audio = tmp_path / 'voice.wav'
    audio.write_bytes(b'audio')
    class Client:
        def recognize(self, request):
            return SimpleNamespace(results=[
                SimpleNamespace(language_code='ta-IN', alternatives=[SimpleNamespace(transcript='முதல் ')]),
                SimpleNamespace(language_code='hi-IN', alternatives=[SimpleNamespace(transcript='दूसरा')])])
    result = GoogleSpeechV2Transcriber(client_factory=lambda _: Client()).transcribe(audio, 'chirp_3')
    assert result['detected_language'] is None
    assert result['transcript'] == 'முதல் दूसरा'


def test_auto_voice_requires_review_and_manual_remains_available(monkeypatch):
    response, _ = request_voice(monkeypatch)
    assert response.json()['transcript_review_required'] is True
    response, _ = request_voice(monkeypatch, 'tamil')
    assert response.json()['transcript_review_required'] is False
    from pathlib import Path
    js = (Path(main.__file__).parent / 'static' / 'app.js').read_text()
    assert "if(selectedLanguage==='auto')" in js
    assert "choices.push(['voiceUse'" in js
    assert "choices.push(['voiceRetry'" in js
    assert 'submit(d.transcript,true)' in js


def test_automatic_transcript_is_not_submitted_before_review():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', str(root / 'tests/voice_review_harness.js'), str(root / 'app/static/app.js')], text=True, capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'ok'
