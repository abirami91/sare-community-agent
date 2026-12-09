from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import database
from app.followup import FollowupDecision, FollowupSettings, followup_decision
from app.main import (
    Complaint,
    Confirmation,
    DraftComplaint,
    StatusUpdate,
    confirm_complaint_draft,
    correct_complaint_draft,
    create_complaint_draft,
    get_complaint_detail,
    get_complaints,
    overdue_check,
    register_complaint,
    update_complaint,
)


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "workflow.db"))
    database.init_db()


def draft_payload(**changes):
    payload = {
        "block": "A Block",
        "category": "WATER",
        "issue": "NO_WATER",
        "description": "There is no water supply in A Block.",
        "owner": "MAINTENANCE_TEAM",
    }
    payload.update(changes)
    return payload


def test_legacy_complaint_routes_remain_compatible(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    result = register_complaint(Complaint(category="WATER", location="A Block", description="No water supply"))
    assert result == {
        "complaint_id": 1,
        "category": "WATER",
        "location": "A Block",
        "description": "No water supply",
        "status": "OPEN",
    }
    assert get_complaints() == [result]


def test_draft_requires_complete_details_and_explicit_confirmation(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)

    with pytest.raises(ValidationError):
        DraftComplaint(**draft_payload(issue=" "))

    draft = create_complaint_draft(DraftComplaint(**draft_payload()))
    assert draft["confirmation_required"] is True
    assert database.get_all_complaints() == []

    # false is not consent and must not create the complaint.
    with pytest.raises(ValidationError):
        Confirmation(confirmed=False)
    assert database.get_all_complaints() == []

    complaint = confirm_complaint_draft(draft["draft_id"], Confirmation(confirmed=True))
    assert complaint["complaint_id"] == 1
    assert complaint["block"] == "A Block"
    assert complaint["location"] == "A Block"
    assert complaint["issue"] == "NO_WATER"
    assert complaint["owner"] == "MAINTENANCE_TEAM"
    assert complaint["status"] == "OPEN"
    assert complaint["created_at"]
    assert complaint["updated_at"]
    assert get_complaint_detail(complaint["complaint_id"])["description"] == complaint["description"]
    with pytest.raises(HTTPException) as repeated:
        confirm_complaint_draft(draft["draft_id"], Confirmation(confirmed=True))
    assert repeated.value.status_code == 409


def test_draft_can_be_corrected_and_status_lifecycle_is_recorded(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    draft_id = create_complaint_draft(DraftComplaint(**draft_payload()))["draft_id"]

    corrected = correct_complaint_draft(
        draft_id, DraftComplaint(**draft_payload(description="Water is unavailable on floor 3."))
    )
    assert corrected["description"] == "Water is unavailable on floor 3."
    complaint_id = confirm_complaint_draft(draft_id, Confirmation(confirmed=True))["complaint_id"]

    acknowledged = update_complaint(complaint_id, StatusUpdate(status="ACKNOWLEDGED"))
    assert acknowledged["acknowledged_at"]

    working = update_complaint(complaint_id, StatusUpdate(status="IN_PROGRESS", owner="Plumbing Team"))
    assert working["work_started_at"]
    assert working["owner"] == "Plumbing Team"

    with pytest.raises(HTTPException):
        update_complaint(complaint_id, StatusUpdate(status="RESOLVED"))
    from app.lifecycle import transition
    with database.immediate_transaction() as conn:
        transition(conn, complaint_id, 'WORK_COMPLETED', 'water-team', 'Water maintenance')
    resolved = update_complaint(complaint_id, StatusUpdate(status="RESOLVED"))
    assert resolved["resolved_at"]
    with pytest.raises(HTTPException):
        update_complaint(complaint_id, StatusUpdate(status="OPEN"))
    update_complaint(complaint_id, StatusUpdate(status="CLOSED"))
    with pytest.raises(HTTPException) as invalid:
        update_complaint(complaint_id, StatusUpdate(status="ACKNOWLEDGED"))
    assert invalid.value.status_code == 409


def test_urgent_is_an_explicit_human_assistance_path(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as urgent:
        create_complaint_draft(DraftComplaint(**draft_payload(urgent=True)))
    assert urgent.value.status_code == 409
    assert database.get_all_complaints() == []


def complaint_at(hours_old, status="OPEN", acknowledged_at=None):
    now = datetime(2026, 1, 3, 12, 0, tzinfo=timezone.utc)
    return {
        "status": status,
        "created_at": (now - timedelta(hours=hours_old)).isoformat(),
        "acknowledged_at": acknowledged_at,
    }, now


def test_followup_boundaries_and_acknowledgement_rule():
    settings = FollowupSettings(timedelta(hours=24), timedelta(hours=48))

    complaint, now = complaint_at(23, 59 / 60)
    assert followup_decision(complaint, now, settings) == FollowupDecision.NONE
    complaint, now = complaint_at(24)
    assert followup_decision(complaint, now, settings) == FollowupDecision.REMINDER_DUE
    complaint, now = complaint_at(47, 59 / 60)
    assert followup_decision(complaint, now, settings) == FollowupDecision.REMINDER_DUE
    complaint, now = complaint_at(48)
    assert followup_decision(complaint, now, settings) == FollowupDecision.ESCALATION_DUE

    complaint, now = complaint_at(30, status="ACKNOWLEDGED", acknowledged_at="2026-01-03T00:00:00+00:00")
    assert followup_decision(complaint, now, settings) == FollowupDecision.NONE
    complaint, now = complaint_at(48, status="IN_PROGRESS", acknowledged_at="2026-01-02T12:30:00+00:00")
    assert followup_decision(complaint, now, settings) == FollowupDecision.ESCALATION_DUE


def test_followup_resolved_missing_and_naive_timestamps_are_safe():
    settings = FollowupSettings()
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    assert followup_decision({"status": "RESOLVED", "created_at": "2026-01-01T00:00:00+00:00"}, now, settings) == FollowupDecision.NONE
    assert followup_decision({"status": "OPEN", "created_at": None}, now, settings) == FollowupDecision.NONE
    assert followup_decision({"status": "OPEN", "created_at": "not-a-time"}, now, settings) == FollowupDecision.NONE
    assert followup_decision({"status": "OPEN", "created_at": "2026-01-01T00:00:00"}, now, settings) == FollowupDecision.NONE


def test_event_queue_is_idempotent(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    complaint_id = database.save_complaint("WATER", "A Block", "No water")
    assert database.record_notification_event(complaint_id, "REMINDER_DUE") is True
    assert database.record_notification_event(complaint_id, "REMINDER_DUE") is False
    assert len(database.get_notification_events()) == 1


def test_overdue_endpoint_is_read_only_by_default_and_event_recording_is_idempotent(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setenv("SARE_ACK_REMINDER_HOURS", "0")
    monkeypatch.setenv("SARE_ESCALATION_HOURS", "0")
    complaint_id = database.save_complaint("WATER", "A Block", "No water")

    dry_run = overdue_check(record_events=False)
    assert dry_run["actionable"] == [{"complaint_id": complaint_id, "decision": "ESCALATION_DUE", "event_recorded": False}]
    assert database.get_notification_events() == []

    first_recording = overdue_check(record_events=True)
    assert first_recording["actionable"][0]["event_recorded"] is True
    repeated_recording = overdue_check(record_events=True)
    assert repeated_recording["actionable"][0]["event_recorded"] is False
    assert len(database.get_notification_events()) == 1
