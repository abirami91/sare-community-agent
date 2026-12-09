"""Safe Google Cloud Translation Advanced v3 adapter for typed intake.

The production provider is intentionally opt-in. ``mock`` is the default so
local development and automated tests cannot make billable requests. Speech
recognition is deliberately outside this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from typing import Callable
from zoneinfo import ZoneInfo

from app import database


# Add a language here when its NMT support and native-script intake behaviour
# have been verified. The API still requires the resident to select a language;
# it never guesses a source language from complaint text.
LANGUAGE_CODES = {
    "tamil": "ta",
    "hindi": "hi",
    "malayalam": "ml",
    "telugu": "te",
    "kannada": "kn",
}
TARGET_LANGUAGE = "en"
SUPPORTED_AUTOMATIC_INPUT_STYLES = frozenset({"native_script"})

GOOGLE_TRANSLATION_MODE_ENV = "SARE_TRANSLATION_MODE"
GOOGLE_PROJECT_ENV = "SARE_GOOGLE_TRANSLATION_PROJECT_ID"
DAILY_LIMIT_ENV = "SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT"
MONTHLY_LIMIT_ENV = "SARE_GOOGLE_TRANSLATION_MONTHLY_CHARACTER_LIMIT"
DEFAULT_DAILY_CHARACTER_LIMIT = 5_000
DEFAULT_MONTHLY_CHARACTER_LIMIT = 400_000
# The project quota supplied for this migration is 5,000 characters/day. This
# guard only permits lower application limits until that Cloud quota is changed.
MAX_CONFIGURED_DAILY_CHARACTER_LIMIT = 5_000
GOOGLE_LOCATION = "global"
NMT_MODEL_ID = "general/nmt"
GOOGLE_PROVIDER = "google_cloud_translation_v3"
MOCK_PROVIDER = "google_cloud_translation_v3_mock"
PACIFIC_TIME = ZoneInfo("America/Los_Angeles")


class TranslationUnavailableError(RuntimeError):
    """Translation could not safely produce an English draft."""

    intake_status = "TRANSLATION_FAILED"


class TranslationMockModeError(TranslationUnavailableError):
    """Default safe mode: request a resident-reviewed English description."""

    intake_status = "TRANSLATION_MOCK_MODE"


class TranslationQuotaExceededError(TranslationUnavailableError):
    """A local daily or monthly character limit would be exceeded."""

    intake_status = "TRANSLATION_QUOTA_EXHAUSTED"


class TranslationConfigurationError(TranslationUnavailableError):
    """A required non-secret runtime setting is missing or invalid."""

    intake_status = "TRANSLATION_CONFIGURATION_ERROR"


@dataclass(frozen=True)
class TranslationSettings:
    """Validated environment configuration. Credentials remain in ADC only."""

    mode: str
    project_id: str | None
    daily_character_limit: int
    monthly_character_limit: int

    @classmethod
    def from_env(cls) -> "TranslationSettings":
        mode = os.getenv(GOOGLE_TRANSLATION_MODE_ENV, "mock").strip().lower()
        if mode not in {"mock", "google"}:
            raise TranslationConfigurationError("Translation mode must be 'mock' or 'google'.")

        daily_limit = _positive_integer_env(DAILY_LIMIT_ENV, DEFAULT_DAILY_CHARACTER_LIMIT)
        monthly_limit = _positive_integer_env(MONTHLY_LIMIT_ENV, DEFAULT_MONTHLY_CHARACTER_LIMIT)
        if daily_limit > MAX_CONFIGURED_DAILY_CHARACTER_LIMIT:
            raise TranslationConfigurationError(
                f"{DAILY_LIMIT_ENV} cannot exceed {MAX_CONFIGURED_DAILY_CHARACTER_LIMIT} "
                "while the configured Google Cloud daily quota is 5,000 characters."
            )
        if monthly_limit < daily_limit:
            raise TranslationConfigurationError(
                f"{MONTHLY_LIMIT_ENV} must be at least {DAILY_LIMIT_ENV}."
            )

        project_id = os.getenv(GOOGLE_PROJECT_ENV, "").strip() or None
        if mode == "google" and project_id is None:
            raise TranslationConfigurationError(
                f"{GOOGLE_PROJECT_ENV} is required when translation mode is google."
            )
        return cls(mode, project_id, daily_limit, monthly_limit)


@dataclass(frozen=True)
class TranslationResult:
    text: str
    provider: str
    status: str


def _positive_integer_env(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise TranslationConfigurationError(f"{name} must be a positive integer.") from exc
    if value <= 0:
        raise TranslationConfigurationError(f"{name} must be a positive integer.")
    return value


def supports_automatic_translation(language: str, input_style: str) -> bool:
    """One extension point for future verified Romanized/code-mixed support."""
    return language in LANGUAGE_CODES and input_style in SUPPORTED_AUTOMATIC_INPUT_STYLES


class GoogleCloudNmtTranslator:
    """Translate verified native-script text with standard NMT when opted in.

    The Google client library and ADC are not touched in mock mode. Live calls
    are one text-only synchronous v3 request; this class never handles audio.
    """

    def __init__(
        self,
        client_factory: Callable[[], object] | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self._client_factory = client_factory
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._client_instance: object | None = None

    @property
    def provider_name(self) -> str:
        try:
            return MOCK_PROVIDER if TranslationSettings.from_env().mode == "mock" else GOOGLE_PROVIDER
        except TranslationConfigurationError:
            return GOOGLE_PROVIDER

    def validate_configuration(self) -> None:
        """Called during FastAPI startup; performs validation but no API call."""
        TranslationSettings.from_env()

    def translate_native_script(self, text: str, language: str) -> TranslationResult:
        source_language = LANGUAGE_CODES.get(language)
        if source_language is None:
            raise TranslationUnavailableError(
                "The selected language is not configured for Google Cloud Translation."
            )
        if not text or not text.strip():
            raise TranslationUnavailableError("The complaint text must not be blank.")

        settings = TranslationSettings.from_env()
        if settings.mode == "mock":
            raise TranslationMockModeError(
                "Translation is in safe mock mode. Enter a resident-reviewed English description."
            )

        assert settings.project_id is not None  # guaranteed by validated live settings
        cache_key = _cache_key(text, source_language)
        cached = database.get_translation_cache(cache_key)
        if cached is not None:
            return TranslationResult(
                text=cached["translated_text"],
                provider=GOOGLE_PROVIDER,
                status="TRANSLATED_GOOGLE_CLOUD_NMT_CACHE_HIT",
            )

        character_count = len(text)
        now = self._now()
        usage_day = now.astimezone(PACIFIC_TIME).date().isoformat()
        usage_month = usage_day[:7]
        reserved, limit_name = database.reserve_translation_characters(
            settings.project_id,
            usage_day,
            usage_month,
            character_count,
            settings.daily_character_limit,
            settings.monthly_character_limit,
        )
        if not reserved:
            raise TranslationQuotaExceededError(
                f"The local Google Cloud Translation {limit_name} character limit has been reached. "
                "Enter a resident-reviewed English description."
            )

        # No automatic retry: a failed request may still count against the
        # provider quota, and the reservation is intentionally retained.
        try:
            client = self._client()
            parent = f"projects/{settings.project_id}/locations/{GOOGLE_LOCATION}"
            response = client.translate_text(
                request={
                    "contents": [text],
                    "mime_type": "text/plain",
                    "source_language_code": source_language,
                    "target_language_code": TARGET_LANGUAGE,
                    "parent": parent,
                    "model": f"{parent}/models/{NMT_MODEL_ID}",
                }
            )
            translations = getattr(response, "translations", ())
            translated_text = getattr(translations[0], "translated_text", "") if translations else ""
        except Exception as exc:
            raise _safe_provider_error(exc) from exc

        if not isinstance(translated_text, str) or not translated_text.strip():
            raise TranslationUnavailableError(
                "Google Cloud Translation returned no English draft. Enter a resident-reviewed English description."
            )

        database.mark_translation_characters_success(
            settings.project_id, usage_day, usage_month, character_count
        )
        database.store_translation_cache(
            cache_key,
            source_language,
            TARGET_LANGUAGE,
            NMT_MODEL_ID,
            translated_text,
            character_count,
        )
        return TranslationResult(
            text=translated_text,
            provider=GOOGLE_PROVIDER,
            status="TRANSLATED_GOOGLE_CLOUD_NMT",
        )

    def _client(self) -> object:
        if self._client_instance is not None:
            return self._client_instance
        if self._client_factory is not None:
            self._client_instance = self._client_factory()
            return self._client_instance
        try:
            from google.cloud import translate_v3

            self._client_instance = translate_v3.TranslationServiceClient()
            return self._client_instance
        except ImportError as exc:
            raise TranslationUnavailableError(
                "Google Cloud Translation is not installed. Enter a resident-reviewed English description."
            ) from exc


def _cache_key(text: str, source_language: str) -> str:
    material = "\x1f".join((GOOGLE_PROVIDER, NMT_MODEL_ID, source_language, TARGET_LANGUAGE, text))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _safe_provider_error(exc: Exception) -> TranslationUnavailableError:
    """Never reflect provider detail, request text, tokens, or credentials."""
    name = type(exc).__name__
    if name in {"ResourceExhausted", "TooManyRequests"}:
        return TranslationQuotaExceededError(
            "Google Cloud Translation quota is unavailable. Enter a resident-reviewed English description."
        )
    if name in {"Unauthenticated", "DefaultCredentialsError", "PermissionDenied"}:
        return TranslationUnavailableError(
            "Google Cloud Translation credentials or permissions are unavailable. "
            "Enter a resident-reviewed English description."
        )
    return TranslationUnavailableError(
        "Google Cloud Translation is temporarily unavailable. Enter a resident-reviewed English description."
    )
