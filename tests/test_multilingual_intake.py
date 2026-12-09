from app import database
from app import main
from app.translation import TranslationUnavailableError


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "multilingual.db"))
    database.init_db()


def intake_payload(**changes):
    payload = {
        "text": "There is no water in A Block.",
        "language": "english",
        "input_style": "native_script",
        "block": "A Block",
        "category": "WATER",
        "issue": "NO_WATER",
        "owner": "MAINTENANCE_TEAM",
    }
    payload.update(changes)
    return payload


class StubTranslator:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def translate_native_script(self, text, language):
        self.calls.append((text, language))
        if self.error:
            raise self.error
        return self.result


def test_english_intake_bypasses_translation_and_creates_only_draft(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator(error=AssertionError("English must not call translation"))
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)

    response = main.create_typed_complaint_intake(main.TypedComplaintIntake(**intake_payload()))

    assert translator.calls == []
    assert response["intake_status"] == "DRAFT_READY_FOR_RESIDENT_REVIEW"
    assert response["translation_status"] == "ENGLISH_SOURCE_NO_TRANSLATION"
    assert response["original_text"] == "There is no water in A Block."
    assert response["english_draft"] == "There is no water in A Block."
    assert response["confirmation_required"] is True
    assert database.get_all_complaints() == []


def test_native_script_uses_adapter_preserves_text_and_requires_confirmation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    tamil = "ஏ பிளாக்கில் தண்ணீர் வரவில்லை."
    english = "Water is not available in A Block."
    translator = StubTranslator(result=english)
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)

    response = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(**intake_payload(text=tamil, language="tamil"))
    )

    assert translator.calls == [(tamil, "tamil")]
    assert response["description"] == english
    assert response["english_draft"] == english
    assert response["original_text"] == tamil
    assert response["source_language"] == "tamil"
    assert response["input_style"] == "native_script"
    assert response["translation_status"] == "TRANSLATED_GOOGLE_CLOUD_NMT"
    assert database.get_all_complaints() == []

    retrieved = main.get_complaint_draft(response["draft_id"])
    assert retrieved["original_text"] == tamil
    assert retrieved["english_draft"] == english
    assert retrieved["translation_provider"] == "google_cloud_translation_v3"

    confirmed = main.confirm_complaint_draft(response["draft_id"], main.Confirmation(confirmed=True))
    assert confirmed["description"] == english
    assert len(database.get_all_complaints()) == 1


def test_romanized_or_code_mixed_input_requires_manual_english(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator(result="must not be used")
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)

    response = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **intake_payload(text="A block la thanni illa", language="tamil", input_style="romanized")
        )
    )

    assert translator.calls == []
    assert response["intake_status"] == "NEEDS_MANUAL_ENGLISH_REVIEW"
    assert response["needs_manual_english_review"] is True
    assert response["draft_id"] is None
    assert response["english_draft"] is None
    assert database.get_all_complaints() == []
    assert database.get_draft(1) is None

    manual = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **intake_payload(
                text="A block la thanni illa",
                language="tamil",
                input_style="code_mixed",
                manual_english_description="There is no water in A Block.",
            )
        )
    )
    assert manual["description"] == "There is no water in A Block."
    assert manual["translation_status"] == "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_INPUT_STYLE"
    assert manual["needs_manual_english_review"] is True
    assert translator.calls == []


def test_translation_failure_never_registers_a_complaint(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator(error=TranslationUnavailableError("translation unavailable"))
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)

    response = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **intake_payload(text="बी ब्लॉक में पानी नहीं आ रहा है।", language="hindi")
        )
    )

    assert response["intake_status"] == "TRANSLATION_FAILED"
    assert response["draft_id"] is None
    assert response["original_text"] == "बी ब्लॉक में पानी नहीं आ रहा है।"
    assert response["translation_provider"] == "google_cloud_translation_v3"
    assert "translation unavailable" in response["translation_error"]
    assert database.get_all_complaints() == []


def test_typed_draft_metadata_survives_edit_before_confirmation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator(result="The lift is not working in C Block.")
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)
    original = "சி பிளாக்கில் லிஃப்ட் வேலை செய்யவில்லை."
    created = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **intake_payload(
                text=original,
                language="tamil",
                category="LIFT",
                issue="LIFT_NOT_WORKING",
                block="C Block",
            )
        )
    )

    main.correct_complaint_draft(
        created["draft_id"],
        main.DraftComplaint(
            block="C Block",
            category="LIFT",
            issue="LIFT_NOT_WORKING",
            description="The lift in C Block is not working.",
            owner="MAINTENANCE_TEAM",
            source_text=original,
            source_language="tamil",
        ),
    )
    retrieved = main.get_complaint_draft(created["draft_id"])
    assert retrieved["original_text"] == original
    assert retrieved["english_draft"] == "The lift in C Block is not working."
    assert retrieved["translation_status"] == "TRANSLATED_GOOGLE_CLOUD_NMT"
    assert database.get_all_complaints() == []
