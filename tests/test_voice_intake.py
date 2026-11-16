import asyncio
from pathlib import Path
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import database, main
from app.speech import (
    AudioDecodeError,
    AudioValidationError,
    FasterWhisperTranscriber,
    TranscriptionError,
    read_audio_duration,
    transcribe_upload,
)
from app.translation import TranslationUnavailableError


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "voice.db"))
    database.init_db()


class StubTranscriber:
    def __init__(self, transcript=" raw transcript ", error=None):
        self.transcript = transcript
        self.error = error
        self.calls = []
        self.path = None

    def transcribe(self, path, model_name, *, language=None):
        self.path = Path(path)
        self.calls.append((self.path, model_name, language))
        assert self.path.is_file()
        if self.error:
            raise self.error
        return {
            "transcript": self.transcript,
            "detected_language": "ta",
            "language_probability": 0.61,
        }


class DummyRequest:
    def __init__(self, audio, content_type="audio/wav", content_length=None):
        self._audio = audio
        self.headers = {"content-type": content_type}
        if content_length is not None:
            self.headers["content-length"] = str(content_length)

    async def body(self):
        return self._audio

    async def stream(self):
        yield self._audio


class FakeAudioStream:
    type = "audio"
    index = 0
    duration = None
    time_base = None


class FakeAudioFrame:
    def __init__(self, samples, sample_rate):
        self.samples = samples
        self.sample_rate = sample_rate


class FakeAudioContainer:
    duration = None
    streams = [FakeAudioStream()]

    def __init__(self, frames):
        self.frames = frames
        self.decode_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def decode(self, *, audio):
        self.decode_calls.append(audio)
        yield from self.frames


def install_fake_av(monkeypatch, container):
    monkeypatch.setitem(
        sys.modules,
        "av",
        types.SimpleNamespace(time_base=1_000_000, open=lambda _path: container),
    )


def test_read_audio_duration_decodes_frames_when_browser_media_has_no_duration_metadata(
    tmp_path, monkeypatch
):
    audio = tmp_path / "safari-recording.webm"
    audio.write_bytes(b"valid-looking-browser-media")
    container = FakeAudioContainer([FakeAudioFrame(48_000, 48_000), FakeAudioFrame(24_000, 48_000)])
    install_fake_av(monkeypatch, container)

    assert read_audio_duration(audio, maximum_seconds=10, maximum_bytes=100) == 1.5
    assert container.decode_calls == [0]


def test_read_audio_duration_stops_fallback_decoding_at_duration_limit(monkeypatch):
    def frames():
        yield FakeAudioFrame(48_000, 48_000)
        yield FakeAudioFrame(48_000, 48_000)
        pytest.fail("fallback should stop before decoding more frames")

    container = FakeAudioContainer(frames())
    install_fake_av(monkeypatch, container)
    transcriber = StubTranscriber()

    with pytest.raises(AudioValidationError, match="duration exceeds the 1-second limit"):
        transcribe_upload(
            b"browser-media",
            "audio/webm",
            "base",
            transcriber=transcriber,
            maximum_bytes=100,
            maximum_seconds=1,
        )
    assert transcriber.calls == []


def test_read_audio_duration_rejects_oversized_and_malformed_media(tmp_path, monkeypatch):
    oversized = tmp_path / "oversized.webm"
    oversized.write_bytes(b"too-large")
    opened = False

    def should_not_open(_path):
        nonlocal opened
        opened = True
        raise AssertionError("oversized audio must be rejected before decoding")

    monkeypatch.setitem(sys.modules, "av", types.SimpleNamespace(time_base=1_000_000, open=should_not_open))
    with pytest.raises(AudioValidationError, match="exceeds the 3-byte limit"):
        read_audio_duration(oversized, maximum_seconds=10, maximum_bytes=3)
    assert opened is False

    malformed = tmp_path / "malformed.webm"
    malformed.write_bytes(b"not-a-media-container")
    monkeypatch.setitem(
        sys.modules,
        "av",
        types.SimpleNamespace(
            time_base=1_000_000,
            open=lambda _path: (_ for _ in ()).throw(ValueError("invalid data")),
        ),
    )
    with pytest.raises(AudioDecodeError, match="Audio could not be decoded"):
        read_audio_duration(malformed, maximum_seconds=10, maximum_bytes=100)

    empty_frames = FakeAudioContainer([])
    install_fake_av(monkeypatch, empty_frames)
    with pytest.raises(AudioDecodeError, match="no decodable audio frames"):
        read_audio_duration(malformed, maximum_seconds=10, maximum_bytes=100)


def test_transcribe_upload_returns_raw_text_and_deletes_temporary_audio():
    transcriber = StubTranscriber(transcript="  Bblock la lift work aala ")
    result = transcribe_upload(
        b"dummy-wave-data",
        "audio/wav; charset=binary",
        "base",
        transcriber=transcriber,
        duration_reader=lambda _path: 4.5,
        maximum_bytes=100,
        maximum_seconds=10,
    )

    assert result["transcript"] == "  Bblock la lift work aala "
    assert result["duration_seconds"] == 4.5
    assert result["model"] == "base"
    assert transcriber.calls[0][1] == "base"
    assert not transcriber.path.exists()


@pytest.mark.parametrize(
    ("selected_language", "expected_code"),
    [
        ("english", "en"),
        ("tamil", "ta"),
        ("hindi", "hi"),
        ("malayalam", "ml"),
        ("telugu", "te"),
        ("kannada", "kn"),
    ],
)
def test_selected_language_reaches_faster_whisper_model(selected_language, expected_code, monkeypatch):
    calls = []

    class FakeModel:
        def transcribe(self, audio_path, **kwargs):
            calls.append((audio_path, kwargs))
            return iter([SimpleNamespace(text=" unchanged ")]), SimpleNamespace(
                language=expected_code, language_probability=0.9
            )

    transcriber = FasterWhisperTranscriber()
    monkeypatch.setattr(transcriber, "_model_for", lambda _model_name: FakeModel())

    result = transcriber.transcribe("recording.wav", "base", language=selected_language)

    assert result["transcript"] == " unchanged "
    assert calls == [
        (
            "recording.wav",
            {"beam_size": 5, "task": "transcribe", "vad_filter": True, "language": expected_code},
        )
    ]


@pytest.mark.parametrize("selected_language", [None, "other"])
def test_faster_whisper_uses_automatic_detection_without_a_supported_selection(
    selected_language, monkeypatch
):
    calls = []

    class FakeModel:
        def transcribe(self, audio_path, **kwargs):
            calls.append((audio_path, kwargs))
            return iter([SimpleNamespace(text=" detected ")]), SimpleNamespace(
                language="ta", language_probability=0.9
            )

    transcriber = FasterWhisperTranscriber()
    monkeypatch.setattr(transcriber, "_model_for", lambda _model_name: FakeModel())

    transcriber.transcribe("recording.wav", "small", language=selected_language)

    assert calls == [("recording.wav", {"beam_size": 5, "task": "transcribe", "vad_filter": True})]


def test_transcribe_upload_forwards_selected_language_to_the_transcriber():
    transcriber = StubTranscriber()

    transcribe_upload(
        b"dummy-wave-data",
        "audio/wav",
        "base",
        transcriber=transcriber,
        language="tamil",
        duration_reader=lambda _path: 1,
    )

    assert transcriber.calls == [(transcriber.path, "base", "tamil")]


def test_importing_the_app_does_not_load_stt_or_translation_models():
    assert "faster_whisper" not in sys.modules
    assert "transformers" not in sys.modules


@pytest.mark.parametrize(
    ("audio", "content_type", "duration_reader", "maximum_bytes", "maximum_seconds", "error"),
    [
        (b"", "audio/wav", lambda _path: 1, 100, 10, AudioValidationError),
        (b"1234", "audio/wav", lambda _path: 1, 3, 10, AudioValidationError),
        (b"data", "text/plain", lambda _path: 1, 100, 10, AudioValidationError),
        (b"data", "audio/wav", lambda _path: 11, 100, 10, AudioValidationError),
        (b"data", "audio/wav", lambda _path: (_ for _ in ()).throw(AudioDecodeError("corrupt")), 100, 10, AudioDecodeError),
    ],
)
def test_transcribe_upload_rejects_empty_invalid_oversized_or_corrupt_audio(
    audio, content_type, duration_reader, maximum_bytes, maximum_seconds, error
):
    with pytest.raises(error):
        transcribe_upload(
            audio,
            content_type,
            "base",
            transcriber=StubTranscriber(),
            duration_reader=duration_reader,
            maximum_bytes=maximum_bytes,
            maximum_seconds=maximum_seconds,
        )


def test_transcribe_upload_handles_stt_failure_and_empty_transcript():
    with pytest.raises(TranscriptionError, match="model unavailable"):
        transcribe_upload(
            b"data", "audio/wav", "base", transcriber=StubTranscriber(error=TranscriptionError("model unavailable")),
            duration_reader=lambda _path: 1,
        )
    with pytest.raises(TranscriptionError, match="No speech was transcribed"):
        transcribe_upload(
            b"data", "audio/wav", "base", transcriber=StubTranscriber(transcript="   "),
            duration_reader=lambda _path: 1,
        )


def test_english_voice_preview_is_review_only_and_hands_off_to_typed_draft(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    raw = " The lift in B Block has not been working for three days. "
    monkeypatch.setattr(
        main,
        "transcribe_upload",
        lambda *_args, **_kwargs: {
            "transcript": raw,
            "detected_language": "en",
            "language_probability": 0.98,
            "duration_seconds": 3.0,
            "model": "base",
        },
    )

    preview = asyncio.run(
        main.preview_voice_complaint_intake(
            DummyRequest(b"audio"),
            block="B Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
            owner="MAINTENANCE_TEAM",
            urgent=False,
            language="english",
            input_style="native_script",
            model="base",
        )
    )
    assert preview["transcript"] == raw
    assert preview["transcript_accuracy_not_verified"] is True
    assert preview["audio_retained"] is False
    assert database.get_all_complaints() == []

    draft = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            text=preview["transcript"],
            language="english",
            input_style="native_script",
            block="B Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
        )
    )
    assert draft["draft_id"] == 1
    assert database.get_all_complaints() == []
    confirmed = main.confirm_complaint_draft(draft["draft_id"], main.Confirmation(confirmed=True))
    assert confirmed["description"] == raw.strip()


def test_voice_preview_preserves_native_or_code_mixed_metadata_without_translation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    transcript = "பி பிளாக் ல லிஃப்ட் மூனு நாளா வொர்க் ஆகல"
    calls = []
    monkeypatch.setattr(
        main,
        "transcribe_upload",
        lambda *_args, **_kwargs: {
            "transcript": transcript,
            "detected_language": "ta",
            "language_probability": 0.72,
            "duration_seconds": 4.0,
            "model": "small",
        },
    )
    monkeypatch.setattr(main, "get_translation_adapter", lambda: calls.append("called"))

    preview = asyncio.run(
        main.preview_voice_complaint_intake(
            DummyRequest(b"audio", "audio/webm"),
            block="B Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
            owner="MAINTENANCE_TEAM",
            urgent=False,
            language="tamil",
            input_style="code_mixed",
            model="small",
        )
    )
    assert preview["transcript"] == transcript
    assert preview["resident_metadata"]["input_style"] == "code_mixed"
    assert calls == []
    assert "POST /complaint-intake/typed" in preview["next_step"]
    assert database.get_all_complaints() == []


def test_voice_preview_forwards_resident_language_to_upload_transcription(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    received = {}

    def fake_transcribe_upload(*_args, **kwargs):
        received["language"] = kwargs["language"]
        return {
            "transcript": "லிஃப்ட் வேலை செய்யவில்லை",
            "detected_language": "ta",
            "language_probability": 0.9,
            "duration_seconds": 2.0,
            "model": "base",
        }

    monkeypatch.setattr(main, "transcribe_upload", fake_transcribe_upload)

    asyncio.run(
        main.preview_voice_complaint_intake(
            DummyRequest(b"audio"),
            block="B Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
            owner="MAINTENANCE_TEAM",
            urgent=False,
            language="tamil",
            input_style="native_script",
            model="base",
        )
    )

    assert received == {"language": "tamil"}


def test_voice_preview_rejects_declared_urgent_before_transcription(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "transcribe_upload", lambda *_args, **_kwargs: pytest.fail("transcribed"))

    with pytest.raises(HTTPException) as urgent:
        asyncio.run(
            main.preview_voice_complaint_intake(
                DummyRequest(b"audio"),
                block="B Block",
                category="LIFT",
                issue="LIFT_NOT_WORKING",
                owner="MAINTENANCE_TEAM",
                urgent=True,
                language="english",
                input_style="native_script",
                model="base",
            )
        )
    assert urgent.value.status_code == 409


def test_reviewed_native_voice_transcript_uses_existing_typed_failure_path(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)

    class FailingTranslator:
        def translate_native_script(self, _text, _language):
            raise TranslationUnavailableError("local translation unavailable")

    monkeypatch.setattr(main, "get_translation_adapter", lambda: FailingTranslator())
    intake = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            text="பி பிளாக்கில் லிஃப்ட் வேலை செய்யவில்லை.",
            language="tamil",
            input_style="native_script",
            block="B Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
        )
    )
    assert intake["intake_status"] == "TRANSLATION_FAILED"
    assert intake["draft_id"] is None
    assert database.get_all_complaints() == []
