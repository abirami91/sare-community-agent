# SARE Community Agent — Phase 6 Notification Refinement

## Goal
Make resident notifications genuinely readable in **English and Tamil**, not Tamil templates with untranslated English category/status labels. Preserve multilingual complaint intake (English, Tamil, Hindi, Malayalam, Telugu, Kannada and extensible future languages). This change is ONLY about outgoing resident notifications; do not restrict intake languages.

## Existing implementation
- FastAPI and SQLite complaint workflow.
- `app/notifications.py` builds deterministic messages.
- Events store `recipient`, `english_message`, `tamil_message`, `delivery_state` snapshots.
- Read-only endpoint: `GET /complaints/{complaint_id}/notification-preview?event_type=COMPLAINT_REGISTERED`.
- `PENDING_NOT_SENT` means nothing has been delivered.
- Complaint #4 is an existing development example; do not modify it or existing notification rows unnecessarily.

## Tasks
1. Inspect `app/notifications.py`, the event types and status/category definitions, related API and tests before editing.
2. Introduce explicit, tested Tamil display-label mappings for **known** categories, status values, and recurring workflow terms (such as LIFT, WATER, OPEN, ACKNOWLEDGED, IN_PROGRESS, RESOLVED). Preserve canonical English codes in the database. Handle unknown values safely; do not invent translations.
3. Write natural, grammatically appropriate Tamil templates for registration, acknowledgment, progress, resolution, reminder, and escalation. English templates should remain clear.
4. For **dynamic issue descriptions**, prefer a resident-verified Tamil description if the existing record truly contains one and it can be traced to the complaint; otherwise do not silently present arbitrary English text as Tamil or machine-translate it without review. Clearly label any English-only detail in the Tamil message, or use a safe generic Tamil summary with complaint ID, block, category and status. Do not alter the English canonical record.
5. Keep preview **read-only**, and preserve append-only/historical notification snapshots. Do not retroactively overwrite queued messages unless explicitly requested.
6. Keep delivery local only: no SMS, WhatsApp, email, automated phone calls, or new network services.
7. Add focused, deterministic tests for all event types, known/unknown labels, Tamil Unicode output, multilingual intake unaffected, fallback behavior, and preview side effects. Do not load AI models or download dependencies.
8. Document the design trade-offs and show an example English/Tamil preview for a lift complaint.

## Verification
- Run the focused tests with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest ...`.
- Run the complete suite with a bounded timeout; if the Codex sandbox reproduces the known TestClient/AnyIO hang, report it rather than modifying production code to hide it. The user can verify the full suite outside the sandbox.
- Summarize changed files, test results, and any limitations.

## Acceptance criteria
- Resident notifications show natural Tamil for *known* category/status fields.
- The arbitrary issue text is not falsely represented as verified Tamil.
- English and Tamil messages contain a consistent complaint ID and current relevant state.
- Existing API, intake languages, complaint registration, and 24/48-hour escalation behavior remain unchanged.
- No notifications are actually delivered.
