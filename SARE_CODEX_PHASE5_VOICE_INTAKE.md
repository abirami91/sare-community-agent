# SARE Community Agent — Phase 5: Voice Complaint Intake

## Goal
Add a minimal, local-first **voice → transcript → English draft → resident review/confirmation → registered complaint** workflow, reusing Phases 3 and 4. Do **not** create a parallel complaint-registration system.

## Existing context
- Python 3.12 virtual environment (`.venv`), FastAPI and SQLite.
- Phase 3 draft, update, explicit confirmation, complaint lifecycle, and 24h/48h follow-up queue.
- Phase 4 `POST /complaint-intake/typed` and lazy local IndicTrans2 translation adapter (`app/translation.py`).
- Faster-Whisper 1.2.1 with PyAV 16.0.1; CPU/int8 Base and Small models tested via `evaluations/test_speech.py`.
- Existing STT test `Sare_voice.wav` is Tanglish. On this clip Base and Small both misrecognized critical words, particularly negation. Never silently treat STT as verified truth.
- The FastAPI `TestClient` hangs in the Codex sandbox but runs normally in a standard Linux terminal. Do not change working dependencies or production code simply to bypass sandbox hangs.

## First: inspect the code
Read `app/main.py`, `app/database.py`, `app/translation.py`, `app/followup.py`, `evaluations/test_speech.py`, existing tests, and README. Determine exact draft, typed-intake, confirmation, and update schemas. Respect existing naming and conventions. Summarize a minimal implementation plan before editing.

## Implementation requirements

1. Add a dedicated FastAPI voice-intake endpoint (e.g. `POST /complaint-intake/voice`) accepting an audio upload and *explicit* resident-provided complaint metadata needed by the current schema (block, category, issue, owner, urgent, language if known). Avoid changing existing typed or legacy API contracts.
2. Use existing Faster-Whisper locally (CPU, int8), with `base` as a configurable default and optional `small`; lazy-load/cache model objects; do not load STT models when importing `app.main`.
3. Apply bounded file-size/type/duration checks, reject empty/invalid audio with clear errors; use a temporary file if decoding needs one and clean it up on success or failure. Don't retain raw audio by default. Document supported formats and realistic limits.
4. Return the **unaltered STT transcript** to the resident for review. Do not silently repair missing/garbled words, translate hallucinated text, or infer negation, durations, locations or urgency from unreliable STT.
5. Route a **reviewed/corrected transcript** through the same Phase 4 language handling and Phase 3 draft creation path. If the API design uses a two-step voice flow, prefer (a) transcribe/preview and (b) explicit submit of edited transcript to the existing typed-intake route. A transcription alone must never register a complaint.
6. Native-script Tamil/Hindi/Malayalam/Telugu can use existing IndicTrans2 translation; English bypasses it. Romanized/code-mixed speech (e.g. Tanglish) must receive an explicit manual English review/correction path, not forced native-script translation. If the model produces Tamil script with code-mixed terms, show it to the resident and let them correct it.
7. Preserve original resident input/transcript, translated English draft and translation provenance where supported; do not invent reference text or misrepresent model confidence as transcription accuracy.
8. Keep explicit resident confirmation (`POST /complaint-drafts/{draft_id}/confirm`) mandatory before creating a registered complaint. Preserve all existing follow-up and notification logic.
9. Handle model-load, audio-decode, empty-transcription and translation failures safely with actionable responses; never create an incomplete complaint due to an error.
10. No cloud STT APIs, outgoing network calls, notifications, real calls, dependency upgrades, CUDA/graphics changes, or new models unless necessary and approved first. Do not change database schema unless essential; back up and migrate additively if needed.

## Testing
- Add **offline unit tests** using mocked STT, mocked translation and temporary dummy audio; no downloads or real inference in automated tests.
- Test successful English speech preview, multilingual/native-script route, Romanized/code-mixed manual-review requirement, empty/corrupt/oversized audio, STT failure, translation failure, no complaint before confirmation, and no regression to typed and legacy endpoints.
- Run focused tests under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` using `.venv/bin/python` and report results. The full suite may need to be run in the user's normal terminal owing to the known Codex sandbox portal issue.
- Confirm importing the FastAPI app does **not** load Faster-Whisper or Transformers.

## Deliverables
- Minimal application code and tests, README with exact Swagger/curl steps and JSON schemas.
- Show a human review path from transcript to confirmed English draft.
- Report changed files, test results, limitations, and any manual steps required.
- **Do not automatically run inference against `Sare_voice.wav`** unless the user explicitly requests it; keep the test file untouched.

## Acceptance scenario
Resident speaks: `Bblock la lift moonu naala work aala`.
STT may produce an imperfect Tamil transcript. System presents that raw transcript for editing, then the resident approves an accurate English description, e.g. `The lift in B Block has not been working for three days.` A draft is created, and a complaint is registered **only after explicit confirmation**. Follow-up remains as implemented in Phase 3.
