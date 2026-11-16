"""Deterministic, side-effect-free complaint follow-up rules."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Mapping


class FollowupDecision(StrEnum):
    NONE = "NONE"
    REMINDER_DUE = "REMINDER_DUE"
    ESCALATION_DUE = "ESCALATION_DUE"


TERMINAL_STATUSES = {"RESOLVED", "CLOSED"}


@dataclass(frozen=True)
class FollowupSettings:
    """Intervals are injectable so tests and deployments can configure them."""

    reminder_after: timedelta = timedelta(hours=24)
    escalation_after: timedelta = timedelta(hours=48)


def parse_aware_datetime(value: object) -> datetime | None:
    """Return an aware ISO-8601 timestamp, or None for absent/unsafe values."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def followup_decision(
    complaint: Mapping[str, Any], now: datetime, settings: FollowupSettings = FollowupSettings()
) -> FollowupDecision:
    """Evaluate one complaint without recording an event or contacting anyone.

    Both clocks run from ``created_at`` (the moment an explicitly confirmed
    complaint is registered). Acknowledgment suppresses only the 24-hour
    reminder; it never suppresses the 48-hour unresolved escalation.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    status = str(complaint.get("status", "")).upper()
    if status in TERMINAL_STATUSES:
        return FollowupDecision.NONE

    created_at = parse_aware_datetime(complaint.get("created_at"))
    if created_at is None:
        return FollowupDecision.NONE

    elapsed = now - created_at
    if elapsed >= settings.escalation_after:
        return FollowupDecision.ESCALATION_DUE

    acknowledged_at = parse_aware_datetime(complaint.get("acknowledged_at"))
    if acknowledged_at is None and elapsed >= settings.reminder_after:
        return FollowupDecision.REMINDER_DUE

    return FollowupDecision.NONE
