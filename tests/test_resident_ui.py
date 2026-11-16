from pathlib import Path

from app import database, main


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "resident_ui.db"))
    database.init_db()


class StubTranslator:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def translate_native_script(self, text, language):
        self.calls.append((text, language))
        return self.result


def payload(**changes):
    value = {
        "text": "There is no water in A Block.",
        "language": "english",
        "input_style": "native_script",
        "block": "A Block",
        "category": "WATER",
        "issue": "NO_WATER",
        "owner": "MAINTENANCE_TEAM",
    }
    value.update(changes)
    return value


def test_resident_page_and_static_assets_are_available_without_a_frontend_build():
    response = main.resident_interface()
    html_path = Path(response.path)
    html = html_path.read_text(encoding="utf-8")
    script = (html_path.parent / "app.js").read_text(encoding="utf-8")
    styles = (html_path.parent / "styles.css").read_text(encoding="utf-8")

    assert response.status_code == 200
    assert "SARE Homes" in html
    assert "Report a community issue" in html
    for language in ("Tamil", "Hindi", "Malayalam", "Telugu", "Kannada", "Other"):
        assert language in html
    assert "getUserMedia" in script
    assert "MediaRecorder" in script
    assert "MediaRecorder.isTypeSupported" in script
    assert "audio/webm;codecs=opus" in script
    assert "audio/ogg;codecs=opus" in script
    assert "recording-timer" in html
    assert "Retry" in html
    assert "Use recording" in html
    assert "/complaint-intake/typed" in script
    assert "/complaint-intake/voice" in script
    assert "/complaint-drafts/${state.draft.draft_id}/confirm" in script
    assert "Content-Type\": state.recordedBlob.type" in script
    assert "new URLSearchParams({ ...metadata(), urgent: \"false\" })" in script
    assert "resident privacy controls are required before public deployment" in html
    assert "owner" not in html.lower()
    assert "background: linear-gradient" in styles
    assert "fetch(\"/complaints\"" not in script
    assert "overdue-check" not in script
    assert "notification-events" not in script


def test_resident_ui_keeps_voice_transcript_and_english_draft_editable_before_confirmation():
    html_path = Path(main.resident_interface().path)
    html = html_path.read_text(encoding="utf-8")
    script = (html_path.parent / "app.js").read_text(encoding="utf-8")

    assert 'id="review-original"' in html
    assert 'id="review-description"' in html
    assert "Transcript ready. Please read and correct it" in script
    assert "Save draft changes" in html
    assert "Confirm and register" in html
    assert "state.confirmed" in script
    assert "/complaint-drafts/${state.draft.draft_id}" in script


def test_resident_ui_handles_manual_translation_and_recording_error_paths():
    script = (Path(main.resident_interface().path).parent / "app.js").read_text(encoding="utf-8")

    assert "Romanized and code-mixed input is not treated as reliably translatable" in script
    assert "Microphone access was not granted" in script
    assert "browser cannot make a compatible local recording" in script
    assert "Recording reached the local time limit" in script
    assert "retry the recording or type your complaint instead" in script
    assert "We could not find that complaint ID" in script


def test_kannada_native_script_creates_a_review_draft_then_requires_confirmation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator("There is no water in A Block.")
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)

    created = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **payload(text="ಎ ಬ್ಲಾಕ್‌ನಲ್ಲಿ ನೀರು ಬರುತ್ತಿಲ್ಲ.", language="kannada")
        )
    )

    assert translator.calls == [("ಎ ಬ್ಲಾಕ್‌ನಲ್ಲಿ ನೀರು ಬರುತ್ತಿಲ್ಲ.", "kannada")]
    assert created["translation_status"] == "TRANSLATED_LOCAL_INDIC_TRANS2"
    assert created["english_draft"] == "There is no water in A Block."
    assert database.get_all_complaints() == []

    registered = main.confirm_complaint_draft(created["draft_id"], main.Confirmation(confirmed=True))
    detail = main.get_complaint_detail(registered["complaint_id"])
    assert detail["complaint_id"] == registered["complaint_id"]
    assert detail["status"] == "OPEN"
    assert detail["source_language"] == "kannada"


def test_other_language_requires_manual_english_and_preserves_the_original_text(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    translator = StubTranslator("must not be called")
    monkeypatch.setattr(main, "get_translation_adapter", lambda: translator)
    original = "Unvalidated-language source text"

    blocked = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(**payload(text=original, language="other"))
    )
    assert blocked["draft_id"] is None
    assert blocked["intake_status"] == "NEEDS_MANUAL_ENGLISH_REVIEW"
    assert translator.calls == []

    draft = main.create_typed_complaint_intake(
        main.TypedComplaintIntake(
            **payload(
                text=original,
                language="other",
                manual_english_description="The resident supplied this reviewed English description.",
            )
        )
    )
    assert draft["original_text"] == original
    assert draft["english_draft"] == "The resident supplied this reviewed English description."
    assert draft["translation_status"] == "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_LANGUAGE"
    assert database.get_all_complaints() == []


def test_openapi_exposes_kannada_and_manual_fallback_to_the_resident_client():
    schema = main.app.openapi()
    languages = schema["components"]["schemas"]["TypedComplaintIntake"]["properties"]["language"]["enum"]

    assert "kannada" in languages
    assert "other" in languages
