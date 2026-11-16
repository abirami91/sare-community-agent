# SARE Community Agent — Complaint Workflow

This project provides a local FastAPI + SQLite workflow. Local translation and
speech adapters are review-only; it does not place calls, send messages, or
make outbound network requests.

## Existing API compatibility

The original endpoints remain available without a request-shape change:

- `POST /complaints` immediately creates a legacy `OPEN` complaint.
- `GET /complaints` returns the original five fields.

New clients should use the explicit-confirmation workflow below. The legacy
route is retained only so existing integrations do not break; it cannot provide
the new resident-confirmation guarantee.

## Draft, review, confirm

Run locally (the project virtual environment already contains the dependencies):

```bash
cd /home/abirami/Desktop/sare-community-agent
./.venv/bin/uvicorn app.main:app --reload
```

Create a draft. `description` is the English text the resident is asked to
review. `source_text` and `source_language` are optional text metadata; do not
store voice recordings by default.

```bash
curl -sS -X POST http://127.0.0.1:8000/complaint-drafts \
  -H 'content-type: application/json' \
  -d '{"block":"A Block","category":"WATER","issue":"NO_WATER", "description":"There is no water supply in A Block.", "owner":"MAINTENANCE_TEAM", "source_text":"No water in A block", "source_language":"en"}'
```

The returned `draft_id` is only a draft and has `confirmation_required: true`.
It may be reviewed with `GET /complaint-drafts/{draft_id}` or corrected with a
full `PUT /complaint-drafts/{draft_id}` request. It creates no row in
`complaints`.

Only this explicit request registers it (replace `1` with the returned ID):

```bash
curl -sS -X POST http://127.0.0.1:8000/complaint-drafts/1/confirm \
  -H 'content-type: application/json' -d '{"confirmed":true}'
```

The response contains the stable `complaint_id`, `OPEN` status, block/location,
category, issue, owner, and UTC `created_at`/`updated_at` timestamps. A false
or omitted confirmation is rejected. Confirming an already-confirmed draft is
rejected, preventing duplicate registration.

## Status model

The deliberately small state model is:

```text
OPEN -> ACKNOWLEDGED -> IN_PROGRESS -> RESOLVED
                  \-> RESOLVED
RESOLVED or CLOSED -> OPEN  (reopened)
```

`OPEN` may also move directly to `IN_PROGRESS`, `RESOLVED`, or `CLOSED` for a
simple operational hand-off. `ACKNOWLEDGED`, `IN_PROGRESS`, and `RESOLVED`
record their corresponding first lifecycle timestamps; a reopen records
`reopened_at`. Status is factual workflow state, not a promise of maintenance.

```bash
curl -sS -X PATCH http://127.0.0.1:8000/complaints/1 \
  -H 'content-type: application/json' \
  -d '{"status":"ACKNOWLEDGED","owner":"Plumbing Team"}'
curl -sS -X PATCH http://127.0.0.1:8000/complaints/1 \
  -H 'content-type: application/json' -d '{"status":"IN_PROGRESS"}'
curl -sS -X PATCH http://127.0.0.1:8000/complaints/1 \
  -H 'content-type: application/json' -d '{"status":"RESOLVED"}'
```

For an immediate danger, the calling UI should set `urgent: true`; the API then
refuses normal draft queuing and directs the resident to immediate human or
emergency assistance. It does not infer emergencies from wording and it does
not autonomously triage them.

## Overdue checks and local event queue

The timers both begin at `created_at`, when the resident explicitly confirms
the draft. The defaults are configurable with environment variables:

- `SARE_ACK_REMINDER_HOURS=24`: an unacknowledged non-terminal complaint is
  `REMINDER_DUE` at or after this age.
- `SARE_ESCALATION_HOURS=48`: any unresolved/non-closed complaint is
  `ESCALATION_DUE` at or after this age, including acknowledged or in-progress
  work.

Acknowledgment suppresses only the reminder; it does not postpone escalation.
`RESOLVED` and `CLOSED` are never overdue. Records without a known timezone-aware
`created_at` (including pre-migration rows) are safely ignored.

The default check is read-only:

```bash
curl -sS -X POST http://127.0.0.1:8000/complaints/overdue-check
```

To intentionally write a reviewable local queue record—still without sending
anything—use:

```bash
curl -sS -X POST 'http://127.0.0.1:8000/complaints/overdue-check?record_events=true'
curl -sS http://127.0.0.1:8000/notification-events
```

The `notification_events` uniqueness rule permits one event per complaint and
event type. Repeating a check does not create duplicate queue entries. A future
notification provider must be separately configured, consented to, and consume
this queue under an explicit delivery policy; none is implemented here.

## Bilingual local notification content

Outgoing notifications currently have a modular **English + Tamil** template
policy. This does not limit complaint intake: typed and voice intake remain
independent of outgoing language, and future outgoing languages can be added as
templates without changing intake language support.

When a Phase 3 draft is explicitly confirmed, the local queue records one
`COMPLAINT_REGISTERED` bilingual snapshot. Actual status transitions queue
`STATUS_ACKNOWLEDGED`, `STATUS_IN_PROGRESS`, or `STATUS_RESOLVED` snapshots.
Overdue checks use the existing `REMINDER_DUE` and `ESCALATION_DUE` event types
when `record_events=true`. The two timing rules and their acknowledgment/
resolution behavior are unchanged.

Each new queue record stores `recipient`, `english_message`, `tamil_message`,
and `delivery_state: "PENDING_NOT_SENT"`. It is content for local review only:
it does not mean an SMS, email, call, or in-app message was sent. Templates
mention pending local queue status explicitly. Escalations are addressed to a
maintenance manager; reminders are addressed to the maintenance team.

Content is snapshotted at enqueue time, rather than generated only when a queue
is read. This makes an event auditable against the complaint state that created
it, even if the complaint is later edited or resolved. The trade-off is that a
future template revision does not rewrite existing queued content. Old queue
rows remain valid and may have null message fields because no snapshot existed
before this phase.

Use this read-only preview endpoint before enqueueing anything (replace `4`
with any existing complaint ID; `4` is only a convenient development example):

```bash
curl -sS 'http://127.0.0.1:8000/complaints/4/notification-preview?event_type=COMPLAINT_REGISTERED'
curl -sS 'http://127.0.0.1:8000/complaints/4/notification-preview?event_type=ESCALATION_DUE'
```

The preview never writes a queue row, marks delivery, or sends content. Its
response includes `english`, `tamil`, `recipient`, and
`delivery_state: "PENDING_NOT_SENT"`. Inspect recorded local snapshots with:

```bash
curl -sS http://127.0.0.1:8000/notification-events
```

Templates safely render block/category/issue/status as plain display text;
they do not evaluate user-provided values. The canonical English codes remain
in SQLite. The formatter uses fixed, reviewed Tamil display labels for known
categories (`LIFT`, `WATER`, `ELECTRICAL`, `STREETLIGHT`), issues
(`LIFT_NOT_WORKING`, `NO_WATER`, `LIGHT_OUT`), and statuses (`OPEN`,
`ACKNOWLEDGED`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`). Unknown values are shown
only with the Tamil label `ஆங்கில பதிவு:` (English record); they are not
guessed at or translated. Free-form English descriptions are not copied into a
Tamil notification as if resident-verified Tamil.

For example, a lift registration preview includes the same complaint ID in
both variants while keeping the delivery claim truthful:

```json
{
  "english": "Your complaint has been registered. Complaint #4. Block: B Block. Category: LIFT. Issue: LIFT_NOT_WORKING. Status: OPEN. This notification is pending locally and has not been sent.",
  "tamil": "உங்கள் புகார் பதிவு செய்யப்பட்டுள்ளது. புகார் எண் 4. பிளாக்: B Block. வகை: லிஃப்ட். பிரச்சினை: லிஃப்ட் செயல்படவில்லை. தற்போதைய நிலை: திறந்துள்ளது. இந்த அறிவிப்பு உள்ளூர் வரிசையில் நிலுவையில் உள்ளது; இன்னும் அனுப்பப்படவில்லை.",
  "recipient": "resident",
  "delivery_state": "PENDING_NOT_SENT"
}
```

This is an outgoing-language display policy only. It does not change or limit
multilingual typed/voice intake, original-text preservation, translation, or
resident confirmation.

Phase 7's worker below is an explicitly invoked one-shot command; it is not an
implicit sender or installed scheduler. Phase 8's resident page below remains
local and review-first; it does not expose staff controls or delivery actions.

## SQLite migration and backup

On startup, `init_db()` only adds nullable columns to the existing `complaints`
table and creates `complaint_drafts` and `notification_events` if absent. Phase
4 additionally adds nullable typed-intake metadata columns to
`complaint_drafts`; Phase 6 adds nullable content/recipient/delivery-state
columns to `notification_events`. It does not drop, recreate, or update legacy
complaint rows. Before a production upgrade, take a normal SQLite backup while
the service is stopped:

```bash
cp complaints.db complaints.db.pre-phase6.bak
```

Phases 7 and 8 do not add or migrate any database column or table. The worker
uses the existing unique `(complaint_id, event_type)` queue key, and the web
page uses the existing draft and complaint routes. No backup or modification of
existing complaint rows is required for those phases.

## Typed multilingual intake

`POST /complaint-intake/typed` is the typed-input entry point. It creates a
draft only; it never calls the confirmation or legacy-registration endpoints.
Residents must supply `block`, `category`, and `issue` themselves. Translation
does not extract or infer those fields, duration, priority, or location.

Supported selected languages are lowercase `english`, `tamil`, `hindi`,
`malayalam`, `telugu`, and `kannada`. Native-script Kannada is routed through
the existing local IndicTrans2 `kan_Knda` mapping and still requires resident
review; tests stub this adapter and do not claim model-quality validation.
`other` is an explicit manual-English fallback, not an automatic language
claim. `input_style` is one of `native_script`, `romanized`, or `code_mixed`.

English is used directly, without loading or calling a translator:

```bash
curl -sS -X POST http://127.0.0.1:8000/complaint-intake/typed \
  -H 'content-type: application/json' \
  -d '{
    "text":"There is no water in A Block.",
    "language":"english",
    "input_style":"native_script",
    "block":"A Block",
    "category":"WATER",
    "issue":"NO_WATER",
    "owner":"MAINTENANCE_TEAM"
  }'
```

A native-script Indic-language request uses the local model only when needed:

```json
{
  "text": "ஏ பிளாக்கில் தண்ணீர் வரவில்லை.",
  "language": "tamil",
  "input_style": "native_script",
  "block": "A Block",
  "category": "WATER",
  "issue": "NO_WATER",
  "owner": "MAINTENANCE_TEAM"
}
```

Its successful response is a normal Phase 3 draft plus intake fields, for
example:

```json
{
  "draft_id": 1,
  "source_text": "ஏ பிளாக்கில் தண்ணீர் வரவில்லை.",
  "source_language": "tamil",
  "original_text": "ஏ பிளாக்கில் தண்ணீர் வரவில்லை.",
  "description": "Water is not available in A Block.",
  "english_draft": "Water is not available in A Block.",
  "input_style": "native_script",
  "translation_status": "TRANSLATED_LOCAL_INDIC_TRANS2",
  "translation_provider": "local_indictrans2",
  "translation_error": null,
  "confirmation_required": true,
  "intake_status": "DRAFT_READY_FOR_RESIDENT_REVIEW"
}
```

The process-local adapter loads IndicTrans2 lazily, reuses it for later
native-script requests, and uses `local_files_only=True`; complaint text is not
sent to a cloud API. If loading or translation fails, the endpoint returns
`TRANSLATION_FAILED`, `draft_id: null`, the original text/language, and a
`translation_error`. No complaint is registered and no draft is confirmed.

Romanized and code-mixed input is deliberately **not** sent to IndicTrans2 as
though it were native script. Without a manual English description, the exact
same endpoint returns:

```json
{
  "intake_status": "NEEDS_MANUAL_ENGLISH_REVIEW",
  "needs_manual_english_review": true,
  "draft_id": null,
  "original_text": "A block la thanni illa",
  "source_language": "tamil",
  "input_style": "romanized",
  "english_draft": null,
  "translation_status": "NEEDS_MANUAL_ENGLISH_REVIEW",
  "confirmation_required": false
}
```

Resubmit with the resident's manually corrected English text to create an
editable draft:

```json
{
  "text": "A block la thanni illa",
  "language": "tamil",
  "input_style": "romanized",
  "block": "A Block",
  "category": "WATER",
  "issue": "NO_WATER",
  "owner": "MAINTENANCE_TEAM",
  "manual_english_description": "There is no water in A Block."
}
```

This produces `MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_INPUT_STYLE`, not a
verified translation. The resident must still review and explicitly confirm it.

### Swagger walkthrough

1. Start the service and open `http://127.0.0.1:8000/docs`.
2. Use `POST /complaint-intake/typed` with English text or native-script text;
   copy its `draft_id`. For Romanized/code-mixed input, add
   `manual_english_description` after receiving the correction state.
3. Use `GET /complaint-drafts/{draft_id}` to inspect `original_text`,
   `english_draft`, language, and translation status.
4. If needed, use the existing `PUT /complaint-drafts/{draft_id}` with the full
   editable draft body (`block`, `category`, `issue`, `description`, `owner`,
   and optional source text/language).
5. Only after resident review, use existing
   `POST /complaint-drafts/{draft_id}/confirm` with `{"confirmed": true}`.
6. Verify the registered item with `GET /complaints` or
   `GET /complaints/{complaint_id}`.

## Voice intake: transcript preview, then typed review

`POST /complaint-intake/voice` transcribes one local audio request and returns
an **unaltered** transcript preview. It does not create a draft, call typed
intake, register a complaint, retain audio, or infer complaint fields from the
speech. The resident must edit/review the transcript and explicitly submit it
to the existing `POST /complaint-intake/typed` endpoint.

This endpoint intentionally uses a raw binary request body and query metadata,
not multipart form-data. That keeps the existing dependency set unchanged
(`python-multipart` is not installed). Swagger displays the supported binary
request body and query fields.

Supported `Content-Type` values are `audio/wav`, `audio/x-wav`, `audio/mpeg`,
`audio/mp4`, `audio/ogg`, `audio/webm`, and `audio/flac`. The defaults are a
10 MiB upload limit and 300-second duration limit, configurable with
`SARE_MAX_VOICE_BYTES` and `SARE_MAX_VOICE_SECONDS`. `SARE_STT_MODEL` chooses
the default local model (`base` unless set to `small`); the endpoint’s `model`
query value can be `base` or `small`. Faster-Whisper loads lazily with CPU/int8
and `local_files_only=True`, so a missing local model gives a clear error rather
than downloading anything.

Example preview request:

```bash
curl -sS -X POST \
  'http://127.0.0.1:8000/complaint-intake/voice?block=B%20Block&category=LIFT&issue=LIFT_NOT_WORKING&owner=MAINTENANCE_TEAM&language=english&input_style=native_script&model=base' \
  -H 'Content-Type: audio/wav' \
  --data-binary @resident-complaint.wav
```

The preview response has this shape; `transcript` is exactly the model output,
including any errors, spacing, or missing words:

```json
{
  "voice_intake_status": "TRANSCRIPT_READY_FOR_RESIDENT_REVIEW",
  "transcript": " The lift in B Block has not been working for three days. ",
  "detected_language": "en",
  "language_probability": 0.98,
  "duration_seconds": 3.0,
  "model": "base",
  "transcript_accuracy_not_verified": true,
  "audio_retained": false,
  "resident_metadata": {
    "block": "B Block",
    "category": "LIFT",
    "issue": "LIFT_NOT_WORKING",
    "owner": "MAINTENANCE_TEAM",
    "urgent": false,
    "language": "english",
    "input_style": "native_script"
  }
}
```

For Tanglish, Romanized, or code-mixed speech, set `input_style=romanized` or
`input_style=code_mixed`. Do not treat Whisper’s detected language or language
probability as transcript accuracy. In particular, the tested `Sare_voice.wav`
Tanglish clip has Base/Small errors around critical words such as negation; it
was not run or modified by this workflow.

After the resident corrects the transcript, submit its edited text through
typed intake. This English review path is the acceptance-case hand-off:

```bash
curl -sS -X POST http://127.0.0.1:8000/complaint-intake/typed \
  -H 'content-type: application/json' \
  -d '{
    "text":"The lift in B Block has not been working for three days.",
    "language":"english",
    "input_style":"native_script",
    "block":"B Block",
    "category":"LIFT",
    "issue":"LIFT_NOT_WORKING",
    "owner":"MAINTENANCE_TEAM"
  }'
```

For a reviewed Tamil/Hindi/Malayalam/Telugu/Kannada native-script transcript,
select that language and `native_script` in typed intake; Phase 4 performs local
IndicTrans2 translation and creates a reviewable draft. For a reviewed
Romanized/code-mixed transcript, select its source language and input style,
then supply `manual_english_description` as described above. The transcript is
stored as draft `source_text` only when typed intake succeeds; raw audio is
never retained. In all cases, use
`POST /complaint-drafts/{draft_id}/confirm` with `{"confirmed": true}` after
review to register the complaint.

### Voice Swagger walkthrough

1. Start the service and open `http://127.0.0.1:8000/docs`.
2. Open `POST /complaint-intake/voice`; fill `block`, `category`, `issue`,
   optional `owner`, selected `language`/`input_style` when known, and `model`.
   Provide a supported raw audio body and execute.
3. Treat `transcript` as an unverified preview. Correct it; do not infer facts
   from `detected_language` or `language_probability`.
4. Use `POST /complaint-intake/typed` with the reviewed transcript and the same
   resident-supplied metadata. Inspect/correct the returned draft with
   `GET`/`PUT /complaint-drafts/{draft_id}`.
5. Use the existing confirmation endpoint, then verify via `GET /complaints`.

Audio validation/decode problems return 422; unavailable local STT or an empty
transcript returns 503. Declared urgent danger returns 409 before transcription
and must be handled by immediate human/emergency assistance. Reminders and
escalations remain local queue records only; their 24/48-hour thresholds are
unchanged and configurable.

## Phase 7: explicit queue-only follow-up worker

The worker is deliberately a one-shot command. It evaluates only registered
complaint rows (unconfirmed drafts live in a different table), uses the same
UTC `created_at` timers and lifecycle rules as `POST /complaints/overdue-check`,
and writes no data by default:

```bash
cd /home/abirami/Desktop/sare-community-agent
./.venv/bin/python -m app.followup_worker --once
```

The JSON output lists reminder/escalation candidates with `would_enqueue: true`
and `event_recorded: false`. It does not create an event, change a complaint,
or contact anyone. To explicitly create pending local queue events only:

```bash
./.venv/bin/python -m app.followup_worker --once --enqueue
```

`--enqueue` uses the existing database uniqueness rule, so a repeated or
concurrent invocation can create at most one queue event per complaint/event
type. Every event remains `PENDING_NOT_SENT`; queueing is not delivery. The
existing behavior is retained: acknowledgment suppresses the 24-hour reminder,
not the 48-hour unresolved escalation; resolved and closed records are skipped.

An operator may later schedule the explicit `--once --enqueue` command with a
separately reviewed cron entry or systemd timer. This repository does not
install, enable, or run a scheduler.

## Phase 8: local resident interface

Start the API and open `http://127.0.0.1:8000/` for the mobile-friendly local
resident page. It has no login or privacy/identity layer, so do not expose it
outside a trusted local development environment.

```bash
cd /home/abirami/Desktop/sare-community-agent
./.venv/bin/uvicorn app.main:app --reload
```

The page supports typed text and a prerecorded audio upload; microphone capture
is not implemented. Its fields map directly to the real API:

1. Select language/input style and enter the resident-supplied block, category,
   issue, owner, and text. For Romanized, code-mixed, or `other` input, enter a
   resident-reviewed English description.
2. For audio, choose **Transcribe audio for review**. The raw local transcript
   is placed in an editable text area; it is not drafted, translated, or
   registered until the resident explicitly chooses **Create review draft**.
3. Review original text beside the editable English draft, correct all required
   fields, and optionally save the draft. Saving is not registration.
4. Choose **Confirm complaint**. The page calls only
   `POST /complaint-drafts/{draft_id}/confirm` and then shows the real ID and
   current status. It never calls legacy `POST /complaints`.
5. Use **Track a complaint** to make the existing read-only
   `GET /complaints/{complaint_id}` request. The page exposes no staff status,
   queue, or escalation controls.

Use fake data for a local walkthrough. To avoid even opening the development
database, run a separate process with a temporary SQLite path:

```bash
cd /home/abirami/Desktop/sare-community-agent
SARE_DB_PATH=/tmp/sare-phase8-demo.db ./.venv/bin/uvicorn app.main:app --port 8001
```

Then browse to `http://127.0.0.1:8001/`, select **English / Native script**,
and enter this fictitious example: block `Demo Block`, category `LIFT`, issue
`LIFT_NOT_WORKING`, and text `Demo: the lift in Demo Block is not working.`
Create the review draft, make any correction, and explicitly confirm it. Copy
the returned ID into **Track a complaint**. The resulting notification record,
if present, is local `PENDING_NOT_SENT` content only.

The language selector is extensible and includes English, Tamil, Hindi,
Malayalam, Telugu, Kannada, and `other` manual review. Outgoing notifications
remain English + Tamil only; that policy does not limit resident input.

Known limits: local models can be unavailable; translation is always editable;
Faster-Whisper output is unverified and has known Tanglish/code-mixed errors;
Romanized/code-mixed and unsupported-language input requires manual English;
there is no microphone capture, authentication, delivery provider, or live
notification sending.

## Tests

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ./.venv/bin/python -m pytest \
  tests/test_followup_worker.py tests/test_resident_ui.py tests/test_notifications.py \
  tests/test_voice_intake.py tests/test_multilingual_intake.py \
  tests/test_complaint_workflow.py -q
```
