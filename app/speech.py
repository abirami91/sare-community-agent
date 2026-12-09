"""Google Cloud Speech-to-Text V2 with bounded in-memory audio handling."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
from io import BytesIO
from math import isfinite, log10, sqrt
from array import array
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from app import database


LOGGER = logging.getLogger(__name__)
DIAGNOSTIC_LOGGER = logging.getLogger("uvicorn.error")


GOOGLE_STT_LANGUAGE_CODES = {
    "english": "en-IN",
    "tamil": "ta-IN",
    "hindi": "hi-IN",
    "malayalam": "ml-IN",
    "telugu": "te-IN",
    "kannada": "kn-IN",
}
# Google documents all six selected languages for Chirp 3 in both multi-regions.
# Tamil, Malayalam, Telugu, and Kannada are Preview for Chirp 3 as of 2026-11.
GOOGLE_STT_SUPPORTED_PROFILES = {
    ("us", "chirp_3"): frozenset(GOOGLE_STT_LANGUAGE_CODES.values()),
    ("eu", "chirp_3"): frozenset(GOOGLE_STT_LANGUAGE_CODES.values()),
}
SUPPORTED_AUDIO_TYPES = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
}
DEFAULT_MAX_AUDIO_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_AUDIO_SECONDS = 30.0
MAX_ALLOWED_VOICE_SECONDS = 30.0
DEFAULT_GOOGLE_STT_DAILY_SECONDS_LIMIT = 1_800.0
MAX_CONFIGURED_GOOGLE_STT_DAILY_SECONDS_LIMIT = 1_800.0
PACIFIC_TIME = ZoneInfo("America/Los_Angeles")


class AudioValidationError(ValueError):
    """The upload is absent, too large, unsupported, or exceeds a safe bound."""


class AudioDecodeError(ValueError):
    """The submitted bytes cannot be decoded as a non-empty audio stream."""


class UnsupportedAudioError(AudioValidationError):
    """The recording format is not supported by the speech provider."""


class TranscriptionError(RuntimeError):
    """A transcription provider did not produce a reviewable transcript."""


class NoRecognizableSpeechError(TranscriptionError):
    """The provider returned no recognizable speech."""


class SpeechConfigurationError(TranscriptionError):
    """A required, non-secret speech setting is missing or unsupported."""


class SpeechQuotaExceededError(TranscriptionError):
    """A local daily Cloud Speech duration limit would be exceeded."""


@dataclass(frozen=True)
class SpeechSettings:
    project_id: str | None
    location: str
    model: str
    daily_seconds_limit: float

    @classmethod
    def from_env(cls) -> "SpeechSettings":
        raw_max_seconds = os.getenv("SARE_MAX_VOICE_SECONDS", str(DEFAULT_MAX_AUDIO_SECONDS)).strip()
        try:
            max_seconds = float(raw_max_seconds)
        except ValueError as exc:
            raise SpeechConfigurationError("SARE_MAX_VOICE_SECONDS must be a positive number.") from exc
        if not isfinite(max_seconds) or max_seconds <= 0 or max_seconds > MAX_ALLOWED_VOICE_SECONDS:
            raise SpeechConfigurationError(
                f"SARE_MAX_VOICE_SECONDS must be greater than zero and no more than {MAX_ALLOWED_VOICE_SECONDS:g}."
            )

        raw_daily_limit = os.getenv(
            "SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT", str(DEFAULT_GOOGLE_STT_DAILY_SECONDS_LIMIT)
        ).strip()
        try:
            daily_seconds_limit = float(raw_daily_limit)
        except ValueError as exc:
            raise SpeechConfigurationError(
                "SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT must be a positive number."
            ) from exc
        if (
            not isfinite(daily_seconds_limit)
            or daily_seconds_limit <= 0
            or daily_seconds_limit > MAX_CONFIGURED_GOOGLE_STT_DAILY_SECONDS_LIMIT
        ):
            raise SpeechConfigurationError(
                "SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT must be greater than zero and no more than 1800."
            )

        project_id = os.getenv("SARE_GOOGLE_STT_PROJECT_ID", "").strip() or None
        location = os.getenv("SARE_GOOGLE_STT_LOCATION", "us").strip().lower()
        model = os.getenv("SARE_GOOGLE_STT_MODEL", "chirp_3").strip().lower()
        if project_id is None:
            raise SpeechConfigurationError("SARE_GOOGLE_STT_PROJECT_ID is required for voice transcription.")
        if (location, model) not in GOOGLE_STT_SUPPORTED_PROFILES:
            raise SpeechConfigurationError("The configured Google STT region/model profile is not supported.")
        return cls(project_id, location, model, daily_seconds_limit)


@dataclass(frozen=True)
class SpeechUsageReservation:
    project_id: str
    provider: str
    usage_date: str
    duration_seconds: float


def max_audio_bytes() -> int:
    return int(os.getenv("SARE_MAX_VOICE_BYTES", str(DEFAULT_MAX_AUDIO_BYTES)))


def max_audio_seconds() -> float:
    """Return the validated 30-second-or-less server-side duration policy."""
    try:
        value = float(os.getenv("SARE_MAX_VOICE_SECONDS", str(DEFAULT_MAX_AUDIO_SECONDS)))
    except ValueError as exc:
        raise SpeechConfigurationError("SARE_MAX_VOICE_SECONDS must be a positive number.") from exc
    if not isfinite(value) or not 0 < value <= MAX_ALLOWED_VOICE_SECONDS:
        raise SpeechConfigurationError("SARE_MAX_VOICE_SECONDS must be greater than zero and no more than 30.")
    return value


def supports_google_stt_language(language: str | None, settings: SpeechSettings | None = None) -> bool:
    settings = settings or SpeechSettings.from_env()
    if language is None or language == "auto":
        return (settings.location, settings.model) in GOOGLE_STT_SUPPORTED_PROFILES
    code = GOOGLE_STT_LANGUAGE_CODES.get(language or "")
    return bool(
        code
        and (settings.location, settings.model) in GOOGLE_STT_SUPPORTED_PROFILES
        and code in GOOGLE_STT_SUPPORTED_PROFILES[(settings.location, settings.model)]
    )


def public_voice_configuration() -> dict[str, Any]:
    """Browser-safe provider state; deliberately excludes project and credentials."""
    try:
        SpeechSettings.from_env()
        return {"provider": "google_stt_v2", "cloud_stt_enabled": True,
                "maximum_recording_seconds": max_audio_seconds(), "available": True}
    except SpeechConfigurationError as exc:
        return {"provider": "google_stt_v2", "cloud_stt_enabled": True,
                "maximum_recording_seconds": 30.0, "available": False, "error": str(exc)}


def _valid_duration(value: Any) -> float | None:
    """Return a positive finite duration, or ``None`` for unusable metadata."""
    try:
        duration = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return duration if isfinite(duration) and duration > 0 else None


def read_audio_duration(
    path: str | Path | BytesIO,
    *,
    maximum_seconds: float | None = None,
    maximum_bytes: int | None = None,
) -> float:
    """Return a duration, falling back to bounded frame decoding when needed."""
    maximum_seconds = max_audio_seconds() if maximum_seconds is None else maximum_seconds
    maximum_bytes = max_audio_bytes() if maximum_bytes is None else maximum_bytes
    if not isfinite(maximum_seconds) or maximum_seconds <= 0:
        raise AudioValidationError("Audio duration limit must be a positive finite value.")
    if maximum_bytes < 0:
        raise AudioValidationError("Audio size limit must not be negative.")

    audio_path = path if isinstance(path, BytesIO) else Path(path)
    try:
        size = len(audio_path.getbuffer()) if isinstance(audio_path, BytesIO) else audio_path.stat().st_size
        if size > maximum_bytes:
            raise AudioValidationError(f"Audio upload exceeds the {maximum_bytes}-byte limit.")
    except AudioValidationError:
        raise
    except OSError as exc:
        raise AudioDecodeError(f"Audio could not be read: {exc}") from exc

    try:
        import av

        if isinstance(audio_path, BytesIO):
            audio_path.seek(0)
        with av.open(audio_path if isinstance(audio_path, BytesIO) else str(audio_path)) as container:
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
            for frame in container.decode(audio_streams[0]):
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
        raise AudioDecodeError("Audio could not be decoded.") from exc


def inspect_audio(path: str | Path | BytesIO) -> dict[str, Any]:
    """Inspect bounded decoded samples; never retain samples or log file metadata."""
    import av

    if isinstance(path, BytesIO):
        path.seek(0)
    with av.open(path if isinstance(path, BytesIO) else str(path)) as container:
        stream = next((s for s in container.streams if s.type == 'audio'), None)
        if stream is None:
            raise AudioDecodeError('The upload has no audio stream.')
        formats = set((container.format.name or '').split(','))
        container_name = next((name for name in ('mp4', 'webm', 'ogg', 'wav', 'flac', 'mp3', 'aac')
                               if name in formats), 'other')
        codec = getattr(stream.codec_context, 'name', None) or 'unknown'
        codec = codec if codec in {'aac', 'opus', 'flac', 'mp3', 'pcm_s16le', 'pcm_mulaw', 'pcm_alaw'} else 'other'
        rate = getattr(stream.codec_context, 'sample_rate', None)
        channels = getattr(stream.codec_context, 'channels', None)
        rate = rate if isinstance(rate, int) and 0 < rate <= 384000 else None
        channels = channels if isinstance(channels, int) and 0 < channels <= 32 else None
        level, signal, full_level = None, 'unknown', None
        try:
            resampler = av.AudioResampler(format='s16', layout='mono', rate=16000)
            total, count, first_total, first_count = 0, 0, 0, 0
            # Bound work even if container metadata misreports its duration.
            for frame in container.decode(stream):
                for converted in resampler.resample(frame):
                    samples = array('h')
                    samples.frombytes(bytes(converted.planes[0])[:converted.samples * 2])
                    samples = samples[:max(0, 480000 - count)]
                    first = samples[:max(0, 80000 - first_count)]
                    first_total += sum(int(value) * int(value) for value in first)
                    first_count += len(first)
                    total += sum(int(value) * int(value) for value in samples)
                    count += len(samples)
                    if count >= 480000:
                        break
                if count >= 480000:
                    break
            if first_count:
                rms = sqrt(first_total / first_count) / 32768
                level = round(max(-96.0, 20 * log10(rms)), 1) if rms else -96.0
                signal = 'low' if level < -50 else 'present'
            if count:
                rms = sqrt(total / count) / 32768
                full_level = round(max(-96.0, 20 * log10(rms)), 1) if rms else -96.0
        except Exception:
            # Diagnostics must not prevent a valid recording from being used.
            pass
        return {'container': container_name, 'codec': codec, 'sample_rate_hz': rate,
                'channels': channels, 'level_dbfs': level, 'signal': signal,
                'full_level_dbfs': full_level}


class GoogleSpeechV2Transcriber:
    """Single-request Cloud Speech-to-Text V2 recognizer."""

    provider_name = "google_stt_v2"

    def __init__(
        self,
        client_factory: Callable[[SpeechSettings], object] | None = None,
        request_factory: Callable[[bytes, str | None, SpeechSettings], object] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._request_factory = request_factory or self._request
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._client_instance: object | None = None

    def validate_configuration(self) -> None:
        SpeechSettings.from_env()

    def reserve_duration(
        self, duration_seconds: float, *, language: str | None = None
    ) -> SpeechUsageReservation:
        settings = SpeechSettings.from_env()
        if not supports_google_stt_language(language, settings):
            raise TranscriptionError(
                "The selected language is not supported by the configured Google Cloud Speech profile."
            )
        now = self._now()
        usage_date = now.astimezone(PACIFIC_TIME).date().isoformat()
        reserved = database.reserve_speech_seconds(
            settings.project_id,
            self.provider_name,
            usage_date,
            duration_seconds,
            settings.daily_seconds_limit,
        )
        if not reserved:
            raise SpeechQuotaExceededError(
                "The local daily Google Cloud Speech limit has been reached. Please type your complaint."
            )
        return SpeechUsageReservation(
            settings.project_id, self.provider_name, usage_date, duration_seconds
        )

    def mark_success(self, reservation: SpeechUsageReservation) -> None:
        database.mark_speech_seconds_success(
            reservation.project_id,
            reservation.provider,
            reservation.usage_date,
            reservation.duration_seconds,
        )

    def transcribe(
        self, audio_path: str | Path | BytesIO, _model_name: str, *, language: str | None = None
    ) -> dict[str, Any]:
        settings = SpeechSettings.from_env()
        if not supports_google_stt_language(language, settings):
            raise TranscriptionError(
                "The selected language is not supported by the configured Google Cloud Speech profile."
            )
        mode = "auto" if language in (None, "auto") else "manual"
        try:
            client = self._client(settings)
            audio_bytes = audio_path.getvalue() if isinstance(audio_path, BytesIO) else Path(audio_path).read_bytes()
            request = self._request_factory(audio_bytes, language, settings)
        except Exception as exc:
            DIAGNOSTIC_LOGGER.warning("speech_diagnostic stage=request_setup result=failed mode=%s error_class=%s", mode, type(exc).__name__)
            if isinstance(exc, TranscriptionError):
                raise
            raise _safe_google_speech_error(exc) from exc
        requested_code = GOOGLE_STT_LANGUAGE_CODES.get(language or '', 'auto')
        DIAGNOSTIC_LOGGER.info("speech_diagnostic stage=provider_call result=started mode=%s region=%s model=%s language_code=%s recognizer=implicit method=recognize", mode, settings.location, settings.model, requested_code)
        try:
            response = client.recognize(request=request)
        except TranscriptionError:
            DIAGNOSTIC_LOGGER.warning("speech_diagnostic stage=provider_call result=failed mode=%s", mode)
            raise
        except Exception as exc:
            DIAGNOSTIC_LOGGER.warning("speech_diagnostic stage=provider_call result=failed mode=%s error_class=%s", mode, type(exc).__name__)
            raise _safe_google_speech_error(exc) from exc
        DIAGNOSTIC_LOGGER.info("speech_diagnostic stage=provider_call result=success mode=%s", mode)

        results = getattr(response, 'results', ()) or ()
        alternatives = sum(len(getattr(result, 'alternatives', ()) or ()) for result in results)
        # A result can contain empty alternatives. Preserve the first usable
        # alternative in each segment instead of treating the whole response
        # as empty solely because alternative zero is blank.
        selected = [(result, next((a.transcript for a in getattr(result, 'alternatives', ())
                                   if isinstance(getattr(a, 'transcript', None), str) and a.transcript.strip()), ''))
                    for result in results]
        selected = [(result, transcript) for result, transcript in selected if transcript]
        segments = [result for result, _ in selected]
        # Google returns separate utterances; preserve existing boundary spaces
        # and insert one when adjacent segments otherwise run together.
        transcript = ''
        for _, text in selected:
            if transcript and not transcript[-1].isspace() and not text[0].isspace():
                transcript += ' '
            transcript += text
        DIAGNOSTIC_LOGGER.info('speech_diagnostic stage=provider_response result_count=%d alternative_count=%d empty_transcript=%s',
                               len(results), alternatives, not bool(transcript.strip()))
        if not transcript or not transcript.strip():
            raise NoRecognizableSpeechError("No speech was transcribed; please retry or type your complaint.")
        codes = [getattr(result, "language_code", "") or "" for result in segments]
        primary = {code.split("-")[0].lower() for code in codes if isinstance(code, str) and code}
        missing = any(not isinstance(code, str) or not code for code in codes)
        detected = codes[0] if not missing and len(primary) == 1 else None
        # A manual selection is authoritative only when the provider supplied no code.
        if detected is None and not primary and mode == "manual":
            detected = GOOGLE_STT_LANGUAGE_CODES.get(language or "")
        report = "missing" if not primary else "mixed_or_incomplete" if missing or len(primary) != 1 else "single"
        safe_code = next(iter(primary)) if len(primary) == 1 and next(iter(primary)) in {"en", "ta", "hi", "ml", "te", "kn"} else "other_or_unknown"
        DIAGNOSTIC_LOGGER.info("speech_diagnostic stage=provider_response mode=%s language_report=%s detected=%s segment_count=%d confidence=unavailable translation=disabled", mode, report, safe_code, len(segments))
        return {
            "transcript": transcript,
            "detected_language": detected,
            "language_probability": None,
            "provider": self.provider_name,
            "model": settings.model,
        }

    def _client(self, settings: SpeechSettings) -> object:
        if self._client_instance is not None:
            return self._client_instance
        if self._client_factory is not None:
            self._client_instance = self._client_factory(settings)
            return self._client_instance
        try:
            from google.api_core.client_options import ClientOptions
            from google.cloud import speech_v2

            self._client_instance = speech_v2.SpeechClient(
                client_options=ClientOptions(
                    api_endpoint=f"{settings.location}-speech.googleapis.com",
                    quota_project_id=settings.project_id,
                )
            )
            return self._client_instance
        except ImportError as exc:
            raise TranscriptionError(
                "Google Cloud Speech support is not installed. Please type your complaint."
            ) from exc

    @staticmethod
    def _request(audio: bytes, language: str | None, settings: SpeechSettings) -> Any:
        try:
            from google.cloud import speech_v2
        except ImportError as exc:
            raise TranscriptionError(
                "Google Cloud Speech support is not installed. Please type your complaint."
            ) from exc
        return speech_v2.RecognizeRequest(
            recognizer=(
                f"projects/{settings.project_id}/locations/{settings.location}/recognizers/_"
            ),
            config=speech_v2.RecognitionConfig(
                auto_decoding_config=speech_v2.AutoDetectDecodingConfig(),
                language_codes=[GOOGLE_STT_LANGUAGE_CODES.get(language or "", "auto")],
                model=settings.model,
                features=speech_v2.RecognitionFeatures(enable_automatic_punctuation=True),
            ),
            content=audio,
        )


def _safe_google_speech_error(exc: Exception) -> TranscriptionError:
    """Keep provider details and resident audio out of API-facing errors."""
    name = type(exc).__name__
    rpc_code = getattr(exc, "code", None)
    rpc_status = getattr(rpc_code() if callable(rpc_code) else rpc_code, "name", None)
    if name in {"ResourceExhausted", "TooManyRequests"}:
        category = "quota"
        LOGGER.warning("Google STT V2 failed: category=%s exception_class=%s rpc_status=%s", category, name, rpc_status)
        return SpeechQuotaExceededError(
            "Google Cloud Speech quota is unavailable. Please type your complaint."
        )
    if name in {"Unauthenticated", "DefaultCredentialsError", "PermissionDenied"}:
        category = "authentication_or_iam"
        LOGGER.warning("Google STT V2 failed: category=%s exception_class=%s rpc_status=%s", category, name, rpc_status)
        return TranscriptionError(
            "Google Cloud Speech credentials or permissions are unavailable. Please type your complaint."
        )
    if name in {"InvalidArgument", "FailedPrecondition"}:
        category = "request_or_service_configuration"
        LOGGER.warning("Google STT V2 failed: category=%s exception_class=%s rpc_status=%s", category, name, rpc_status)
        return TranscriptionError(
            "Google Cloud Speech could not process this audio. Please retry or type your complaint."
        )
    category = "network_or_provider"
    LOGGER.warning("Google STT V2 failed: category=%s exception_class=%s rpc_status=%s", category, name, rpc_status)
    return TranscriptionError(
        "Google Cloud Speech is temporarily unavailable. Please retry or type your complaint."
    )


def transcribe_upload(
    audio: bytes,
    content_type: str | None,
    model_name: str,
    *,
    transcriber: Any,
    language: str | None = None,
    duration_reader: Callable[..., float] = read_audio_duration,
    maximum_bytes: int | None = None,
    maximum_seconds: float | None = None,
) -> dict[str, Any]:
    """Validate and transcribe once using an in-memory buffer only."""
    if not audio:
        raise AudioValidationError("Audio upload is empty.")
    maximum_bytes = max_audio_bytes() if maximum_bytes is None else maximum_bytes
    maximum_seconds = max_audio_seconds() if maximum_seconds is None else maximum_seconds
    if len(audio) > maximum_bytes:
        raise AudioValidationError(f"Audio upload exceeds the {maximum_bytes}-byte limit.")

    normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
    raw_mime = (content_type or '').lower().replace(' ', '').replace('"', '')
    safe_mimes = {'audio/mp4;codecs=mp4a.40.2', 'audio/webm;codecs=opus', 'audio/ogg;codecs=opus'}
    browser_mime = raw_mime if raw_mime in safe_mimes else (normalized_type if normalized_type in SUPPORTED_AUDIO_TYPES else 'unsupported')
    DIAGNOSTIC_LOGGER.info('speech_diagnostic stage=upload browser_mime=%s upload_bytes=%d', browser_mime, len(audio))
    suffix = SUPPORTED_AUDIO_TYPES.get(normalized_type)
    if suffix is None:
        formats = ", ".join(sorted(SUPPORTED_AUDIO_TYPES))
        raise UnsupportedAudioError(f"Unsupported audio Content-Type. Use one of: {formats}.")

    temp_path = BytesIO(audio)
    try:
        if duration_reader is read_audio_duration:
            duration_seconds = duration_reader(
                temp_path, maximum_seconds=maximum_seconds, maximum_bytes=maximum_bytes
            )
        else:
            duration_seconds = duration_reader(temp_path)
        if duration_seconds > maximum_seconds:
            raise AudioValidationError(
                f"Audio duration exceeds the {maximum_seconds:g}-second limit."
            )

        # MIME is supplied by the browser and therefore only logged through an
        # allowlist. The decoded metadata is likewise reduced to safe values.
        metadata = {'container': 'unknown', 'codec': 'unknown', 'sample_rate_hz': None,
                    'channels': None, 'level_dbfs': None, 'signal': 'unknown', 'full_level_dbfs': None}
        if duration_reader is read_audio_duration:
            try:
                metadata = inspect_audio(temp_path)
            except Exception:
                DIAGNOSTIC_LOGGER.info('speech_diagnostic stage=audio_inspection result=unavailable')
        DIAGNOSTIC_LOGGER.info('speech_diagnostic stage=audio_inspection browser_mime=%s upload_bytes=%d container=%s codec=%s duration_seconds=%.2f sample_rate_hz=%s channels=%s first_5s_level_dbfs=%s first_5s_signal=%s full_level_dbfs=%s',
            browser_mime, len(audio), metadata['container'], metadata['codec'], duration_seconds,
            metadata['sample_rate_hz'], metadata['channels'], metadata['level_dbfs'], metadata['signal'], metadata['full_level_dbfs'])
        supported_codecs = {'mp4': {'aac'}, 'webm': {'opus'}, 'ogg': {'opus'},
                            'wav': {'pcm_s16le', 'pcm_mulaw', 'pcm_alaw'}, 'aac': set()}
        allowed = supported_codecs.get(metadata['container'])
        if allowed is not None and metadata['codec'] not in allowed:
            raise UnsupportedAudioError('The audio container and codec are not supported. Please record again or type your complaint.')

        reservation = None
        reserve_duration = getattr(transcriber, "reserve_duration", None)
        if callable(reserve_duration):
            reservation = reserve_duration(duration_seconds, language=language)
        result = transcriber.transcribe(temp_path, model_name, language=language)
        transcript = result.get("transcript") if isinstance(result, dict) else None
        if not isinstance(transcript, str) or not transcript.strip():
            raise NoRecognizableSpeechError("No speech was transcribed; please retry or type your complaint.")
        if reservation is not None:
            transcriber.mark_success(reservation)
        return {
            **result,
            "duration_seconds": duration_seconds,
            "model": result.get("model", model_name),
            "provider": result.get("provider", getattr(transcriber, "provider_name", "unknown")),
        }
    finally:
        temp_path.close()
