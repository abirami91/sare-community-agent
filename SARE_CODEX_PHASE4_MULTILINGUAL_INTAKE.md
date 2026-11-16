# SARE Community Agent — Phase 4: Multilingual Complaint Intake

## Objective

Integrate **typed multilingual complaint input → English draft → explicit resident review/confirmation → existing complaint registration**. Reuse the existing Phase 3 workflow; do not build new routing or notification logic. Voice remains a follow-up integration after typed input works.

## Project context

- Local project: `~/Desktop/sare-community-agent`
- Python 3.12 virtual environment `.venv`, FastAPI, SQLite.
- Phase 3 already provides complaint drafts, confirmation, status updates, overdue checks, and a local notification-event queue.
- Existing experimental components: IndicTrans2 local translation under `models/indictrans2-indic-en-dist-200M` and `evaluations/test_indic_translation.py`; Qwen/Ollama extraction experiments; Faster-Whisper Base/Small benchmark under `evaluations/`.
- Known language coverage: Tamil, Hindi, Malayalam, Telugu and English. IndicTrans2 has been exercised on **native-script** examples, not reliably on Romanized/code-mixed input.
- Local `tests/` passed **47 tests** outside the Codex sandbox. Within Codex, legacy FastAPI TestClient tests can hang due to sandbox AnyIO portal behavior; do not change working production dependencies to mask this.

## Scope and implementation order

### 1. Inspect first

Read `app/main.py`, `app/database.py`, `app/followup.py`, `README.md`, existing draft/confirmation API schemas, relevant tests, and the translation experiments. Discover exact signatures and schema fields instead of assuming them. Before editing, briefly summarize a minimal integration design and list intended files.

### 2. Typed-text intake MVP

Add a **new** intake-to-draft path (endpoint or small service with a thin API layer, whichever suits existing code) for resident-typed complaints. Keep current draft, confirmation, and legacy complaint endpoints working.

- Accept input text and selected language: English, Tamil, Hindi, Malayalam, Telugu; optionally record native-script vs Romanized/code-mixed as an input-style label.
- For English: use the user's text as an English draft, without an unnecessary translation call.
- For **native-script** Tamil/Hindi/Malayalam/Telugu: use the already-installed local IndicTrans2 workflow, loading lazily and reusing the model rather than reloading for every request.
- **Do not claim reliable handling of Romanized or code-mixed input.** For now, if not supported, return a clear `needs_manual_english_review`/equivalent state, allow manually entered English text, and document the limitation. Do not silently use native-script translation on Romanized text or invent missing details.
- Preserve original text, source language, translated English draft, translation/processing status, and any error/uncertainty indicators. Choose the smallest safe additive database change only if these cannot be represented by existing draft fields; preserve legacy rows.
- Translation is not complaint extraction. Do not generate a block, duration, priority, or issue that is absent from the source. If the existing draft schema requires structured fields, have the resident supply or explicitly verify them; do not invent values.
- English drafts must be **editable** through the existing draft-update mechanism. Show both original and English versions in the API response so residents can check meaning (a UI is not required in this phase).
- Reuse the **existing Phase 3 confirmation endpoint** for registration; the intake endpoint must never register a complaint automatically.
- Report translation failures clearly without creating a confirmed complaint. Avoid retaining voice/audio in this phase.

### 3. Voice integration plan only (no implementation yet)

Document the minimal later path: recording → Faster-Whisper transcription → editable transcript → English translation/manual correction → draft → explicit confirmation. Do not install or run additional models for this task. Preserve the source transcript and surface uncertainty; note known Tanglish errors with Whisper Base/Small.

### 4. Offline automated tests

Add mocked/stubbed tests **without running or downloading AI models** for:

- English input bypasses translation.
- Native-script Indian-language input calls the expected translation adapter; the draft contains exactly the returned English text.
- Unsupported Romanized/code-mixed input is flagged for correction, not passed through as a verified translation.
- Translation failure does not register a complaint.
- Original text/language and English draft remain retrievable.
- A draft is not registered until explicit confirmation.
- Existing API and database behavior remains intact; migrations are non-destructive.

Keep tests independent of Ollama/Hugging Face downloads. Prefer dependency injection or patching. Run focused tests with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest ...`, and try the full suite within a bounded timeout; report sandbox-specific hangs rather than changing dependencies.

### 5. Documentation and manual demonstration

Update the project README with the **exact** new endpoint paths and request/response JSON examples discovered from the implementation, not invented examples. Include a minimal Swagger walkthrough:

1. Submit native-script or English typed text.
2. Inspect original text and English draft.
3. Correct draft data.
4. Confirm through the existing confirmation endpoint.
5. Verify registration with `GET /complaints` or its detailed endpoint.

Mention that reminders/escalations are only locally queued until a scheduler/delivery integration is added, and that 24/48-hour thresholds are configurable.

## Hard constraints

1. Do not change or bypass existing `POST /complaints`, `GET /complaints`, draft confirmation, or follow-up behavior.
2. Back up data before any migration; avoid destructive edits to `complaints.db`.
3. No new packages, no new models, no driver/CUDA changes, and no real outbound messages/calls.
4. No automatic registration from unverified translation or transcription.
5. Do not send resident complaint data to cloud APIs.
6. Prefer a small, maintainable adapter and minimal API changes; no large new agent framework.
7. Don't modify tests or expected data just to make them pass.
8. If existing code is incompatible with this plan, stop and explain the smallest safe adjustment rather than forcing an implementation.

## Deliverables

- Small multilingual typed-text intake feature integrated with Phase 3 drafts.
- Reusable local translation adapter with clear unsupported-input behavior.
- Deterministic mocked tests and results.
- README usage instructions and known limitations.
- Summary of changed files, migrations (if any), tests, and exact steps to test manually in Swagger.

## Suggested Codex instruction

> Read `SARE_CODEX_PHASE4_MULTILINGUAL_INTAKE.md`. Inspect the code first and propose a minimal integration plan. Then implement **typed input only**, reusing Phase 3 drafts and confirmation. Keep all other production behavior unchanged, add offline tests, and report exact Swagger steps. Do not implement voice yet.
