"""Deterministic, local-only bilingual notification formatting.

Templates are an outgoing-language policy (English and Tamil for now), not an
intake-language restriction. They only create content for local preview/queue
records and never deliver it.
"""

from dataclasses import dataclass
import re
from typing import Any, Mapping


OUTGOING_LANGUAGES = ("english", "tamil")
PENDING_NOTIFICATION_STATE = "PENDING_NOT_SENT"

# These are display-only, manually reviewed outgoing-message labels.  The
# database continues to store the canonical English codes.  Unknown values are
# deliberately not guessed at or translated.
TAMIL_CATEGORY_LABELS = {
    "LIFT": "லிஃப்ட்",
    "WATER": "தண்ணீர்",
    "ELECTRICAL": "மின்சாரம்",
    "STREETLIGHT": "தெருவிளக்கு",
}
TAMIL_ISSUE_LABELS = {
    "LIFT_NOT_WORKING": "லிஃப்ட் செயல்படவில்லை",
    "NO_WATER": "தண்ணீர் வழங்கல் இல்லை",
    "LIGHT_OUT": "விளக்கு எரியவில்லை",
}
TAMIL_STATUS_LABELS = {
    "OPEN": "திறந்துள்ளது",
    "ACKNOWLEDGED": "பெறுதல் பதிவு செய்யப்பட்டது",
    "IN_PROGRESS": "பணி நடைபெற்று வருகிறது",
    "RESOLVED": "தீர்க்கப்பட்டது",
    "CLOSED": "மூடப்பட்டது",
}


@dataclass(frozen=True)
class NotificationContent:
    event_type: str
    recipient: str
    english: str
    tamil: str
    delivery_state: str = PENDING_NOTIFICATION_STATE


def _safe_text(value: Any, fallback: str) -> str:
    """Make untrusted fields single-line display text; values are never templates."""
    if value is None:
        return fallback
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()
    return text or fallback


def _complaint_fields(complaint: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    complaint_id = _safe_text(complaint.get("complaint_id", complaint.get("id")), "unknown")
    block = _safe_text(complaint.get("block", complaint.get("location")), "not provided")
    category = _safe_text(complaint.get("category"), "not provided")
    issue = _safe_text(complaint.get("issue"), "not provided")
    status = _safe_text(complaint.get("status"), "UNKNOWN").upper()
    return complaint_id, block, category, issue, status


def _tamil_label(value: str, labels: Mapping[str, str]) -> str:
    """Return a reviewed Tamil label, or identify an unknown English record value."""
    return labels.get(value.upper(), f"ஆங்கில பதிவு: {value}")


def _common_english(complaint_id: str, block: str, category: str, issue: str, status: str) -> str:
    return f"Complaint #{complaint_id}. Block: {block}. Category: {category}. Issue: {issue}. Status: {status}."


def _common_tamil(complaint_id: str, block: str, category: str, issue: str, status: str) -> str:
    # Free-form values only appear after an explicit English-record label.  We
    # never machine-translate or imply that arbitrary resident text is Tamil.
    tamil_category = _tamil_label(category, TAMIL_CATEGORY_LABELS)
    tamil_issue = _tamil_label(issue, TAMIL_ISSUE_LABELS)
    tamil_status = _tamil_label(status, TAMIL_STATUS_LABELS)
    return (
        f"புகார் எண் {complaint_id}. பிளாக்: {block}. வகை: {tamil_category}. "
        f"பிரச்சினை: {tamil_issue}. தற்போதைய நிலை: {tamil_status}."
    )


def format_notification(complaint: Mapping[str, Any], event_type: str) -> NotificationContent:
    """Format a pending bilingual notification for a known local event type."""
    complaint_id, block, category, issue, status = _complaint_fields(complaint)
    common_english = _common_english(complaint_id, block, category, issue, status)
    common_tamil = _common_tamil(complaint_id, block, category, issue, status)
    normalized_event = event_type.upper()

    if normalized_event == "COMPLAINT_REGISTERED":
        return NotificationContent(
            normalized_event,
            "resident",
            f"Your complaint has been registered. {common_english} This notification is pending locally and has not been sent.",
            f"உங்கள் புகார் பதிவு செய்யப்பட்டுள்ளது. {common_tamil} இந்த அறிவிப்பு உள்ளூர் வரிசையில் நிலுவையில் உள்ளது; இன்னும் அனுப்பப்படவில்லை.",
        )
    if normalized_event == "STATUS_ACKNOWLEDGED":
        return NotificationContent(
            normalized_event,
            "resident",
            f"Maintenance has recorded an acknowledgement. {common_english} This notification is pending locally and has not been sent.",
            f"உங்கள் புகாரின் பெறுதல் பராமரிப்பு குழுவால் பதிவு செய்யப்பட்டுள்ளது. {common_tamil} இந்த அறிவிப்பு உள்ளூர் வரிசையில் நிலுவையில் உள்ளது; இன்னும் அனுப்பப்படவில்லை.",
        )
    if normalized_event == "STATUS_IN_PROGRESS":
        return NotificationContent(
            normalized_event,
            "resident",
            f"Maintenance has recorded the complaint as in progress. {common_english} This notification is pending locally and has not been sent.",
            f"உங்கள் புகாருக்கான பணி நடைபெற்று வருவதாக பராமரிப்பு குழு பதிவு செய்துள்ளது. {common_tamil} இந்த அறிவிப்பு உள்ளூர் வரிசையில் நிலுவையில் உள்ளது; இன்னும் அனுப்பப்படவில்லை.",
        )
    if normalized_event == "STATUS_RESOLVED":
        return NotificationContent(
            normalized_event,
            "resident",
            f"Maintenance has recorded the complaint as resolved. {common_english} This does not record resident acceptance of the resolution. This notification is pending locally and has not been sent.",
            f"உங்கள் புகார் தீர்க்கப்பட்டது என பராமரிப்பு குழு பதிவு செய்துள்ளது. {common_tamil} இது குடியிருப்பாளர் தீர்வை ஏற்றுக்கொண்டார் என்பதைக் குறிக்காது. இந்த அறிவிப்பு உள்ளூர் வரிசையில் நிலுவையில் உள்ளது; இன்னும் அனுப்பப்படவில்லை.",
        )
    if normalized_event == "REMINDER_DUE":
        return NotificationContent(
            normalized_event,
            "maintenance_team",
            f"Pending local reminder for the maintenance team. {common_english} This queue event has not been sent.",
            f"பராமரிப்பு குழுவுக்கான உள்ளூர் நினைவூட்டல் நிலுவையில் உள்ளது. {common_tamil} இந்த வரிசை நிகழ்வு இன்னும் அனுப்பப்படவில்லை.",
        )
    if normalized_event == "ESCALATION_DUE":
        return NotificationContent(
            normalized_event,
            "maintenance_manager",
            f"Pending local escalation for the maintenance manager. {common_english} This queue event has not been sent.",
            f"பராமரிப்பு மேலாளருக்கான உள்ளூர் உயர்த்தல் நிலுவையில் உள்ளது. {common_tamil} இந்த வரிசை நிகழ்வு இன்னும் அனுப்பப்படவில்லை.",
        )

    return NotificationContent(
        normalized_event,
        "review",
        f"Pending local notification event {normalized_event}. {common_english} This event has not been sent.",
        f"உள்ளூர் அறிவிப்பு நிகழ்வு (ஆங்கில பதிவு: {normalized_event}) நிலுவையில் உள்ளது. {common_tamil} இந்த நிகழ்வு இன்னும் அனுப்பப்படவில்லை.",
    )
