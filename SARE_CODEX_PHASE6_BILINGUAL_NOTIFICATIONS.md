# SARE Community Agent — Phase 6: Bilingual Notification Generation

## Goal
Generate reliable, auditable **English + Tamil** notification content for residents when a confirmed complaint is registered, acknowledged, escalated, or resolved. Reuse the existing FastAPI + SQLite complaint workflow and local notification-event queue. **Do not send any real notifications in this phase.**

**Important distinction:** Resident **intake is multilingual and extensible** (English, Tamil, Hindi, Malayalam, Telugu, Kannada, and future languages; typed, spoken, native-script, Romanized, and code-mixed input where supported). English + Tamil is **only the initial outgoing notification language policy**, not a limit on complaint input languages.

## First: inspect the existing implementation
Read `app/main.py`, `app/database.py`, `app/followup.py`, `app/translation.py`, `app/speech.py`, the existing tests, and `README.md`. Determine the actual complaint states, event schema, reminder/escalation triggers, and database migration practices. Adapt this specification to those existing names and interfaces rather than inventing a parallel subsystem. Note any design inconsistencies before changing code.

## Scope
1. **Deterministic bilingual templates**: Add a small, testable formatter (e.g. `app/notifications.py`) which produces paired English and Tamil messages for:
   - Complaint registered/confirmed
   - Maintenance acknowledged or status updated to acknowledged/in progress, according to the actual state model
   - Reminder/escalation status, with truthful wording (do **not** claim delivery or human action just because an event was queued)
   - Complaint resolved (do not imply resident accepted the resolution)
2. **Safe interpolation**: Include complaint ID, block, issue/category, and current status where appropriate. Escape/sanitize or safely format arbitrary user-provided text; never evaluate it as a template. Don't invent timestamps, teams, resolution, or delivery outcomes. Prefer short, consistent, manually approved Tamil template strings; no LLM/IndicTrans2 is required for fixed status text. If inserting a free-form English issue description into a Tamil message, label/present it clearly as English rather than claiming it has been translated. Preserve the underlying English record and any source-language text.
3. **Integrate with existing event queue**: Reuse existing event generation/idempotency and transaction conventions; do not create duplicate reminder/escalation events or duplicate bilingual pairs on repeated checks. Decide whether messages should be generated at enqueue time or when read, and explain the trade-off in README. Include both language variants as distinguishable fields in a local preview/API response or database record, whichever best fits the existing schema. Make any SQLite migration strictly additive, safe for existing rows, and back up the development DB before schema edits. A notification event means **pending**, not sent.
4. **Preview and testing**: Expose a read-only or non-delivering way to inspect notification content for a test complaint, ideally through the existing API structure (if appropriate). If using an endpoint, ensure it never triggers a real send, does not mark events delivered, and avoids producing side effects unexpectedly. Make it easy to inspect bilingual content for existing **test complaint #4**, but do not assume that ID exists in every environment.
5. **Configuration and future-proofing**: Keep templates and language configuration modular so other outgoing languages can be added later. Avoid hardcoding an intake-language restriction. Do not introduce new translation models, notification providers, SMS, email, WhatsApp, automated calls, cron jobs, or a frontend here; those belong to later phases.

## Acceptance checks
- For an eligible confirmed complaint, a registration acknowledgment contains accurate **English and Tamil** text referring to the same complaint ID.
- Acknowledged and resolved states produce appropriate content; an escalation event gives the correct status/recipient distinction (team/manager vs resident), and does not falsely claim an actual message was sent.
- 24-hour reminder / 48-hour escalation rules remain exactly as implemented, including acknowledgment suppression rules and lack of escalation for resolved complaints.
- Repeated event checks are idempotent; notifications are not duplicated by language or by retries.
- Drafts and unconfirmed/failed translation inputs do **not** produce resident-registration acknowledgments.
- Missing optional metadata and arbitrary Unicode (including all six named intake languages) do not crash formatting.
- No model loading, external network calls, real notification sending, or production data deletion.
- Existing complaint registration, typed/voice intake, confirmation, and follow-up tests remain working.

## Tests and verification
Add offline `pytest` tests for formatting, English/Tamil strings, placeholders, status transitions, idempotency, and safe handling of unknown/missing data. Mock database operations or use isolated temporary SQLite databases; **do not write tests against the shared `complaints.db`**. Run focused tests in the Codex environment with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` and a bounded timeout. The full suite's FastAPI TestClient tests have previously hung **inside the Codex sandbox**, but passed in the user's normal Linux terminal. Report sandbox timeouts honestly; do not change dependencies to hide them. Provide the command for running the full suite outside the sandbox.

## Data safety and development rules
- Inspect before editing; make small focused changes.
- Preserve existing APIs and schema compatibility; migrations additive only.
- Back up the database before migration; do not alter/remove existing resident complaints, drafts, or events.
- Do not claim delivery or confirmation from the recipient unless recorded explicitly.
- Do not introduce new dependencies without prior explanation.
- Follow any existing repository `AGENTS.md` guidance.
- Show concise change list, tests run and results, Swagger or `curl` preview instructions, remaining limitations, and explicit next steps for Phase 7 (scheduler) and Phase 8 (resident-facing interface).

## Out of scope
- Actual SMS, WhatsApp, email, or phone calls
- Recurring scheduler/worker
- AI-based interpretation of a complaint, additional STT training, or improved language detection
- Full resident frontend

## Suggested Codex kickoff prompt
> Read `SARE_CODEX_PHASE6_BILINGUAL_NOTIFICATIONS.md`. Inspect the current database, event queue and complaint lifecycle first. Implement deterministic English + Tamil notification content and a safe local preview, reusing the current event flow. Keep multilingual complaint intake unchanged, run isolated offline tests, and do not send any real messages or modify dependencies.
