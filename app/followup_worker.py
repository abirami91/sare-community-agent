"""Explicit, queue-only follow-up processing for confirmed complaint records.

This module is intentionally a one-shot command.  It never starts a scheduler,
contacts a provider, or changes notification delivery state.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from typing import Any

from app import database
from app.followup import FollowupDecision, FollowupSettings, followup_decision
from app.notifications import format_notification


def settings_from_environment() -> FollowupSettings:
    """Read the same configurable intervals used by the HTTP overdue check."""
    return FollowupSettings(
        reminder_after=timedelta(hours=float(os.getenv("SARE_ACK_REMINDER_HOURS", "24"))),
        escalation_after=timedelta(hours=float(os.getenv("SARE_ESCALATION_HOURS", "48"))),
    )


def process_followups(
    *,
    enqueue: bool = False,
    now: datetime | None = None,
    settings: FollowupSettings | None = None,
) -> dict[str, Any]:
    """Evaluate registered complaints and optionally add pending local events.

    ``enqueue=False`` is a true dry run: it does not insert a queue row.  When
    enabled, the database's unique ``(complaint_id, event_type)`` constraint is
    the durable idempotency boundary for repeated or concurrent invocations.
    """
    effective_now = datetime.now(timezone.utc) if now is None else now
    if effective_now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    effective_settings = settings or settings_from_environment()
    candidates: list[dict[str, Any]] = []

    # ``complaints`` contains registered records only; unconfirmed drafts live
    # in ``complaint_drafts`` and are never considered here.
    for complaint in database.get_all_complaints_for_followup():
        decision = followup_decision(complaint, effective_now, effective_settings)
        if decision == FollowupDecision.NONE:
            continue

        event_recorded = False
        if enqueue:
            full_complaint = database.get_complaint(complaint["complaint_id"])
            if full_complaint is not None:
                content = format_notification(full_complaint, decision.value)
                event_recorded = database.record_notification_event(
                    full_complaint["complaint_id"],
                    content.event_type,
                    recipient=content.recipient,
                    english_message=content.english,
                    tamil_message=content.tamil,
                    delivery_state=content.delivery_state,
                )
        candidates.append(
            {
                "complaint_id": complaint["complaint_id"],
                "decision": decision.value,
                "would_enqueue": True,
                "event_recorded": event_recorded,
            }
        )

    return {
        "checked_at": effective_now.isoformat(),
        "dry_run": not enqueue,
        "enqueue": enqueue,
        "settings": {
            "reminder_after_seconds": effective_settings.reminder_after.total_seconds(),
            "escalation_after_seconds": effective_settings.escalation_after.total_seconds(),
        },
        "candidates": candidates,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate SARE follow-up candidates; dry-run by default and queue-only when opted in."
    )
    parser.add_argument("--once", action="store_true", help="Run one evaluation and exit.")
    parser.add_argument(
        "--enqueue",
        action="store_true",
        help="Create only pending local notification-event rows for eligible candidates; never deliver them.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.once:
        parser.error("--once is required; this worker never runs persistently")
    database.init_db()
    print(json.dumps(process_followups(enqueue=args.enqueue), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main() tests.
    raise SystemExit(main())
