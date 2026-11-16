import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from app import database
from app.followup import FollowupSettings
from app.followup_worker import main as worker_main
from app.followup_worker import process_followups


NOW = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)
SETTINGS = FollowupSettings(reminder_after=timedelta(hours=24), escalation_after=timedelta(hours=48))


def configure_test_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "worker.db"))
    database.init_db()


def old_complaint(hours_old: float, *, category="LIFT") -> int:
    complaint_id = database.save_complaint(category, "B Block", "Example issue")
    created_at = (NOW - timedelta(hours=hours_old)).isoformat()
    with sqlite3.connect(database.DB_PATH) as conn:
        conn.execute("UPDATE complaints SET created_at=?, updated_at=? WHERE id=?", (created_at, created_at, complaint_id))
    return complaint_id


def decisions(result):
    return [(item["complaint_id"], item["decision"]) for item in result["candidates"]]


def test_worker_threshold_boundaries_and_dry_run_does_not_write(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    complaint_id = old_complaint(24)

    before = process_followups(now=NOW - timedelta(seconds=1), settings=SETTINGS)
    at = process_followups(now=NOW, settings=SETTINGS)
    after = process_followups(now=NOW + timedelta(hours=24), settings=SETTINGS)

    assert decisions(before) == []
    assert decisions(at) == [(complaint_id, "REMINDER_DUE")]
    assert decisions(after) == [(complaint_id, "ESCALATION_DUE")]
    assert at["dry_run"] is True
    assert database.get_notification_events() == []


def test_acknowledged_suppresses_reminder_but_not_escalation_and_terminal_is_ignored(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    acknowledged = old_complaint(24)
    database.update_complaint_status(acknowledged, "ACKNOWLEDGED")
    resolved = old_complaint(72, category="WATER")
    database.update_complaint_status(resolved, "RESOLVED")

    at_reminder = process_followups(now=NOW, settings=SETTINGS)
    at_escalation = process_followups(now=NOW + timedelta(hours=24), settings=SETTINGS)

    assert decisions(at_reminder) == []
    assert decisions(at_escalation) == [(acknowledged, "ESCALATION_DUE")]


def test_enqueue_is_pending_local_only_and_two_sequential_runs_are_idempotent(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    complaint_id = old_complaint(30)

    dry_run = process_followups(now=NOW, settings=SETTINGS)
    first = process_followups(enqueue=True, now=NOW, settings=SETTINGS)
    repeated = process_followups(enqueue=True, now=NOW, settings=SETTINGS)

    assert dry_run["candidates"][0]["would_enqueue"] is True
    assert dry_run["candidates"][0]["event_recorded"] is False
    assert first["candidates"][0]["event_recorded"] is True
    assert repeated["candidates"][0]["event_recorded"] is False
    events = database.get_notification_events()
    assert len(events) == 1
    assert events[0]["event_type"] == "REMINDER_DUE"
    assert events[0]["delivery_state"] == "PENDING_NOT_SENT"


def test_concurrent_enqueue_attempts_create_one_durable_event(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    complaint_id = old_complaint(50)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _unused: process_followups(enqueue=True, now=NOW, settings=SETTINGS), range(2)))

    assert sum(result["candidates"][0]["event_recorded"] for result in results) == 1
    events = database.get_notification_events()
    assert [(event["complaint_id"], event["event_type"]) for event in events] == [(complaint_id, "ESCALATION_DUE")]


def test_unconfirmed_drafts_are_not_worker_candidates(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    database.create_draft(
        {
            "block": "A Block", "category": "WATER", "issue": "NO_WATER", "description": "No water.",
            "owner": "MAINTENANCE_TEAM", "source_text": "No water.", "source_language": "english",
        }
    )

    result = process_followups(now=NOW, settings=SETTINGS)

    assert result["candidates"] == []
    assert database.get_notification_events() == []


def test_cli_requires_one_shot_flag_and_defaults_to_dry_run(tmp_path, monkeypatch, capsys):
    configure_test_db(tmp_path, monkeypatch)
    old_complaint(30)
    monkeypatch.setenv("SARE_ACK_REMINDER_HOURS", "24")
    monkeypatch.setenv("SARE_ESCALATION_HOURS", "48")

    assert worker_main(["--once"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["dry_run"] is True
    assert output["candidates"][0]["event_recorded"] is False
    assert database.get_notification_events() == []
