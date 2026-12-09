import asyncio

from app import database, main


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "resident_intake.db"))
    database.init_db()


class DummyRequest:
    def __init__(self, audio=b"audio", content_type="audio/mp4"):
        self._audio = audio
        self.headers = {"content-type": content_type}

    async def stream(self):
        yield self._audio


def test_colloquial_tamil_suggests_only_explicit_details_without_translation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(main, "get_translation_adapter", lambda: calls.append("called"))
    text = "ஏ பிளாக்கில் இரண்டு நாட்களாக தண்ணீர் வரவில்லை."

    response = main.prepare_resident_text_intake(
        main.ResidentTextIntake(description=text, language="tamil")
    )

    assert response["original_description"] == text
    assert response["category"] == "WATER"
    assert response["location"] == "A Block"
    assert response["duration_text"] == "2 days"
    assert response["follow_up"] is None
    assert response["translation_invoked"] is False
    assert calls == []
    assert database.get_all_complaints() == []


def test_romanized_and_code_mixed_tamil_are_reviewed_without_translation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "get_translation_adapter", lambda: (_ for _ in ()).throw(AssertionError("translation")))

    romanized = main.prepare_resident_text_intake(
        main.ResidentTextIntake(description="B block la thanni illa", language="tamil")
    )
    mixed = main.prepare_resident_text_intake(
        main.ResidentTextIntake(description="B Block ல lift work aagala", language="tamil")
    )

    assert (romanized["category"], romanized["location"]) == ("WATER", "B Block")
    assert (mixed["category"], mixed["location"]) == ("LIFT", "B Block")
    assert romanized["translation_invoked"] is mixed["translation_invoked"] is False


def test_missing_or_ambiguous_details_produce_one_short_question(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)

    missing_location = main.prepare_resident_text_intake(
        main.ResidentTextIntake(description="தண்ணீர் வரவில்லை", language="tamil")
    )
    ambiguous_category = main.prepare_resident_text_intake(
        main.ResidentTextIntake(description="A Block water and lift problem", language="english")
    )

    assert missing_location["category"] == "WATER"
    assert missing_location["location"] is None
    assert missing_location["follow_up"] == "Which block or location is this in?"
    assert ambiguous_category["location"] == "A Block"
    assert ambiguous_category["category"] is None
    assert ambiguous_category["follow_up"] == "What kind of issue is this?"


def test_resident_can_correct_suggestion_and_only_confirmation_registers(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    original = "B Block lift is not working"

    draft = main.prepare_resident_review(
        main.ResidentReview(
            description=original,
            language="english",
            category="LIFT",
            location="B Block",
        )
    )

    assert draft["resident_intake_status"] == "DRAFT_READY_FOR_RESIDENT_CONFIRMATION"
    assert draft["description"] == original
    assert draft["source_text"] == original
    assert draft["translation_status"] == "NOT_REQUESTED_RESIDENT_ORIGINAL"
    assert database.get_all_complaints() == []

    registered = main.confirm_complaint_draft(draft["draft_id"], main.Confirmation(confirmed=True))
    assert registered["description"] == original
    assert registered["source_text"] == original
    assert registered["source_language"] == "english"
    assert registered["category"] == "LIFT"
    assert registered["location"] == "B Block"
    assert registered["intake_mode"] == "typed"
    assert registered["description_language"] == "english"


def test_resident_draft_edit_preserves_reviewed_text_and_voice_provenance(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    created = main.prepare_resident_review(
        main.ResidentReview(
            description=" B block la thanni illa ",
            language="tamil",
            category="WATER",
            location="B Block",
            intake_mode="voice",
        )
    )
    reviewed = "பி பிளாக்கில் தண்ணீர் வரவில்லை"

    saved = main.correct_resident_review(
        created["draft_id"],
        main.ResidentReview(
            description=reviewed,
            language="tamil",
            category="WATER",
            location="B Block",
            intake_mode="voice",
        ),
    )
    registered = main.confirm_complaint_draft(saved["draft_id"], main.Confirmation(confirmed=True))

    assert registered["description"] == reviewed
    assert registered["source_text"] == reviewed
    assert registered["intake_mode"] == "voice"


def test_review_keeps_one_question_until_essential_location_is_supplied(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    incomplete = main.prepare_resident_review(
        main.ResidentReview(description="Water has not come", language="english")
    )

    assert "draft_id" not in incomplete
    assert incomplete["follow_up"] == "Which block or location is this in?"
    assert database.get_all_complaints() == []


def test_voice_preview_uses_same_review_path_without_translation_or_registration(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    transcript = "சி பிளாக்கில் லிஃப்ட் மூன்று நாட்களாக வேலை செய்யவில்லை"
    monkeypatch.setattr(
        main,
        "transcribe_upload",
        lambda *_args, **_kwargs: {
            "transcript": transcript,
            "detected_language": "ta",
            "language_probability": 0.9,
            "duration_seconds": 3.0,
            "model": "chirp_3",
            "provider": "google_stt_v2",
        },
    )
    monkeypatch.setattr(main, "get_translation_adapter", lambda: (_ for _ in ()).throw(AssertionError("translation")))

    response = asyncio.run(
        main.prepare_resident_voice_intake(DummyRequest(), language="tamil", )
    )

    assert response["transcript"] == transcript
    assert response["intake_mode"] == "voice"
    assert response["category"] == "LIFT"
    assert response["location"] == "C Block"
    assert response["audio_retained"] is False
    assert database.get_all_complaints() == []


def test_resident_schema_adds_audit_columns_without_removing_existing_rows(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    legacy_id = database.save_complaint("WATER", "A Block", "Existing complaint")
    response = main.prepare_resident_review(
        main.ResidentReview(
            description="B block la thanni illa",
            language="tamil",
            category="WATER",
            location="B Block",
            duration_text="2 days",
        )
    )

    assert database.get_complaint(legacy_id)["description"] == "Existing complaint"
    draft = database.get_draft(response["draft_id"])
    assert draft["reported_duration_text"] == "2 days"
    assert draft["extraction_status"] == "resident-rules-v1"


def test_ambiguous_block_and_duration_range_are_preserved():
    from app.extraction import suggest_details
    result = suggest_details('A block ah B block ah nu sure illa. Lift 2 3 naala vela pannala.')
    assert result.location is None
    assert result.category == 'LIFT'
    assert result.duration_text == '2 3 naala'
