import sqlite3

import pytest

from app import database, main
from app.notifications import (
    PENDING_NOTIFICATION_STATE,
    TAMIL_CATEGORY_LABELS,
    TAMIL_ISSUE_LABELS,
    TAMIL_STATUS_LABELS,
    format_notification,
)


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "notifications.db"))
    database.init_db()


def complaint(**changes):
    value = {
        "complaint_id": 42,
        "block": "B Block",
        "category": "LIFT",
        "issue": "LIFT_NOT_WORKING",
        "status": "OPEN",
        "description": "The lift is not working.",
    }
    value.update(changes)
    return value


@pytest.mark.parametrize(
    ("event_type", "status", "recipient", "english_fragment", "tamil_fragment"),
    [
        ("COMPLAINT_REGISTERED", "OPEN", "resident", "has been registered", "பதிவு செய்யப்பட்டுள்ளது"),
        ("STATUS_ACKNOWLEDGED", "ACKNOWLEDGED", "resident", "recorded an acknowledgement", "பெறுதல் பதிவு"),
        ("STATUS_IN_PROGRESS", "IN_PROGRESS", "resident", "recorded the complaint as in progress", "பணி நடைபெற்று வருகிறது"),
        ("STATUS_RESOLVED", "RESOLVED", "resident", "does not record resident acceptance", "ஏற்றுக்கொண்டார்"),
        ("REMINDER_DUE", "OPEN", "maintenance_team", "reminder for the maintenance team", "நினைவூட்டல்"),
        ("ESCALATION_DUE", "IN_PROGRESS", "maintenance_manager", "escalation for the maintenance manager", "உயர்த்தல்"),
    ],
)
def test_bilingual_templates_are_truthful_and_refer_to_same_complaint(
    event_type, status, recipient, english_fragment, tamil_fragment
):
    content = format_notification(complaint(status=status), event_type)

    assert content.recipient == recipient
    assert content.delivery_state == PENDING_NOTIFICATION_STATE
    assert "#42" in content.english
    assert "42" in content.tamil
    assert "B Block" in content.english
    assert "B Block" in content.tamil
    assert english_fragment in content.english
    assert tamil_fragment in content.tamil
    assert "not been sent" in content.english
    assert "லிஃப்ட்" in content.tamil
    assert TAMIL_STATUS_LABELS[status] in content.tamil
    assert TAMIL_ISSUE_LABELS["LIFT_NOT_WORKING"] in content.tamil


@pytest.mark.parametrize(
    ("category", "issue", "status"),
    [
        ("LIFT", "LIFT_NOT_WORKING", "OPEN"),
        ("WATER", "NO_WATER", "ACKNOWLEDGED"),
        ("ELECTRICAL", "LIGHT_OUT", "IN_PROGRESS"),
        ("STREETLIGHT", "LIGHT_OUT", "RESOLVED"),
        ("LIFT", "LIFT_NOT_WORKING", "CLOSED"),
    ],
)
def test_known_canonical_codes_render_as_reviewed_tamil_display_labels(category, issue, status):
    content = format_notification(complaint(category=category, issue=issue, status=status), "COMPLAINT_REGISTERED")

    assert TAMIL_CATEGORY_LABELS[category] in content.tamil
    assert TAMIL_ISSUE_LABELS[issue] in content.tamil
    assert TAMIL_STATUS_LABELS[status] in content.tamil
    assert category not in content.tamil
    assert issue not in content.tamil
    assert status not in content.tamil


def test_formatter_handles_missing_and_arbitrary_unicode_without_template_evaluation():
    content = format_notification(
        complaint(
            complaint_id=None,
            block="தமிழ்\nहिंदी\x00മലയാളം తెలుగు ಕನ್ನಡ English",
            category="{category}",
            issue="${issue} <script>",
            status=None,
        ),
        "COMPLAINT_REGISTERED",
    )

    assert "unknown" in content.english
    assert "{category}" in content.english
    assert "ஆங்கில பதிவு: {category}" in content.tamil
    assert "ஆங்கில பதிவு: ${issue} <script>" in content.tamil
    assert "ஆங்கில பதிவு: UNKNOWN" in content.tamil
    assert "\n" not in content.english
    assert "<script>" in content.english


def test_unverified_freeform_english_description_is_not_presented_as_tamil():
    content = format_notification(
        complaint(description="The lift has not worked for three days."), "COMPLAINT_REGISTERED"
    )

    assert "The lift has not worked for three days." not in content.tamil
    assert "லிஃப்ட் செயல்படவில்லை" in content.tamil


def test_confirmed_draft_queues_one_bilingual_registration_event(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    draft = main.create_complaint_draft(
        main.DraftComplaint(
            block="A Block", category="WATER", issue="NO_WATER", description="No water supply."
        )
    )
    assert database.get_notification_events() == []

    confirmed = main.confirm_complaint_draft(draft["draft_id"], main.Confirmation(confirmed=True))
    events = database.get_notification_events()
    assert len(events) == 1
    event = events[0]
    assert event["complaint_id"] == confirmed["complaint_id"]
    assert event["event_type"] == "COMPLAINT_REGISTERED"
    assert event["recipient"] == "resident"
    assert f"#{confirmed['complaint_id']}" in event["english_message"]
    assert str(confirmed["complaint_id"]) in event["tamil_message"]
    assert event["delivery_state"] == PENDING_NOTIFICATION_STATE


def test_status_changes_queue_once_and_preview_is_read_only(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    complaint_id = database.save_complaint("LIFT", "B Block", "Lift not working")
    before_preview = database.get_notification_events()
    preview = main.notification_preview(complaint_id, "ESCALATION_DUE")
    assert preview["recipient"] == "maintenance_manager"
    assert preview["delivery_state"] == PENDING_NOTIFICATION_STATE
    assert "லிஃப்ட்" in preview["tamil"]
    assert "பணி நடைபெற்று வருகிறது" not in preview["tamil"]
    assert database.get_notification_events() == before_preview

    main.update_complaint(complaint_id, main.StatusUpdate(status="ACKNOWLEDGED"))
    main.update_complaint(complaint_id, main.StatusUpdate(status="ACKNOWLEDGED"))
    main.update_complaint(complaint_id, main.StatusUpdate(status="IN_PROGRESS"))
    main.update_complaint(complaint_id, main.StatusUpdate(status="RESOLVED"))
    events = database.get_notification_events()
    assert [event["event_type"] for event in events] == [
        "STATUS_ACKNOWLEDGED",
        "STATUS_IN_PROGRESS",
        "STATUS_RESOLVED",
    ]
    assert all(event["english_message"] and event["tamil_message"] for event in events)


def test_overdue_queue_keeps_bilingual_snapshot_idempotent(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setenv("SARE_ACK_REMINDER_HOURS", "0")
    monkeypatch.setenv("SARE_ESCALATION_HOURS", "0")
    complaint_id = database.save_complaint("ELECTRICAL", "C Block", "Light is off")

    first = main.overdue_check(record_events=True)
    repeated = main.overdue_check(record_events=True)
    assert first["actionable"] == [{"complaint_id": complaint_id, "decision": "ESCALATION_DUE", "event_recorded": True}]
    assert repeated["actionable"] == [{"complaint_id": complaint_id, "decision": "ESCALATION_DUE", "event_recorded": False}]
    events = database.get_notification_events()
    assert len(events) == 1
    assert events[0]["recipient"] == "maintenance_manager"
    assert "not been sent" in events[0]["english_message"]


def test_notification_event_migration_preserves_old_event_rows(tmp_path, monkeypatch):
    legacy_path = tmp_path / "legacy_notifications.db"
    with sqlite3.connect(legacy_path) as conn:
        conn.execute(
            "CREATE TABLE complaints (id INTEGER PRIMARY KEY, category TEXT NOT NULL, location TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE notification_events (id INTEGER PRIMARY KEY, complaint_id INTEGER NOT NULL, event_type TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(complaint_id, event_type))"
        )
        conn.execute("INSERT INTO notification_events VALUES (1, 7, 'REMINDER_DUE', '2026-01-01T00:00:00+00:00')")
    monkeypatch.setattr(database, "DB_PATH", str(legacy_path))

    database.init_db()
    with sqlite3.connect(legacy_path) as conn:
        row = conn.execute(
            "SELECT complaint_id, event_type, recipient, english_message, tamil_message, delivery_state FROM notification_events"
        ).fetchone()
    assert row == (7, "REMINDER_DUE", None, None, None, None)
