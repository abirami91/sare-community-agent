"""Local, review-first audio transcription helpers.

No model is imported or loaded when this module is imported. Audio is written
only to a temporary file for decoding/transcription and is deleted in all
outcomes.
"""

from __future__ import annotations

import os
import tempfile
from math import isfinite
from pathlib import Path
from typing import Any, Callable


SUPPORTED_STT_MODELS = ("base", "small")
FASTER_WHISPER_LANGUAGE_CODES = {
    "english": "en",
    "tamil": "ta",
    "hindi": "hi",
    "malayalam": "ml",
    "telugu": "te",
    "kannada": "kn",
}
SUPPORTED_AUDIO_TYPES = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/ogg": ".ogg",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
}
DEFAULT_MAX_AUDIO_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_AUDIO_SECONDS = 300.0


class AudioValidationError(ValueError):
    """The upload is absent, too large, unsupported, or exceeds a safe bound."""


class AudioDecodeError(ValueError):
    """The submitted bytes cannot be decoded as a non-empty audio stream."""


class TranscriptionError(RuntimeError):
    """Local Faster-Whisper did not produce a reviewable transcript."""


def default_stt_model() -> str:
    configured = os.getenv("SARE_STT_MODEL", "base").lower()
    return configured if configured in SUPPORTED_STT_MODELS else "base"


def max_audio_bytes() -> int:
    return int(os.getenv("SARE_MAX_VOICE_BYTES", str(DEFAULT_MAX_AUDIO_BYTES)))


def max_audio_seconds() -> float:
    return float(os.getenv("SARE_MAX_VOICE_SECONDS", str(DEFAULT_MAX_AUDIO_SECONDS)))


def _valid_duration(value: Any) -> float | None:
    """Return a positive finite duration, or ``None`` for unusable metadata."""
    try:
        duration = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return duration if isfinite(duration) and duration > 0 else None


def read_audio_duration(
    path: str | Path,
    *,
    maximum_seconds: float | None = None,
    maximum_bytes: int | None = None,
) -> float:
    """Return an audio duration, decoding frames when timing metadata is absent.

    WebM/Ogg recordings made by browsers can have usable audio packets but no
    container or stream duration.  Metadata remains the fast path.  The frame
    fallback stops as soon as it crosses the configured duration limit, so a
    malformed upload cannot make validation decode indefinitely.
    """
    maximum_seconds = max_audio_seconds() if maximum_seconds is None else maximum_seconds
    maximum_bytes = max_audio_bytes() if maximum_bytes is None else maximum_bytes
    if not isfinite(maximum_seconds) or maximum_seconds <= 0:
        raise AudioValidationError("Audio duration limit must be a positive finite value.")
    if maximum_bytes < 0:
        raise AudioValidationError("Audio size limit must not be negative.")

    audio_path = Path(path)
    try:
        if audio_path.stat().st_size > maximum_bytes:
            raise AudioValidationError(f"Audio upload exceeds the {maximum_bytes}-byte limit.")
    except AudioValidationError:
        raise
    except OSError as exc:
        raise AudioDecodeError(f"Audio could not be read: {exc}") from exc

    try:
        import av

        with av.open(str(audio_path)) as container:
            audio_streams = [stream for stream in container.streams if stream.type == "audio"]
            if not audio_streams:
                raise AudioDecodeError("The upload has no audio stream.")

            duration = _valid_duration(
                container.duration / av.time_base if container.duration is not None else None
            )
            if duration is None:
                stream = audio_streams[0]
                duration = _valid_duration(
                    stream.duration * stream.time_base
                    if stream.duration is not None and stream.time_base is not None
                    else None
                )
            if duration is not None:
                return duration

            decoded_seconds = 0.0
            decoded_frames = 0
            for frame in container.decode(audio=audio_streams[0].index):
                samples = getattr(frame, "samples", None)
                sample_rate = getattr(frame, "sample_rate", None)
                if not isinstance(samples, int) or samples <= 0:
                    continue
                if not isinstance(sample_rate, int) or sample_rate <= 0:
                    raise AudioDecodeError("Audio frames have no usable sample rate.")
                decoded_frames += 1
                decoded_seconds += samples / sample_rate
                if decoded_seconds > maximum_seconds:
                    raise AudioValidationError(
                        f"Audio duration exceeds the {maximum_seconds:g}-second limit."
                    )
            if not decoded_frames or decoded_seconds <= 0:
                raise AudioDecodeError("The upload contains no decodable audio frames.")
            return decoded_seconds
    except (AudioDecodeError, AudioValidationError):
        raise
    except Exception as exc:
        raise AudioDecodeError(f"Audio could not be decoded: {exc}") from exc


class FasterWhisperTranscriber:
    """Lazily load and reuse local CPU/int8 Faster-Whisper Base/Small models."""

    def __init__(self) -> None:
        self._models: dict[str, Any] = {}

    def _model_for(self, model_name: str) -> Any:
        if model_name not in SUPPORTED_STT_MODELS:
            raise TranscriptionError(f"Unsupported STT model: {model_name}")
        if model_name not in self._models:
            try:
                from faster_whisper import WhisperModel

                self._models[model_name] = WhisperModel(
                    model_name,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
            except Exception as exc:
                raise TranscriptionError(f"Local Faster-Whisper model could not be loaded: {exc}") from exc
        return self._models[model_name]

    def transcribe(
        self,
        audio_path: str | Path,
        model_name: str,
        *,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe in the selected language, or detect it when none is configured."""
        model = self._model_for(model_name)
        selected_language_code = FASTER_WHISPER_LANGUAGE_CODES.get(language)
        transcribe_options = {
            "beam_size": 5,
            "task": "transcribe",
            "vad_filter": True,
        }
        # Omit language entirely for ``other``, unset, or unrecognised values so
        # Faster-Whisper retains its automatic language detection behavior.
        if selected_language_code is not None:
            transcribe_options["language"] = selected_language_code
        try:
            segments, info = model.transcribe(str(audio_path), **transcribe_options)
            # Do not strip, correct, translate, or otherwise alter STT output.
            transcript = "".join(segment.text for segment in segments)
        except Exception as exc:
            raise TranscriptionError(f"Local transcription failed: {exc}") from exc
        if not transcript or not transcript.strip():
            raise TranscriptionError("No speech was transcribed; please retry or enter English manually.")
        return {
            "transcript": transcript,
            "detected_language": getattr(info, "language", None),
            "language_probability": getattr(info, "language_probability", None),
        }


def transcribe_upload(
    audio: bytes,
    content_type: str | None,
    model_name: str,
    *,
    transcriber: FasterWhisperTranscriber,
    language: str | None = None,
    duration_reader: Callable[..., float] = read_audio_duration,
    maximum_bytes: int | None = None,
    maximum_seconds: float | None = None,
) -> dict[str, Any]:
    """Validate, temporarily decode, transcribe, and delete an uploaded audio body."""
    if not audio:
        raise AudioValidationError("Audio upload is empty.")
    maximum_bytes = max_audio_bytes() if maximum_bytes is None else maximum_bytes
    maximum_seconds = max_audio_seconds() if maximum_seconds is None else maximum_seconds
    if len(audio) > maximum_bytes:
        raise AudioValidationError(f"Audio upload exceeds the {maximum_bytes}-byte limit.")

    normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
    suffix = SUPPORTED_AUDIO_TYPES.get(normalized_type)
    if suffix is None:
        formats = ", ".join(sorted(SUPPORTED_AUDIO_TYPES))
        raise AudioValidationError(f"Unsupported audio Content-Type. Use one of: {formats}.")

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="sare-voice-", suffix=suffix, delete=False) as temporary:
            temporary.write(audio)
            temp_path = Path(temporary.name)
        # Custom readers used by callers/tests retain the original one-argument
        # contract.  The built-in reader receives the active limits so its frame
        # fallback can stop decoding as soon as the upload is overlong.
        if duration_reader is read_audio_duration:
            duration_seconds = duration_reader(
                temp_path,
                maximum_seconds=maximum_seconds,
                maximum_bytes=maximum_bytes,
            )
        else:
            duration_seconds = duration_reader(temp_path)
        if duration_seconds > maximum_seconds:
            raise AudioValidationError(
                f"Audio duration exceeds the {maximum_seconds:g}-second limit."
            )
        result = transcriber.transcribe(temp_path, model_name, language=language)
        transcript = result.get("transcript") if isinstance(result, dict) else None
        if not isinstance(transcript, str) or not transcript.strip():
            raise TranscriptionError("No speech was transcribed; please retry or enter English manually.")
        return {**result, "duration_seconds": duration_seconds, "model": model_name}
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
