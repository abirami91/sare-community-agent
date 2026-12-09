from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import database
from app.speech import (
    GOOGLE_STT_LANGUAGE_CODES,
    GoogleSpeechV2Transcriber,
    SpeechConfigurationError,
    SpeechQuotaExceededError,
    SpeechSettings,
    TranscriptionError,
    public_voice_configuration,
    supports_google_stt_language,
    transcribe_upload,
)


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "speech.db"))
    database.init_db()


def enable_google_stt(monkeypatch, *, daily="1800"):
    monkeypatch.setenv("SARE_GOOGLE_STT_PROJECT_ID", "test-project")
    monkeypatch.setenv("SARE_GOOGLE_STT_LOCATION", "us")
    monkeypatch.setenv("SARE_GOOGLE_STT_MODEL", "chirp_3")
    monkeypatch.setenv("SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT", daily)
    monkeypatch.setenv("SARE_MAX_VOICE_SECONDS", "30")


class FakeSpeechClient:
    def __init__(self, transcript=" unchanged transcript ", error=None):
        self.transcript = transcript
        self.error = error
        self.requests = []

    def recognize(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return SimpleNamespace(
            results=[SimpleNamespace(alternatives=[SimpleNamespace(transcript=self.transcript)])]
        )


def request_factory(audio, language, settings):
    return {
        "audio_length": len(audio),
        "language": GOOGLE_STT_LANGUAGE_CODES[language],
        "recognizer": f"projects/{settings.project_id}/locations/{settings.location}/recognizers/_",
        "model": settings.model,
        "automatic_punctuation": True,
    }


def test_missing_project_is_reported_without_blocking_browser_configuration(monkeypatch):
    monkeypatch.delenv("SARE_GOOGLE_STT_PROJECT_ID", raising=False)
    config = public_voice_configuration()
    assert config["provider"] == "google_stt_v2"
    assert config["cloud_stt_enabled"] is True
    assert config["available"] is False
    assert "SARE_GOOGLE_STT_PROJECT_ID" in config["error"]


def test_google_v2_uses_verified_us_chirp3_request_and_tracks_usage(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)
    client = FakeSpeechClient()
    transcriber = GoogleSpeechV2Transcriber(
        client_factory=lambda _settings: client, request_factory=request_factory
    )

    result = transcribe_upload(
        b"audio-data",
        "audio/webm",
        "chirp_3",
        transcriber=transcriber,
        language="tamil",
        duration_reader=lambda _path: 12.5,
    )

    assert result["transcript"] == " unchanged transcript "
    assert result["provider"] == "google_stt_v2"
    assert result["model"] == "chirp_3"
    assert client.requests == [
        {
            "audio_length": 10,
            "language": "ta-IN",
            "recognizer": "projects/test-project/locations/us/recognizers/_",
            "model": "chirp_3",
            "automatic_punctuation": True,
        }
    ]
    usage = database.get_speech_usage("test-project")
    assert usage[0]["seconds_reserved"] == 12.5
    assert usage[0]["seconds_succeeded"] == 12.5
    assert usage[0]["request_count"] == 1


@pytest.mark.parametrize("language", ["english", "tamil", "hindi", "malayalam", "telugu", "kannada"])
def test_us_chirp3_centrally_supports_selected_languages(monkeypatch, language):
    enable_google_stt(monkeypatch)
    settings = SpeechSettings.from_env()
    assert supports_google_stt_language(language, settings) is True
    assert GOOGLE_STT_LANGUAGE_CODES[language].endswith("-IN")


def test_unknown_or_unsupported_profile_is_rejected_without_provider_call(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)
    client = FakeSpeechClient()
    transcriber = GoogleSpeechV2Transcriber(
        client_factory=lambda _settings: client, request_factory=request_factory
    )

    with pytest.raises(TranscriptionError, match="selected language is not supported"):
        transcribe_upload(
            b"audio-data",
            "audio/webm",
            "chirp_3",
            transcriber=transcriber,
            language="other",
            duration_reader=lambda _path: 4,
        )
    assert client.requests == []
    assert database.get_speech_usage("test-project") == []

    monkeypatch.setenv("SARE_GOOGLE_STT_LOCATION", "global")
    with pytest.raises(SpeechConfigurationError):
        SpeechSettings.from_env()


def test_daily_duration_limit_blocks_before_a_second_cloud_request(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch, daily="30")
    client = FakeSpeechClient()
    transcriber = GoogleSpeechV2Transcriber(
        client_factory=lambda _settings: client, request_factory=request_factory
    )

    transcribe_upload(
        b"first", "audio/wav", "chirp_3", transcriber=transcriber, language="hindi", duration_reader=lambda _path: 30
    )
    with pytest.raises(SpeechQuotaExceededError):
        transcribe_upload(
            b"second", "audio/wav", "chirp_3", transcriber=transcriber, language="hindi", duration_reader=lambda _path: 1
        )
    assert len(client.requests) == 1


def test_failed_provider_response_keeps_conservative_duration_reservation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)
    client = FakeSpeechClient(error=RuntimeError("do not expose provider detail"))
    transcriber = GoogleSpeechV2Transcriber(
        client_factory=lambda _settings: client, request_factory=request_factory
    )

    with pytest.raises(TranscriptionError) as error:
        transcribe_upload(
            b"audio", "audio/wav", "chirp_3", transcriber=transcriber, language="kannada", duration_reader=lambda _path: 5
        )
    assert "do not expose" not in str(error.value)
    usage = database.get_speech_usage("test-project")
    assert usage[0]["seconds_reserved"] == 5
    assert usage[0]["seconds_succeeded"] == 0


def test_cloud_error_log_is_sanitized_and_categorized(tmp_path, monkeypatch, caplog):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)

    class ResourceExhausted(Exception):
        def code(self):
            return SimpleNamespace(name="RESOURCE_EXHAUSTED")

    client = FakeSpeechClient(error=ResourceExhausted("resident audio must not appear in logs"))
    transcriber = GoogleSpeechV2Transcriber(
        client_factory=lambda _settings: client, request_factory=request_factory
    )
    with pytest.raises(SpeechQuotaExceededError):
        transcribe_upload(
            b"private-audio-bytes", "audio/wav", "chirp_3", transcriber=transcriber,
            language="telugu", duration_reader=lambda _path: 3
        )

    assert "category=quota" in caplog.text
    assert "exception_class=ResourceExhausted" in caplog.text
    assert "private-audio-bytes" not in caplog.text
    assert "resident audio" not in caplog.text


def test_invalid_cloud_or_duration_settings_are_rejected(monkeypatch):
    enable_google_stt(monkeypatch)
    monkeypatch.setenv("SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT", "1801")
    with pytest.raises(SpeechConfigurationError):
        SpeechSettings.from_env()

    monkeypatch.setenv("SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT", "1800")
    monkeypatch.setenv("SARE_MAX_VOICE_SECONDS", "31")
    with pytest.raises(SpeechConfigurationError):
        SpeechSettings.from_env()

@pytest.mark.parametrize('language,code', [
    ('english','en-IN'), ('tamil','ta-IN'), ('hindi','hi-IN'),
    ('malayalam','ml-IN'), ('telugu','te-IN'), ('kannada','kn-IN'),
])
def test_selected_language_reaches_mock_google_request(tmp_path, monkeypatch, language, code):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)
    client = FakeSpeechClient(transcript='B Block ல lift work ஆகல')
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: client, request_factory=request_factory)
    result = transcribe_upload(b'audio', 'audio/webm', 'chirp_3', transcriber=transcriber,
                               language=language, duration_reader=lambda _: 1)
    assert client.requests[0]['language'] == code
    assert result['transcript'] == 'B Block ல lift work ஆகல'


def test_missing_project_returns_clear_voice_error_and_text_still_works(monkeypatch):
    from fastapi import HTTPException
    from app import main
    monkeypatch.delenv('SARE_GOOGLE_STT_PROJECT_ID', raising=False)
    monkeypatch.setattr(main, 'transcribe_upload', lambda *args, **kwargs: SpeechSettings.from_env())
    with pytest.raises(HTTPException) as error:
        main._transcribe_resident_audio(b'audio', SimpleNamespace(headers={'content-type': 'audio/wav'}), 'chirp_3', 'tamil')
    assert error.value.status_code == 503
    assert 'SARE_GOOGLE_STT_PROJECT_ID' in error.value.detail
    candidate = main.prepare_resident_text_intake(main.ResidentTextIntake(description='B Block lift broken', language='english'))
    assert candidate['category'] == 'LIFT'

@pytest.mark.parametrize('language,code', [
    ('english', 'en-IN'), ('tamil', 'ta-IN'), ('hindi', 'hi-IN'),
    ('malayalam', 'ml-IN'), ('telugu', 'te-IN'), ('kannada', 'kn-IN'),
])
def test_real_request_builder_uses_selected_language_without_network(monkeypatch, language, code):
    enable_google_stt(monkeypatch)
    request = GoogleSpeechV2Transcriber._request(b'audio', language, SpeechSettings.from_env())
    assert list(request.config.language_codes) == [code]
    assert request.config.model == 'chirp_3'


def test_auto_chirp_request_and_detected_language(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_google_stt(monkeypatch)
    settings = SpeechSettings.from_env()
    request = GoogleSpeechV2Transcriber._request(b'audio', None, settings)
    assert list(request.config.language_codes) == ['auto']
    assert request.config.model == 'chirp_3'
    assert '/locations/us/' in request.recognizer
    client = FakeSpeechClient()
    client.recognize = lambda request: SimpleNamespace(results=[SimpleNamespace(
        language_code='ta-IN', alternatives=[SimpleNamespace(transcript='அசல் உரை')])])
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: client)
    audio = tmp_path / 'voice.wav'
    audio.write_bytes(b'audio')
    result = transcriber.transcribe(audio, 'chirp_3')
    assert result['detected_language'] == 'ta-IN'
    assert result['transcript'] == 'அசல் உரை'
