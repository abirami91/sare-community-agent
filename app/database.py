"""SQLite persistence for the complaint workflow.

``init_db`` is intentionally additive: it creates new tables and adds missing
columns to the original complaints table. It never drops a table or resets a
database.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator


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
    "intake_mode": "TEXT",
    "description_language": "TEXT",
    "reported_duration_text": "TEXT",
    "extraction_status": "TEXT",
    "original_transcript": "TEXT",
    "maintenance_role": "TEXT",
    "routine_notification_blocked": "INTEGER",
    "work_completed_at": "TEXT",
}

DRAFT_COLUMNS = {
    "input_style": "TEXT",
    "translation_status": "TEXT",
    "translation_provider": "TEXT",
    "translation_error": "TEXT",
    "intake_mode": "TEXT",
    "description_language": "TEXT",
    "reported_duration_text": "TEXT",
    "extraction_status": "TEXT",
    "cancelled_at": "TEXT",
    "original_transcript": "TEXT",
    "routine_notification_blocked": "INTEGER NOT NULL DEFAULT 0",
}

NOTIFICATION_EVENT_COLUMNS = {
    "recipient": "TEXT",
    "english_message": "TEXT",
    "tamil_message": "TEXT",
    "delivery_state": "TEXT",
}


def _create_translation_tables(conn: sqlite3.Connection) -> None:
    """Create additive cache and quota tables; never alter complaint records."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS translation_cache (
            cache_key TEXT PRIMARY KEY,
            source_language TEXT NOT NULL,
            target_language TEXT NOT NULL,
            model_id TEXT NOT NULL,
            translated_text TEXT NOT NULL,
            source_characters INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            last_used_at TEXT NOT NULL,
            hit_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS translation_usage_daily (
            project_id TEXT NOT NULL,
            usage_date TEXT NOT NULL,
            characters_reserved INTEGER NOT NULL DEFAULT 0,
            characters_succeeded INTEGER NOT NULL DEFAULT 0,
            request_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (project_id, usage_date)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS translation_usage_monthly (
            project_id TEXT NOT NULL,
            usage_month TEXT NOT NULL,
            characters_reserved INTEGER NOT NULL DEFAULT 0,
            characters_succeeded INTEGER NOT NULL DEFAULT 0,
            request_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (project_id, usage_month)
        )
        """
    )


def _create_speech_usage_table(conn: sqlite3.Connection) -> None:
    """Create additive Cloud STT metering storage without retaining audio."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS speech_usage_daily (
            project_id TEXT NOT NULL,
            provider TEXT NOT NULL,
            usage_date TEXT NOT NULL,
            seconds_reserved REAL NOT NULL DEFAULT 0,
            seconds_succeeded REAL NOT NULL DEFAULT 0,
            request_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (project_id, provider, usage_date)
        )
        """
    )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    # A modest timeout lets independently invoked one-shot workers resolve a
    # brief write race through the event's unique key instead of failing early.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def immediate_transaction() -> Iterator[sqlite3.Connection]:
    """Provide a short SQLite write transaction for an inbound webhook.

    ``BEGIN IMMEDIATE`` serializes competing deliveries before either one can
    alter a conversation or confirm its draft.  The caller must not perform
    network work while holding this transaction.
    """
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
                confirmed_at TEXT,
                cancelled_at TEXT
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
        conn.execute("""CREATE TABLE IF NOT EXISTS telephone_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, complaint_id INTEGER NOT NULL UNIQUE,
            role TEXT NOT NULL, language TEXT NOT NULL, message TEXT NOT NULL,
            status TEXT NOT NULL, provider TEXT NOT NULL, provider_call_id TEXT,
            failure_detail TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            FOREIGN KEY (complaint_id) REFERENCES complaints(id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS maintenance_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            complaint_id INTEGER NOT NULL UNIQUE,
            role TEXT NOT NULL, language TEXT NOT NULL, message TEXT NOT NULL,
            created_at TEXT NOT NULL, delivery_state TEXT NOT NULL DEFAULT 'QUEUED',
            acknowledged_at TEXT, acknowledged_by TEXT,
            FOREIGN KEY (complaint_id) REFERENCES complaints(id))""")
        conn.execute("CREATE INDEX IF NOT EXISTS maintenance_pending_role ON maintenance_notifications(role, acknowledged_at, id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS maintenance_audio (
            notification_id INTEGER PRIMARY KEY, state TEXT NOT NULL, provider TEXT NOT NULL,
            audio BLOB, error_code TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            FOREIGN KEY(notification_id) REFERENCES maintenance_notifications(id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tts_usage_daily (
            usage_date TEXT PRIMARY KEY, characters_reserved INTEGER NOT NULL,
            request_count INTEGER NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS maintenance_remembered_sessions (
            token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, role TEXT NOT NULL,
            credential_fingerprint TEXT NOT NULL, expires_at REAL NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS complaint_status_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, complaint_id INTEGER NOT NULL,
            event TEXT NOT NULL, actor TEXT NOT NULL, actor_role TEXT, created_at TEXT NOT NULL,
            from_value TEXT, to_value TEXT, FOREIGN KEY(complaint_id) REFERENCES complaints(id))""")
        history_columns = {row['name'] for row in conn.execute('PRAGMA table_info(complaint_status_history)')}
        if 'comment' not in history_columns:
            conn.execute('ALTER TABLE complaint_status_history ADD COLUMN comment TEXT')
        _create_translation_tables(conn)
        _create_speech_usage_table(conn)
        conn.execute("CREATE TABLE IF NOT EXISTS resident_tracking (complaint_id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL)")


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
               work_started_at, resolved_at, reopened_at, source_text, source_language,
               intake_mode, description_language, reported_duration_text, extraction_status, original_transcript, maintenance_role, routine_notification_blocked, work_completed_at
        FROM complaints WHERE id = ?
        """,
        (complaint_id,),
    ).fetchone()


def get_complaint(
    complaint_id: int, conn: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    if conn is None:
        with _connect() as new_conn:
            return get_complaint(complaint_id, new_conn)
    row = _complaint_row(conn, complaint_id)
    return dict(row) if row else None


def create_draft(
    draft: dict[str, Any], conn: sqlite3.Connection | None = None
) -> dict[str, Any]:
    if conn is None:
        with _connect() as new_conn:
            return create_draft(draft, new_conn)
    timestamp = utc_now()
    cursor = conn.execute(
        """
        INSERT INTO complaint_drafts
            (block, category, issue, description, owner, source_text, source_language,
             input_style, translation_status, translation_provider, translation_error,
             intake_mode, description_language, reported_duration_text, extraction_status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            draft["block"], draft["category"], draft["issue"], draft["description"],
            draft["owner"], draft.get("source_text"), draft.get("source_language"),
            draft.get("input_style"), draft.get("translation_status"), draft.get("translation_provider"),
            draft.get("translation_error"), draft.get("intake_mode"),
            draft.get("description_language"), draft.get("reported_duration_text"),
            draft.get("extraction_status"), timestamp, timestamp,
        ),
    )
    from app.telephone import routine_safe
    blocked = not routine_safe(draft.get('description'), draft.get('source_text'))
    conn.execute('UPDATE complaint_drafts SET routine_notification_blocked=?, original_transcript=? WHERE id=?',
                 (int(blocked), draft.get('source_text') if draft.get('intake_mode') == 'voice' else None, cursor.lastrowid))
    saved = get_draft(cursor.lastrowid, conn)
    assert saved is not None
    return saved


def get_draft(draft_id: int, conn: sqlite3.Connection | None = None) -> dict[str, Any] | None:
    if conn is None:
        with _connect() as new_conn:
            return get_draft(draft_id, new_conn)
    row = conn.execute(
        """
        SELECT id AS draft_id, block, category, issue, description, owner, source_text,
               source_language, input_style, translation_status, translation_provider,
               translation_error, intake_mode, description_language, reported_duration_text,
               extraction_status, original_transcript, routine_notification_blocked, created_at, updated_at, confirmed_complaint_id, confirmed_at, cancelled_at
        FROM complaint_drafts WHERE id = ?
        """,
        (draft_id,),
    ).fetchone()
    return dict(row) if row else None


def update_draft(
    draft_id: int, draft: dict[str, Any], conn: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    if conn is None:
        with _connect() as new_conn:
            return update_draft(draft_id, draft, new_conn)
    timestamp = utc_now()
    current = get_draft(draft_id, conn)
    if current is None or current["confirmed_complaint_id"] is not None or current["cancelled_at"] is not None:
        return None
    from app.telephone import routine_safe
    if not routine_safe(draft.get('description'), draft.get('source_text')):
        conn.execute('UPDATE complaint_drafts SET routine_notification_blocked=1 WHERE id=?', (draft_id,))
    conn.execute(
        """
        UPDATE complaint_drafts
        SET block=?, category=?, issue=?, description=?, owner=?, source_text=?, source_language=?, reported_duration_text=?, updated_at=?
        WHERE id=?
        """,
        (
            draft["block"], draft["category"], draft["issue"], draft["description"], draft["owner"],
            draft.get("source_text"), draft.get("source_language"), draft.get("reported_duration_text", current.get("reported_duration_text")), timestamp, draft_id,
        ),
    )
    return get_draft(draft_id, conn)


def confirm_draft(
    draft_id: int, conn: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    """Atomically turn one unconfirmed draft into exactly one complaint."""
    if conn is None:
        with _connect() as new_conn:
            return confirm_draft(draft_id, new_conn)
    timestamp = utc_now()
    draft = get_draft(draft_id, conn)
    if draft is None or draft["confirmed_complaint_id"] is not None or draft["cancelled_at"] is not None:
        return None
    cursor = conn.execute(
        """
        INSERT INTO complaints
            (category, location, block, issue, description, owner, status, created_at, updated_at,
             source_text, source_language, intake_mode, description_language,
             reported_duration_text, extraction_status, original_transcript)
        VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            draft["category"], draft["block"], draft["block"], draft["issue"], draft["description"],
            draft["owner"], timestamp, timestamp, draft["source_text"], draft["source_language"],
            draft.get("intake_mode"), draft.get("description_language"),
            draft.get("reported_duration_text"), draft.get("extraction_status"), draft.get("original_transcript"),
        ),
    )
    complaint_id = cursor.lastrowid
    conn.execute(
        "UPDATE complaint_drafts SET confirmed_complaint_id=?, confirmed_at=?, updated_at=? WHERE id=?",
        (complaint_id, timestamp, timestamp, draft_id),
    )
    conn.execute('UPDATE complaints SET routine_notification_blocked=? WHERE id=?', (int(bool(draft.get('routine_notification_blocked'))), complaint_id))
    conn.execute("INSERT INTO complaint_status_history (complaint_id,event,actor,created_at,to_value) VALUES (?, 'REGISTERED', 'resident', ?, 'REGISTERED')", (complaint_id,timestamp))
    complaint = dict(_complaint_row(conn, complaint_id))
    from app.telephone_jobs import enqueue
    from app.telephone import assignment
    if not draft.get("routine_notification_blocked"):
        enqueue(conn, complaint)
        from app.maintenance import enqueue_notification
        enqueue_notification(conn, complaint)
    else:
        from app.telephone import assignment
        conn.execute("UPDATE complaints SET maintenance_role=? WHERE id=?", (assignment(complaint["category"]), complaint_id))
    if conn.execute('SELECT 1 FROM maintenance_notifications WHERE complaint_id=?', (complaint_id,)).fetchone():
        conn.execute("INSERT INTO complaint_status_history (complaint_id,event,actor,created_at,from_value,to_value) VALUES (?, 'ASSIGNED', 'system', ?, 'REGISTERED', ?)", (complaint_id,timestamp,assignment(complaint['category'])))
    return dict(_complaint_row(conn, complaint_id))


def cancel_draft(draft_id: int, conn: sqlite3.Connection | None = None) -> bool:
    """Terminally cancel an unconfirmed draft so it cannot later register."""
    if conn is None:
        with _connect() as new_conn:
            return cancel_draft(draft_id, new_conn)
    timestamp = utc_now()
    cursor = conn.execute(
        """
        UPDATE complaint_drafts SET cancelled_at = ?, updated_at = ?
        WHERE id = ? AND confirmed_complaint_id IS NULL AND cancelled_at IS NULL
        """,
        (timestamp, timestamp, draft_id),
    )
    return cursor.rowcount == 1


ALLOWED_TRANSITIONS = {
    "OPEN": {"ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED", "CLOSED"},
    "ACKNOWLEDGED": {"IN_PROGRESS", "RESOLVED", "CLOSED"},
    "IN_PROGRESS": {"RESOLVED", "CLOSED"},
    "RESOLVED": {"OPEN"},
    "CLOSED": {"OPEN"},
}


def update_complaint_status(complaint_id: int, status: str, owner: str | None = None) -> tuple[dict[str, Any] | None, str | None]:
    """Legacy operator API follows the same lifecycle and records its actor."""
    from fastapi import HTTPException
    from app.lifecycle import transition
    try:
        with immediate_transaction() as conn:
            row = conn.execute('SELECT maintenance_role, status FROM complaints WHERE id=?', (complaint_id,)).fetchone()
            if row is None:
                return None, 'NOT_FOUND'
            action = status.upper()
            # Records created by the original API predate team assignments and
            # maintenance notifications. Preserve their original lifecycle.
            if row['maintenance_role'] is None:
                if action == row['status']:
                    return dict(_complaint_row(conn, complaint_id)), None
                if action not in ALLOWED_TRANSITIONS.get(row['status'], set()):
                    return None, 'INVALID_TRANSITION'
                timestamp_column = {'ACKNOWLEDGED': 'acknowledged_at', 'IN_PROGRESS': 'work_started_at',
                                    'RESOLVED': 'resolved_at', 'OPEN': 'reopened_at'}.get(action)
                now = utc_now()
                conn.execute('UPDATE complaints SET status=?, updated_at=?, owner=COALESCE(?, owner) WHERE id=?',
                             (action, now, owner, complaint_id))
                if timestamp_column:
                    conn.execute(f'UPDATE complaints SET {timestamp_column}=COALESCE({timestamp_column}, ?) WHERE id=?',
                                 (now, complaint_id))
                from app.lifecycle import event
                event(conn, complaint_id, action, 'legacy_api_key', None, row['status'], action)
                return dict(_complaint_row(conn, complaint_id)), None
            if row['status'] in ('RESOLVED', 'CLOSED') and action in ('ACKNOWLEDGED', 'IN_PROGRESS'):
                return None, 'INVALID_TRANSITION'
            transition(conn, complaint_id, action, 'legacy_api_key', row['maintenance_role'], admin=action in ('RESOLVED','CLOSED'))
            if owner is not None:
                conn.execute('UPDATE complaints SET owner=? WHERE id=?', (owner, complaint_id))
            return dict(_complaint_row(conn, complaint_id)), None
    except HTTPException as exc:
        return None, 'NOT_FOUND' if exc.status_code == 404 else 'INVALID_TRANSITION'


def record_notification_event(
    complaint_id: int,
    event_type: str,
    *,
    recipient: str | None = None,
    english_message: str | None = None,
    tamil_message: str | None = None,
    delivery_state: str = "PENDING_NOT_SENT",
    conn: sqlite3.Connection | None = None,
) -> bool:
    """Store a reviewable local queue item once; this sends no notification."""
    if conn is None:
        with _connect() as new_conn:
            return record_notification_event(
                complaint_id,
                event_type,
                recipient=recipient,
                english_message=english_message,
                tamil_message=tamil_message,
                delivery_state=delivery_state,
                conn=new_conn,
            )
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


def get_translation_cache(cache_key: str) -> dict[str, Any] | None:
    """Return a cached NMT result and record its local use without a cloud call."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM translation_cache WHERE cache_key = ?", (cache_key,)
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE translation_cache SET last_used_at = ?, hit_count = hit_count + 1 WHERE cache_key = ?",
            (utc_now(), cache_key),
        )
        return dict(row)


def store_translation_cache(
    cache_key: str,
    source_language: str,
    target_language: str,
    model_id: str,
    translated_text: str,
    source_characters: int,
) -> None:
    """Persist a successful translation only; the original input remains hashed."""
    timestamp = utc_now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO translation_cache
                (cache_key, source_language, target_language, model_id, translated_text,
                 source_characters, created_at, last_used_at, hit_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            ON CONFLICT(cache_key) DO NOTHING
            """,
            (
                cache_key,
                source_language,
                target_language,
                model_id,
                translated_text,
                source_characters,
                timestamp,
                timestamp,
            ),
        )


def reserve_translation_characters(
    project_id: str,
    usage_date: str,
    usage_month: str,
    characters: int,
    daily_limit: int,
    monthly_limit: int,
) -> tuple[bool, str | None]:
    """Atomically reserve a potential billable request against both limits.

    Reservations remain after a provider failure because Google may have
    received and charged the request before returning that failure.
    """
    if characters <= 0:
        raise ValueError("characters must be positive")
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        daily = conn.execute(
            "SELECT characters_reserved FROM translation_usage_daily "
            "WHERE project_id = ? AND usage_date = ?",
            (project_id, usage_date),
        ).fetchone()
        monthly = conn.execute(
            "SELECT characters_reserved FROM translation_usage_monthly "
            "WHERE project_id = ? AND usage_month = ?",
            (project_id, usage_month),
        ).fetchone()
        if (daily["characters_reserved"] if daily else 0) + characters > daily_limit:
            return False, "daily"
        if (monthly["characters_reserved"] if monthly else 0) + characters > monthly_limit:
            return False, "monthly"
        conn.execute(
            """
            INSERT INTO translation_usage_daily
                (project_id, usage_date, characters_reserved, request_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(project_id, usage_date) DO UPDATE SET
                characters_reserved = characters_reserved + excluded.characters_reserved,
                request_count = request_count + 1
            """,
            (project_id, usage_date, characters),
        )
        conn.execute(
            """
            INSERT INTO translation_usage_monthly
                (project_id, usage_month, characters_reserved, request_count)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(project_id, usage_month) DO UPDATE SET
                characters_reserved = characters_reserved + excluded.characters_reserved,
                request_count = request_count + 1
            """,
            (project_id, usage_month, characters),
        )
    return True, None


def mark_translation_characters_success(
    project_id: str, usage_date: str, usage_month: str, characters: int
) -> None:
    """Record successful text returned by the provider after a reservation."""
    with _connect() as conn:
        conn.execute(
            """
            UPDATE translation_usage_daily
            SET characters_succeeded = characters_succeeded + ?
            WHERE project_id = ? AND usage_date = ?
            """,
            (characters, project_id, usage_date),
        )
        conn.execute(
            """
            UPDATE translation_usage_monthly
            SET characters_succeeded = characters_succeeded + ?
            WHERE project_id = ? AND usage_month = ?
            """,
            (characters, project_id, usage_month),
        )


def get_translation_usage(project_id: str) -> dict[str, list[dict[str, Any]]]:
    """Internal reporting seam; intentionally not exposed as an unauthenticated API."""
    with _connect() as conn:
        daily = conn.execute(
            "SELECT * FROM translation_usage_daily WHERE project_id = ? ORDER BY usage_date",
            (project_id,),
        ).fetchall()
        monthly = conn.execute(
            "SELECT * FROM translation_usage_monthly WHERE project_id = ? ORDER BY usage_month",
            (project_id,),
        ).fetchall()
        return {"daily": [dict(row) for row in daily], "monthly": [dict(row) for row in monthly]}


def reserve_speech_seconds(
    project_id: str,
    provider: str,
    usage_date: str,
    duration_seconds: float,
    daily_limit_seconds: float,
) -> bool:
    """Atomically reserve a possible billable Cloud STT request duration."""
    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT seconds_reserved FROM speech_usage_daily
            WHERE project_id = ? AND provider = ? AND usage_date = ?
            """,
            (project_id, provider, usage_date),
        ).fetchone()
        if (row["seconds_reserved"] if row else 0) + duration_seconds > daily_limit_seconds:
            return False
        conn.execute(
            """
            INSERT INTO speech_usage_daily
                (project_id, provider, usage_date, seconds_reserved, request_count)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(project_id, provider, usage_date) DO UPDATE SET
                seconds_reserved = seconds_reserved + excluded.seconds_reserved,
                request_count = request_count + 1
            """,
            (project_id, provider, usage_date, duration_seconds),
        )
    return True


def mark_speech_seconds_success(
    project_id: str, provider: str, usage_date: str, duration_seconds: float
) -> None:
    """Record a successful Cloud STT response after its duration reservation."""
    with _connect() as conn:
        conn.execute(
            """
            UPDATE speech_usage_daily
            SET seconds_succeeded = seconds_succeeded + ?
            WHERE project_id = ? AND provider = ? AND usage_date = ?
            """,
            (duration_seconds, project_id, provider, usage_date),
        )


def get_speech_usage(project_id: str) -> list[dict[str, Any]]:
    """Internal reporting seam; never exposed by the unauthenticated resident API."""
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM speech_usage_daily WHERE project_id = ?
            ORDER BY provider, usage_date
            """,
            (project_id,),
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
