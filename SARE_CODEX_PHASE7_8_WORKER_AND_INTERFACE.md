# SARE Community Agent — Phases 7 and 8

## Goal and stopping point
Complete the MVP's **safe scheduled follow-up processing** (Phase 7) and a **minimal mobile-friendly resident interface** (Phase 8). **Stop after implementation, tests, and a local demonstration guide.** The next working session will be a guided architecture and code review; do not begin live notification delivery, telephony, deployment, or additional AI model experimentation.

Project: `~/Desktop/sare-community-agent` (Python 3.12, FastAPI, SQLite, local Faster-Whisper and IndicTrans2).

## First: inspect and preserve
1. Read `README.md`, `app/main.py`, `app/database.py`, `app/followup.py`, `app/notifications.py`, `app/speech.py`, `app/translation.py`, current tests, and the actual OpenAPI schema.
2. Work with the **actual existing route and database contracts**; don't guess schemas or create duplicate logic.
3. Back up `complaints.db` before any necessary additive migration. Preserve all existing complaints, drafts, notification snapshots, and behavior of legacy endpoints.
4. Do not change Python/AI dependencies, drivers, models, or run model downloads without permission. Do not use real resident data for demonstrations.
5. Keep functionality modular and incremental. After Phase 7, run focused tests before starting Phase 8.

## Phase 7 — Safe, explicitly invoked follow-up worker
Build on the existing 24-hour reminder and 48-hour escalation logic and `notification_events` queue. Avoid implementing a second competing lifecycle engine.

Requirements:
- Add an explicit CLI (e.g. `python -m app.followup_worker --once`) that checks overdue **confirmed** complaints using database timestamps in UTC and existing configurable thresholds (`SARE_ACK_REMINDER_HOURS`, `SARE_ESCALATION_HOURS`).
- **Dry run by default**: show candidate reminders/escalations without any database writes or sends. Add an explicit opt-in flag for **queue-only** event creation, e.g. `--enqueue` (no SMS, WhatsApp, email, calls, or external API requests). Document the flags.
- Process each event at most once, even if the worker runs repeatedly or concurrent invocations occur; make idempotency durable at the database level if not already guaranteed.
- Respect current lifecycle: acknowledged complaints do not trigger unacknowledged reminders; unresolved cases can still escalate after the threshold; resolved/closed complaints do not generate new overdue events. Respect existing notification-event semantics and ensure all queued events remain `PENDING_NOT_SENT`.
- Do not create a resident-facing notification implying a message was delivered. Distinguish preview/queued/sent clearly.
- Prefer a one-shot worker and document how it *could* be scheduled externally later (cron/systemd timer). Do **not** silently install or enable any background service, timer, or always-running process.
- Test with a temporary SQLite database and controlled/frozen timestamps, including before/at/after thresholds, duplicates, status transitions, two sequential runs, dry-run side effects, and concurrent runs if practical.

## Phase 8 — Minimal resident web UI
Make a small, accessible, mobile-friendly interface using FastAPI templates/static files or another **minimal approach that fits existing code**. Avoid introducing a large frontend framework or a node toolchain without clear necessity.

Resident flow:
1. Choose a language or input style; design as an **extensible multilingual selector**, not Tamil/English-only. Initial named targets: **English, Tamil, Hindi, Malayalam, Telugu, Kannada**, plus an explicit unsupported/manual fallback and code-mixed/Romanized choices. **Important:** Codex previously reported that the current typed-intake schema lacks Kannada. Inspect actual capabilities, add Kannada to the supported schema/adapter if the existing IndicTrans2 model and mappings permit it, with tests, or clearly mark it unavailable and retain a manual-English fallback. Never falsely promise automatic processing for a language/input style that has not been validated.
2. Offer **typed complaint** and **upload a prerecorded audio file** (microphone capture can be optional; do not claim it exists if not implemented). Reuse existing `/complaint-intake/typed` and `/complaint-intake/voice` routes. Explain that Whisper's voice output can be wrong, especially for code-mixed speech.
3. For voice: display the returned raw transcript in an editable input **before** translation/draft creation. Require an explicit user action to advance.
4. Collect/allow correction of required block, category, issue, owner, urgency and English description as needed by the real typed-intake API. Do not make up these fields or silently infer them from uncertain speech. Where Romanized/code-mixed input requires manually reviewed English, present the necessary field visibly.
5. Show original input and English draft side by side (or stacked on mobile), editable wherever current APIs allow. Resident **explicitly confirms** before registration. Never use the legacy immediate-registration route for this UI.
6. Show confirmation with real complaint ID and current status. Provide an easy **track by complaint ID** view using existing complaint read endpoints, with understandable status messaging. No promise of authenticated identity or privacy protections beyond what's implemented.
7. Do not expose admin, status mutation, queue operations, or escalation controls in the resident UI. A simple staff test interface is out of scope.
8. Notifications in the MVP remain **English + Tamil**. This is independent of the languages accepted for complaint intake. No actual delivery.
9. Use understandable error messages for model unavailable, translation failed, unsupported language, invalid audio, server error; preserve user edits and avoid creating a confirmed complaint on failure.
10. Basic accessible labels, keyboard navigation, mobile layout, and clear distinction between unverified transcript, draft, and registered complaint.

## Verification and handoff
- Add deterministic offline tests using mocks for speech/translation; keep isolated tests independent of model downloads. Cover page serving, form flow, manual review boundary, draft confirmation, status lookup, and language/fallback validation.
- Run focused Phase 7 and Phase 8 tests. Run complete suite with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` where feasible. Known issue: FastAPI TestClient/AnyIO portal hangs **inside Codex sandbox**, while tests passed in user's normal Linux terminal. Use bounded commands; don't modify dependencies or app logic solely to hide sandbox timeouts. Ask user to run full suite locally when necessary.
- Provide precise local commands to launch FastAPI and try the interface in a browser, and one entirely fake/example complaint walk-through. Do not alter or delete existing `complaints.db` entries as a test cleanup.
- Report changed files, tests passed/failed/not run, database migration details (if any), and known limits (especially voice-code-mix accuracy, Kannada support, no live sends).
- **STOP after Phase 8**, without proceeding to Phase 9. Include a short `ARCHITECTURE_REVIEW_START_HERE.md` guide listing the actual modules and suggested reading order, without pretending to have completed the architectural review. Next session will cover the full code walkthrough together.

## Hard constraints
- Never silently register a complaint from AI output.
- No real notifications, phone calls, email, SMS, WhatsApp, or network integrations.
- No implicit scheduler installation or persistent worker.
- Keep existing stable endpoints, data, and bilingual templates.
- Never claim WER/CER or language accuracy without verified references.
