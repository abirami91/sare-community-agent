# SARE Community Agent — Phase 3: Minimal Complaint Registration & Escalation

## Objective
Build a small, dependable complaint workflow for a residential community. Residents may eventually speak or type in Tamil, Hindi, Malayalam, Telugu, English, and code-mixed languages; the registered complaint should be in English after the resident confirms its content.

**This phase is workflow-first. Do not add or benchmark AI models.** Keep existing multilingual/STT experiments intact for later integration.

## Existing project
- Project: `/home/abirami/Desktop/sare-community-agent`
- Python 3.12 virtual environment: `.venv`
- Existing FastAPI routes and SQLite storage under `app/`
- Existing tests under `tests/` and evaluation scripts under `evaluations/`
- Previous tests: complaint API tests passed (3/3) in the normal Linux terminal; Codex sandbox timed out when using FastAPI `TestClient`/AnyIO blocking portal, while isolated evaluation tests passed. Do not assume a sandbox timeout is an application defect.

## What to do first
1. Inspect `app/main.py`, `app/database.py`, the existing complaint models, `tests/test_complaints.py`, and any startup logic.
2. Summarize the current API and database schema before editing.
3. Propose the **smallest backward-compatible changes** and then implement them. Preserve existing endpoint behavior and data; do not delete or reset `complaints.db`.

## MVP user flow
1. A resident submits a **draft English complaint** (for now, manually entered English; later translated from voice/text).
2. The system displays the draft details for correction and confirmation.
3. **Only explicit confirmation** creates a registered complaint with an ID and timestamps.
4. A registered complaint has an owner/maintenance-team assignment and status; new complaints can start `OPEN` or `NEW` according to existing conventions.
5. A status update can record acknowledgment, work started, resolved, and reopened as appropriate to current code; keep the state model simple and documented.
6. A periodic **read-only overdue check** identifies actionable records:
   - Unacknowledged after **24 hours**: reminder due.
   - Still unresolved after **48 hours**: escalation due.
   - Resolved or closed: no overdue alert.
7. For the first version, output/log a **notification event** (or a reviewable queue/record), not a real phone call, SMS, or email. No external messages or calls without explicit configuration and consent.

These 24/48-hour thresholds are provisional. Make them configurable, not hardcoded throughout the code. Define from which timestamp each timer runs and avoid duplicate reminder/escalation events on repeated checks. Clarify how acknowledgment interacts with the 48-hour escalation rule.

## Scope and constraints
- Reuse the existing FastAPI and SQLite implementation; incremental edits only.
- Preserve existing DB rows and API compatibility. If schema changes are required, use a safe, additive migration with clear explanation and backup instructions rather than destructive `DROP TABLE` or DB recreation.
- Do not change existing test expectations merely to make tests pass.
- Don't install new packages unless strictly necessary; explain first.
- Keep business rules deterministic and testable; no LLM decision should silently register or escalate a complaint.
- Retain original submitted text/source metadata where appropriate, but avoid storing private voice recordings by default. Do not invent translations.
- Validate block, category, issue and required fields; if information is missing, require correction before confirmation.
- Follow-up is **not** a guarantee of maintenance action; record and surface actual statuses.
- Urgent dangers (e.g. someone trapped in a lift, electrical/fire hazards) must be directed to immediate human/emergency assistance rather than normal 24/48-hour handling; do not attempt to autonomously triage emergencies with an unvalidated LLM.
- Do not perform unattended outbound network calls or real calls.

## Suggested implementation order
### Part A — Registration and status
- Add or adapt request/response schemas and an explicit confirm/register operation, after inspecting the existing API.
- Implement complaint IDs, timestamp(s), and status transitions with minimal change.
- Add tests for draft validation, confirmation requirement, registration, retrieval, and status updates.

### Part B — Follow-up rules
- Implement a pure function/service that takes a complaint and `now` and returns `NONE`, `REMINDER_DUE`, or `ESCALATION_DUE` based on configured thresholds and status.
- Unit tests with fixed timestamps: just before/at/after 24 and 48 hours; acknowledged, in progress, resolved; invalid/missing timestamps; timezone-aware datetimes.
- Implement idempotent recording of due events or a dry-run option. Make it safe to run twice without duplicate outreach.

### Part C — Demo and documentation
- Provide a minimal end-to-end example with `curl` or a small local CLI: draft → confirm → registered → status → overdue check.
- Explain how a future multilingual translation/STT adapter feeds a draft without bypassing user confirmation.
- Document an optional future notification provider integration, but **do not implement automatic phone calls yet**.
- Run all focused tests with bounded commands. Use `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` if the unrelated Hydra plugin issue remains. If `TestClient` hangs in Codex sandbox, collect evidence and report it; do not rewrite production code solely to accommodate sandbox restrictions. The user already verified that 3 complaint tests pass in their normal terminal.

## Acceptance criteria
- A draft cannot be stored as a confirmed complaint without user confirmation.
- Registered complaint has English description, block/location, category/issue, stable ID, status, and created/updated timestamps.
- Existing complaints and endpoints remain usable.
- Overdue rules can be evaluated without sending messages or making calls.
- Repeated checks do not produce duplicate notification events.
- Tests cover success, invalid input, lifecycle, 24h/48h boundaries, and resolved cases.
- Provide a concise summary: changed files, any schema migration, sample commands, tests run, results, limitations, and next safe integration step.

## Stop condition
Deliver the MVP complaint workflow and documentation. **Do not** expand into a dashboard, new language model, voice-calling integration, deployment, or cloud services in this task.
