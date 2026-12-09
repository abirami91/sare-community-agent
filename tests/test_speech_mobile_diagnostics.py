"""Offline tests using real decoded media and fake speech responses."""
from array import array
from io import BytesIO
import logging
import math
from types import SimpleNamespace

import av
import pytest
from fastapi import HTTPException

from app import database, main
from app.speech import (AudioDecodeError, NoRecognizableSpeechError, SpeechQuotaExceededError,
                        TranscriptionError, UnsupportedAudioError, GoogleSpeechV2Transcriber,
                        inspect_audio, transcribe_upload)


def encoded_audio(container, codec, *, silent=False):
    output = BytesIO()
    with av.open(output, mode='w', format=container) as media:
        stream = media.add_stream(codec, rate=48000)
        stream.layout = 'mono'
        frame = av.AudioFrame(format='s16', layout='mono', samples=48000)
        frame.sample_rate = 48000
        samples = array('h', (0 if silent else int(5000 * math.sin(2 * math.pi * 440 * i / 48000)) for i in range(48000)))
        frame.planes[0].update(samples.tobytes())
        for packet in stream.encode(frame):
            media.mux(packet)
        for packet in stream.encode():
            media.mux(packet)
    return output.getvalue()


@pytest.mark.parametrize(('container','codec','mime','expected'), [
    ('mp4','aac','audio/mp4;codecs=mp4a.40.2','aac'),
    ('webm','libopus','audio/webm;codecs=opus','opus'),
])
@pytest.mark.parametrize('silent', [False, True])
def test_real_mobile_media_decodes_with_privacy_safe_diagnostics(container, codec, mime, expected, silent, caplog):
    data = encoded_audio(container, codec, silent=silent)
    seen = []
    class Fake:
        def transcribe(self, audio, model, *, language=None):
            seen.append((audio, audio.getvalue(), language))
            return {'transcript':'private transcript'}
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        result = transcribe_upload(data, mime, 'chirp_3', transcriber=Fake(), language='tamil')
    assert result['transcript'] == 'private transcript'
    assert 0.9 <= result['duration_seconds'] <= 1.1
    assert seen[0][0].closed and seen[0][1] == data and seen[0][2] == 'tamil'
    assert f'codec={expected}' in caplog.text and f'browser_mime={mime}' in caplog.text
    assert 'sample_rate_hz=48000' in caplog.text and 'channels=1' in caplog.text
    assert ('first_5s_signal=low' if silent else 'first_5s_signal=present') in caplog.text
    assert 'full_level_dbfs=' in caplog.text
    assert ('full_level_dbfs=-96.0' in caplog.text) is silent
    assert 'private transcript' not in caplog.text and repr(data) not in caplog.text


def test_raw_aac_is_not_claimed_as_supported_container():
    data = encoded_audio('adts','aac')
    called = []
    class Fake:
        def transcribe(self, *args, **kwargs):
            called.append(True)
    with pytest.raises(UnsupportedAudioError):
        transcribe_upload(data, 'audio/aac', 'chirp_3', transcriber=Fake(), language='english')
    assert not called


@pytest.mark.parametrize('results', [[], [SimpleNamespace(alternatives=[])],
    [SimpleNamespace(alternatives=[SimpleNamespace(transcript='   ')])]])
def test_empty_google_response_is_distinct_and_keeps_quota_reservation(tmp_path, monkeypatch, caplog, results):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'usage.db'))
    database.init_db()
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'test-project')
    client = SimpleNamespace(recognize=lambda request: SimpleNamespace(results=results))
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: client, request_factory=lambda audio, language, settings: {})
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        with pytest.raises(NoRecognizableSpeechError):
            transcribe_upload(b'private-audio', 'audio/mp4', 'chirp_3', transcriber=transcriber,
                              language='tamil', duration_reader=lambda _: 2)
    usage = database.get_speech_usage('test-project')[0]
    assert usage['seconds_reserved'] == 2 and usage['seconds_succeeded'] == 0
    assert f'result_count={len(results)}' in caplog.text
    assert f'alternative_count={sum(len(r.alternatives) for r in results)}' in caplog.text
    assert 'empty_transcript=True' in caplog.text and 'language_code=ta-IN' in caplog.text
    assert 'private-audio' not in caplog.text


def test_nonempty_later_alternative_is_not_discarded(tmp_path, monkeypatch):
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'test-project')
    response = SimpleNamespace(results=[SimpleNamespace(alternatives=[SimpleNamespace(transcript=' '),
                                                                        SimpleNamespace(transcript='private text')])])
    client = SimpleNamespace(recognize=lambda request: response)
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: client, request_factory=lambda *args: {})
    assert transcriber.transcribe(BytesIO(b'mock'), 'chirp_3', language='tamil')['transcript'] == 'private text'


def test_google_segments_keep_word_boundaries(monkeypatch):
    monkeypatch.setenv('SARE_GOOGLE_STT_PROJECT_ID', 'test-project')
    response = SimpleNamespace(results=[
        SimpleNamespace(alternatives=[SimpleNamespace(transcript=text)])
        for text in ('முதல் பகுதி', 'இரண்டாம் பகுதி', ' மூன்றாம் பகுதி')
    ])
    client = SimpleNamespace(recognize=lambda request: response)
    transcriber = GoogleSpeechV2Transcriber(client_factory=lambda _: client, request_factory=lambda *args: {})
    assert transcriber.transcribe(BytesIO(b'mock'), 'chirp_3', language='tamil')['transcript'] == (
        'முதல் பகுதி இரண்டாம் பகுதி மூன்றாம் பகுதி'
    )


def test_first_audio_stream_is_decoded_when_video_precedes_it():
    output = BytesIO()
    with av.open(output, mode='w', format='mp4') as media:
        video = media.add_stream('mpeg4', rate=24)
        video.width, video.height, video.pix_fmt = 16, 16, 'yuv420p'
        stream = media.add_stream('aac', rate=48000)
        stream.layout = 'mono'
        image = av.VideoFrame(16, 16, 'yuv420p')
        for plane in image.planes:
            plane.update(bytes(plane.buffer_size))
        for packet in video.encode(image):
            media.mux(packet)
        for packet in video.encode():
            media.mux(packet)
        frame = av.AudioFrame(format='s16', layout='mono', samples=48000)
        frame.sample_rate = 48000
        frame.planes[0].update(array('h', [3000] * 48000).tobytes())
        for packet in stream.encode(frame):
            media.mux(packet)
        for packet in stream.encode():
            media.mux(packet)
    with av.open(BytesIO(output.getvalue())) as media:
        assert media.streams.audio[0].index == 1
    info = inspect_audio(BytesIO(output.getvalue()))
    assert info['codec'] == 'aac'
    assert info['signal'] == 'present'


@pytest.mark.parametrize(('exc','code','status'), [
    (NoRecognizableSpeechError('empty'), 'no_speech', 422),
    (UnsupportedAudioError('format'), 'unsupported_format', 415),
    (AudioDecodeError('bad'), 'recording_failed', 422),
    (SpeechQuotaExceededError('quota'), 'quota_exceeded', 429),
    (TranscriptionError('provider'), 'provider_unavailable', 503),
])
def test_http_voice_error_categories(monkeypatch, exc, code, status):
    def fail(*args, **kwargs):
        raise exc
    monkeypatch.setattr(main, 'transcribe_upload', fail)
    with pytest.raises(HTTPException) as error:
        main._transcribe_resident_audio(b'audio', SimpleNamespace(headers={'content-type':'audio/mp4'}), 'chirp_3', 'tamil')
    assert error.value.status_code == status and error.value.headers['X-SARE-Voice-Error'] == code


@pytest.mark.parametrize(('scenario','language','expected'), [
    ('no_speech','english','No speech was recognized'),
    ('no_speech_bad_body','english','No speech was recognized'),
    ('unsupported_format','english','recording format is not supported'),
    ('recording_failed','english','recording could not be read'),
    ('quota_exceeded','english','voice limit has been reached'),
    ('provider_unavailable','english','temporarily unavailable'),
    ('empty','english','recording could not be read'),
    ('fallback','english','temporarily unavailable'),
    ('no_speech','tamil','பேச்சை அறிய முடியவில்லை'),
])
def test_browser_displays_specific_localized_voice_errors(scenario, language, expected):
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['node', str(root / 'tests/voice_error_harness.js'),
                             str(root / 'app/static/app.js'), scenario, language],
                            capture_output=True, text=True, timeout=5, check=True)
    assert expected in result.stdout


def test_failed_recognition_closes_in_memory_recording(caplog):
    seen = []
    class Fake:
        def transcribe(self, audio, *args, **kwargs):
            seen.append(audio)
            raise NoRecognizableSpeechError('No speech')
    with caplog.at_level(logging.INFO, logger='uvicorn.error'):
        with pytest.raises(NoRecognizableSpeechError):
            transcribe_upload(b'private-bytes', 'audio/mp4;codecs=private-metadata', 'chirp_3',
                              transcriber=Fake(), language='tamil', duration_reader=lambda _: 1)
    assert seen[0].closed
    assert 'browser_mime=audio/mp4' in caplog.text
    assert 'private-metadata' not in caplog.text and 'private-bytes' not in caplog.text
