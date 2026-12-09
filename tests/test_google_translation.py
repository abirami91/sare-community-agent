from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import database
from app import main
from app.translation import (
    GOOGLE_PROVIDER,
    GoogleCloudNmtTranslator,
    LANGUAGE_CODES,
    TranslationConfigurationError,
    TranslationMockModeError,
    TranslationQuotaExceededError,
    TranslationUnavailableError,
    supports_automatic_translation,
)


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "translation.db"))
    database.init_db()


def enable_fake_google(monkeypatch, *, daily="5000", monthly="400000"):
    monkeypatch.setenv("SARE_TRANSLATION_MODE", "google")
    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_PROJECT_ID", "test-project")
    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT", daily)
    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_MONTHLY_CHARACTER_LIMIT", monthly)


class FakeClient:
    def __init__(self, translated_text="Water is unavailable in A Block."):
        self.translated_text = translated_text
        self.requests = []

    def translate_text(self, request):
        self.requests.append(request)
        return SimpleNamespace(translations=[SimpleNamespace(translated_text=self.translated_text)])


def test_mock_mode_default_never_constructs_a_google_client(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    client_factory = lambda: pytest.fail("mock mode must not construct a Google client")

    with pytest.raises(TranslationMockModeError) as error:
        GoogleCloudNmtTranslator(client_factory=client_factory).translate_native_script(
            "ஏ பிளாக்கில் தண்ணீர் வரவில்லை.", "tamil"
        )

    assert error.value.intake_status == "TRANSLATION_MOCK_MODE"
    assert database.get_translation_usage("test-project") == {"daily": [], "monthly": []}


def test_default_mock_mode_preserves_original_text_and_requires_manual_english(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.delenv("SARE_TRANSLATION_MODE", raising=False)
    intake = main.TypedComplaintIntake(
        text="ஏ பிளாக்கில் தண்ணீர் வரவில்லை.",
        language="tamil",
        input_style="native_script",
        block="A Block",
        category="WATER",
        issue="NO_WATER",
    )

    response = main.create_typed_complaint_intake(intake)

    assert response["intake_status"] == "TRANSLATION_MOCK_MODE"
    assert response["draft_id"] is None
    assert response["original_text"] == intake.text
    assert response["translation_provider"] == "google_cloud_translation_v3_mock"
    assert database.get_all_complaints() == []


def test_google_nmt_request_cache_and_persistent_counters_are_offline(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_fake_google(monkeypatch)
    client = FakeClient()
    text = "ஏ பிளாக்கில் தண்ணீர் வரவில்லை."
    translator = GoogleCloudNmtTranslator(client_factory=lambda: client)

    first = translator.translate_native_script(text, "tamil")
    second = GoogleCloudNmtTranslator(client_factory=lambda: pytest.fail("cache miss")).translate_native_script(
        text, "tamil"
    )

    assert first.text == "Water is unavailable in A Block."
    assert first.provider == GOOGLE_PROVIDER
    assert first.status == "TRANSLATED_GOOGLE_CLOUD_NMT"
    assert second.status == "TRANSLATED_GOOGLE_CLOUD_NMT_CACHE_HIT"
    assert len(client.requests) == 1
    assert client.requests[0] == {
        "contents": [text],
        "mime_type": "text/plain",
        "source_language_code": "ta",
        "target_language_code": "en",
        "parent": "projects/test-project/locations/global",
        "model": "projects/test-project/locations/global/models/general/nmt",
    }
    usage = database.get_translation_usage("test-project")
    assert usage["daily"][0]["characters_reserved"] == len(text)
    assert usage["daily"][0]["characters_succeeded"] == len(text)
    assert usage["daily"][0]["request_count"] == 1
    assert usage["monthly"][0]["characters_reserved"] == len(text)


def test_daily_limit_blocks_before_any_second_provider_request(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_fake_google(monkeypatch, daily="5", monthly="20")
    client = FakeClient()
    translator = GoogleCloudNmtTranslator(client_factory=lambda: client)

    translator.translate_native_script("12345", "hindi")
    with pytest.raises(TranslationQuotaExceededError) as error:
        translator.translate_native_script("678", "hindi")

    assert "daily" in str(error.value)
    assert len(client.requests) == 1


def test_monthly_limit_applies_across_pacific_days(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_fake_google(monkeypatch, daily="5", monthly="6")
    client = FakeClient()
    clock = [datetime(2026, 1, 2, 8, 0, tzinfo=timezone.utc)]  # midnight Pacific
    translator = GoogleCloudNmtTranslator(client_factory=lambda: client, now=lambda: clock[0])

    translator.translate_native_script("12345", "telugu")
    clock[0] = datetime(2026, 1, 3, 8, 0, tzinfo=timezone.utc)
    with pytest.raises(TranslationQuotaExceededError) as error:
        translator.translate_native_script("67", "telugu")

    assert "monthly" in str(error.value)
    assert len(client.requests) == 1


def test_failed_provider_request_keeps_conservative_reservation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    enable_fake_google(monkeypatch, daily="5", monthly="20")

    class FailingClient:
        def translate_text(self, request):
            raise RuntimeError("do not disclose this detail")

    with pytest.raises(TranslationUnavailableError) as error:
        GoogleCloudNmtTranslator(client_factory=FailingClient).translate_native_script("12345", "kannada")

    assert "do not disclose" not in str(error.value)
    usage = database.get_translation_usage("test-project")
    assert usage["daily"][0]["characters_reserved"] == 5
    assert usage["daily"][0]["characters_succeeded"] == 0


@pytest.mark.parametrize(
    ("language", "code"),
    [("tamil", "ta"), ("hindi", "hi"), ("malayalam", "ml"), ("telugu", "te"), ("kannada", "kn")],
)
def test_supported_language_mapping_is_centralized_and_native_script_only(language, code):
    assert LANGUAGE_CODES[language] == code
    assert supports_automatic_translation(language, "native_script") is True
    assert supports_automatic_translation(language, "romanized") is False
    assert supports_automatic_translation(language, "code_mixed") is False
    # The request-shape test above proves the mapping is used; these checks keep
    # the extension point explicit without permitting unverified input styles.


def test_invalid_limits_are_rejected_during_configuration(monkeypatch):
    monkeypatch.setenv("SARE_TRANSLATION_MODE", "mock")
    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT", "0")
    with pytest.raises(TranslationConfigurationError):
        GoogleCloudNmtTranslator().validate_configuration()

    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT", "5001")
    with pytest.raises(TranslationConfigurationError):
        GoogleCloudNmtTranslator().validate_configuration()

    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT", "5000")
    monkeypatch.setenv("SARE_GOOGLE_TRANSLATION_MONTHLY_CHARACTER_LIMIT", "4999")
    with pytest.raises(TranslationConfigurationError):
        GoogleCloudNmtTranslator().validate_configuration()
