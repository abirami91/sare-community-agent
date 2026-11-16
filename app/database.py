"""SQLite persistence for the complaint workflow.

``init_db`` is intentionally additive: it creates new tables and adds missing
columns to the original complaints table. It never drops a table or resets a
database.
"""

import os
import sqlite3
from datetime import datetime, timezone
from typing import Any


DB_PATH = os.getenv("SARE_DB_PATH", "complaints.db")

COMPLAINT_COLUMNS = {
    "block": "TEXT",
    "issue": "TEXT",
    "owner": "TEXT",
    "created_at": "TEXT",
    "updated_at": "TEXT",
    "acknowledged_at": "TEXT",
    "work_started_at": "TEXT",
    "resolved_at": "TEXT",
    "reopened_at": "TEXT",
    "source_text": "TEXT",
    "source_language": "TEXT",
}

DRAFT_COLUMNS = {
    "input_style": "TEXT",
    "translation_status": "TEXT",
    "translation_provider": "TEXT",
    "translation_error": "TEXT",
}

NOTIFICATION_EVENT_COLUMNS = {
    "recipient": "TEXT",
    "english_message": "TEXT",
    "tamil_message": "TEXT",
    "delivery_state": "TEXT",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    # A modest timeout lets independently invoked one-shot workers resolve a
    # brief write race through the event's unique key instead of failing early.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Create or safely migrate the workflow schema without modifying old rows."""
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                location TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN'
            )
            """
        )
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(complaints)")}
        for column, definition in COMPLAINT_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE complaints ADD COLUMN {column} {definition}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS complaint_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                block TEXT NOT NULL,
                category TEXT NOT NULL,
                issue TEXT NOT NULL,
                description TEXT NOT NULL,
                owner TEXT NOT NULL,
                source_text TEXT,
                source_language TEXT,
                input_style TEXT,
                translation_status TEXT,
                translation_provider TEXT,
                translation_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                confirmed_complaint_id INTEGER UNIQUE,
                confirmed_at TEXT
            )
            """
        )
        existing_draft_columns = {row["name"] for row in conn.execute("PRAGMA table_info(complaint_drafts)")}
        for column, definition in DRAFT_COLUMNS.items():
            if column not in existing_draft_columns:
                conn.execute(f"ALTER TABLE complaint_drafts ADD COLUMN {column} {definition}")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS notification_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                complaint_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                recipient TEXT,
                english_message TEXT,
                tamil_message TEXT,
                delivery_state TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(complaint_id, event_type)
            )
            """
        )
        existing_event_columns = {row["name"] for row in conn.execute("PRAGMA table_info(notification_events)")}
        for column, definition in NOTIFICATION_EVENT_COLUMNS.items():
            if column not in existing_event_columns:
                conn.execute(f"ALTER TABLE notification_events ADD COLUMN {column} {definition}")


def save_complaint(category: str, location: str, description: str) -> int:
    """Legacy immediate-registration helper retained for POST /complaints."""
    timestamp = utc_now()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO complaints (category, location, description, status, created_at, updated_at)
            VALUES (?, ?, ?, 'OPEN', ?, ?)
            """,
            (category, location, description, timestamp, timestamp),
        )
        return cursor.lastrowid


def get_all_complaints() -> list[dict[str, Any]]:
    """Legacy list shape retained for existing API consumers."""
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id AS complaint_id, category, location, description, status
            FROM complaints ORDER BY id
            """
        ).fetchall()
        return [dict(row) for row in rows]


def _complaint_row(conn: sqlite3.Connection, complaint_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT id AS complaint_id, category, location, block, issue, description,
               owner, status, created_at, updated_at, acknowledged_at,
               work_started_at, resolved_at, reopened_at, source_text, source_language
        FROM complaints WHERE id = ?
        """,
        (complaint_id,),
    ).fetchone()


def get_complaint(complaint_id: int) -> dict[str, Any] | None:
    with _connect() as conn:
        row = _complaint_row(conn, complaint_id)
        return dict(row) if row else None


def create_draft(draft: dict[str, Any]) -> dict[str, Any]:
    timestamp = utc_now()
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO complaint_drafts
                (block, category, issue, description, owner, source_text, source_language,
                 input_style, translation_status, translation_provider, translation_error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft["block"], draft["category"], draft["issue"], draft["description"],
                draft["owner"], draft.get("source_text"), draft.get("source_language"),
                draft.get("input_style"), draft.get("translation_status"), draft.get("translation_provider"),
                draft.get("translation_error"), timestamp, timestamp,
            ),
        )
        return get_draft(cursor.lastrowid, conn)


def get_draft(draft_id: int, conn: sqlite3.Connection | None = None) -> dict[str, Any] | None:
    if conn is None:
        with _connect() as new_conn:
            return get_draft(draft_id, new_conn)
    row = conn.execute(
        """
        SELECT id AS draft_id, block, category, issue, description, owner, source_text,
               source_language, input_style, translation_status, translation_provider,
               translation_error, created_at, updated_at, confirmed_complaint_id, confirmed_at
        FROM complaint_drafts WHERE id = ?
        """,
        (draft_id,),
    ).fetchone()
    return dict(row) if row else None


def update_draft(draft_id: int, draft: dict[str, Any]) -> dict[str, Any] | None:
    timestamp = utc_now()
    with _connect() as conn:
        current = get_draft(draft_id, conn)
        if current is None or current["confirmed_complaint_id"] is not None:
            return None
        conn.execute(
            """
            UPDATE complaint_drafts
            SET block=?, category=?, issue=?, description=?, owner=?, source_text=?, source_language=?, updated_at=?
            WHERE id=?
            """,
            (
                draft["block"], draft["category"], draft["issue"], draft["description"], draft["owner"],
                draft.get("source_text"), draft.get("source_language"), timestamp, draft_id,
            ),
        )
        return get_draft(draft_id, conn)


def confirm_draft(draft_id: int) -> dict[str, Any] | None:
    """Atomically turn one unconfirmed draft into exactly one complaint."""
    timestamp = utc_now()
    with _connect() as conn:
        draft = get_draft(draft_id, conn)
        if draft is None or draft["confirmed_complaint_id"] is not None:
            return None
        cursor = conn.execute(
            """
            INSERT INTO complaints
                (category, location, block, issue, description, owner, status, created_at, updated_at,
                 source_text, source_language)
            VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?)
            """,
            (
                draft["category"], draft["block"], draft["block"], draft["issue"], draft["description"],
                draft["owner"], timestamp, timestamp, draft["source_text"], draft["source_language"],
            ),
        )
        complaint_id = cursor.lastrowid
        conn.execute(
            "UPDATE complaint_drafts SET confirmed_complaint_id=?, confirmed_at=?, updated_at=? WHERE id=?",
            (complaint_id, timestamp, timestamp, draft_id),
        )
        return dict(_complaint_row(conn, complaint_id))


ALLOWED_TRANSITIONS = {
    "OPEN": {"ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED", "CLOSED"},
    "ACKNOWLEDGED": {"IN_PROGRESS", "RESOLVED", "CLOSED"},
    "IN_PROGRESS": {"RESOLVED", "CLOSED"},
    "RESOLVED": {"OPEN"},
    "CLOSED": {"OPEN"},
}


def update_complaint_status(complaint_id: int, status: str, owner: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Return (complaint, error_code), recording lifecycle timestamps."""
    new_status = status.upper()
    timestamp = utc_now()
    with _connect() as conn:
        current = _complaint_row(conn, complaint_id)
        if current is None:
            return None, "NOT_FOUND"
        old_status = current["status"].upper()
        if new_status != old_status and new_status not in ALLOWED_TRANSITIONS.get(old_status, set()):
            return None, "INVALID_TRANSITION"

        updates = ["status = ?", "updated_at = ?"]
        values: list[Any] = [new_status, timestamp]
        if owner is not None:
            updates.append("owner = ?")
            values.append(owner)
        if new_status == "ACKNOWLEDGED" and current["acknowledged_at"] is None:
            updates.append("acknowledged_at = ?")
            values.append(timestamp)
        if new_status == "IN_PROGRESS":
            if current["acknowledged_at"] is None:
                updates.append("acknowledged_at = ?")
                values.append(timestamp)
            if current["work_started_at"] is None:
                updates.append("work_started_at = ?")
                values.append(timestamp)
        if new_status == "RESOLVED" and current["resolved_at"] is None:
            updates.append("resolved_at = ?")
            values.append(timestamp)
        if new_status == "OPEN" and old_status in {"RESOLVED", "CLOSED"}:
            updates.append("reopened_at = ?")
            values.append(timestamp)
        values.append(complaint_id)
        conn.execute(f"UPDATE complaints SET {', '.join(updates)} WHERE id = ?", values)
        return dict(_complaint_row(conn, complaint_id)), None


def record_notification_event(
    complaint_id: int,
    event_type: str,
    *,
    recipient: str | None = None,
    english_message: str | None = None,
    tamil_message: str | None = None,
    delivery_state: str = "PENDING_NOT_SENT",
) -> bool:
    """Store a reviewable local queue item once; this sends no notification."""
    with _connect() as conn:
        cursor = conn.execute(
            """
            INSERT INTO notification_events
                (complaint_id, event_type, recipient, english_message, tamil_message, delivery_state, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(complaint_id, event_type) DO NOTHING
            """,
            (complaint_id, event_type, recipient, english_message, tamil_message, delivery_state, utc_now()),
        )
        return cursor.rowcount == 1


def get_notification_events() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id AS event_id, complaint_id, event_type, recipient, english_message,
                   tamil_message, delivery_state, created_at
            FROM notification_events ORDER BY id
            """
        ).fetchall()
        return [dict(row) for row in rows]


def get_all_complaints_for_followup() -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id AS complaint_id, status, created_at, acknowledged_at
            FROM complaints ORDER BY id
            """
        ).fetchall()
        return [dict(row) for row in rows]
