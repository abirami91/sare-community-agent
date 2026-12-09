# SARE local chatbot

Run `./start_sare.sh` and open http://127.0.0.1:8000. For testing from a phone on the same trusted network, run `./start_sare.sh --lan` and open `http://<computer-LAN-IP>:8000` on the phone. LAN traffic uses HTTP; use a trusted network. Browsers generally require HTTPS or localhost for microphone access, so phone testing over HTTP may be text-only.

Choose a language, report an issue, answer any follow-up, review and confirm. Save both the complaint ID and private access code for tracking. A new conversation or server restart discards unfinished in-memory sessions; confirmed records and tracking codes survive restarts. Google Cloud Speech-to-Text V2 with Chirp 3 is used for voice. Audio transcription is unverified; edit it before sending.

Operator APIs are disabled unless `SARE_ADMIN_KEY` is set; supply it in the `X-SARE-Admin-Key` header. Keep this key private. The browser workflow does not need it. The following historical documentation describes older interfaces and APIs; the chatbot and startup instructions above take precedence.

# SARE Community Agent — Complaint Workflow

This project provides a FastAPI + SQLite review-first workflow. Speech
recognition uses Google Cloud Speech-to-Text V2. Text translation is prepared through a safe Google
Cloud Translation Advanced v3 adapter, which defaults to non-networked mock
mode so development and tests do not create billable requests.

## Existing API compatibility

The original endpoints remain available without a request-shape change:

- `POST /complaints` immediately creates a legacy `OPEN` complaint.
- `GET /complaints` returns the original five fields.

New clients should use the explicit-confirmation workflow below. The legacy
route is retained only so existing integrations do not break; it cannot provide
the new resident-confirmation guarantee.

## Simplified resident intake

The resident page at `/` is the default, translation-free path: choose **Speak**
or **Type**, choose Tamil, Malayalam, Hindi, Telugu, Kannada, or English, and
provide one complaint. The service makes conservative deterministic suggestions
for category, location, and explicitly mentioned duration. It asks one short
question at a time only when category or location is missing or ambiguous.

Residents edit the original-language complaint and suggested details before
selecting **Confirm and register**. This flow never calls Google Cloud
Translation. The confirmed description and source text remain the reviewed
original text with its selected source language.

The additive resident endpoints are:

- `POST /resident-intake/text` returns suggestions without saving a complaint.
- `POST /resident-intake/voice?language=tamil` returns a transcript and
  suggestions without retaining audio.
- `POST /resident-intake/review` creates an unregistered draft once category
  and location are confirmed.
- `PUT /resident-intake/drafts/{draft_id}` saves resident-language corrections.
- `POST /complaint-drafts/{draft_id}/confirm` remains the only registration
  action.

SQLite migration is automatic and additive: nullable intake mode, description
language, reported duration, and extraction status fields are added to drafts
and complaints; historical records and model files are untouched.

Voice uses Google Cloud Speech-to-Text V2 with Chirp 3. The server validates audio, enforces the configured daily duration limit and processes audio in memory. Typed intake and tracking work without speech credentials.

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
`malayalam`, `telugu`, and `kannada`. Native-script Indian-language input is
mapped centrally to Google standard NMT codes (`ta`, `hi`, `ml`, `te`, `kn`)
and still requires resident review. English is used directly without a cloud
translation call.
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

A native-script Indic-language request uses Google standard NMT only when that
provider is explicitly enabled:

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
  "translation_status": "TRANSLATED_GOOGLE_CLOUD_NMT",
  "translation_provider": "google_cloud_translation_v3",
  "translation_error": null,
  "confirmation_required": true,
  "intake_status": "DRAFT_READY_FOR_RESIDENT_REVIEW"
}
```

The default is `SARE_TRANSLATION_MODE=mock`, which sends no text to Google and
requires a resident-reviewed English description. To enable live translation,
set `SARE_TRANSLATION_MODE=google` and configure
`SARE_GOOGLE_TRANSLATION_PROJECT_ID` in the deployment environment (for this
deployment: `banded-athlete-457106-u6`). The application uses ADC; never put
credential JSON, keys, or tokens in this repository or environment files that
are committed.

Live requests use Cloud Translation Advanced v3, `text/plain`,
`locations/global`, and standard `general/nmt`; they do not translate audio or
use language detection. A persistent SQLite cache avoids repeated calls for
identical source text/language/model combinations. Cache hits do not use new
quota. `SARE_GOOGLE_TRANSLATION_DAILY_CHARACTER_LIMIT` defaults to `5000` and
cannot exceed the currently configured Cloud daily quota;
`SARE_GOOGLE_TRANSLATION_MONTHLY_CHARACTER_LIMIT` defaults to `400000`.
Both must be positive integers and the monthly limit must be at least the daily
limit. Reservations are retained after provider failures, because an attempted
request may already have been counted by Google. Google usage resets on Pacific
time; the local daily counter uses that same boundary.

If mock mode, configuration, quota, authentication, or provider translation
fails, the endpoint returns no draft unless the resident supplies an English
description. It preserves the original text and never registers a complaint.

Romanized and code-mixed input is deliberately **not** sent to automatic
translation as though it were verified native script. Without a manual English description, the exact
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

## Voice intake

Google Cloud Speech-to-Text V2 with Chirp 3 transcribes the selected language; the transcript remains editable and is not translated or registered automatically. Configure the environment before starting the server:

```bash
export SARE_GOOGLE_STT_PROJECT_ID="your-google-cloud-project-id"
export SARE_GOOGLE_STT_LOCATION=us
export SARE_GOOGLE_STT_MODEL=chirp_3
export SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT=1800
./start_sare.sh
```

Use existing Application Default Credentials with Speech-to-Text V2 enabled and appropriate project permissions. Never put credentials in source control. The server reads environment variables; `.env.example` is a template and is not loaded automatically. The default quota is 1,800 seconds per Pacific day, reserved before each request even on provider failure. The maximum recording length is 30 seconds. Audio is processed in memory and is not saved by the application; Google receives the recording after the resident accepts the browser notice. Missing settings or provider failures affect voice only. Supported languages are English, Tamil, Hindi, Malayalam, Telugu and Kannada. The selected language is sent to Google as its India locale. Review the transcript before sending it.

For iPhone microphone access, Safari requires a secure context. Plain LAN HTTP is generally text-only; configure trusted local HTTPS as described below or use localhost on the computer.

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

## Tests

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 ./.venv/bin/python -m pytest \
  tests/test_followup_worker.py tests/test_resident_ui.py tests/test_notifications.py \
  tests/test_voice_intake.py tests/test_multilingual_intake.py \
  tests/test_complaint_workflow.py -q
```

## iPhone voice testing over trusted LAN HTTPS

Safari requires HTTPS for the microphone on a LAN address. One option is a short-lived local CA and server certificate. On the SARE computer, set `SARE_LAN_IP` to that computer's actual IPv4 address. Keep both private key files private; transfer only `ca.crt` to the iPhone. Use this CA only for a trusted test network.

```bash
export SARE_LAN_IP=192.168.1.20  # replace with the SARE computer's LAN IPv4
mkdir -p /tmp/sare-local-tls
chmod 700 /tmp/sare-local-tls
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 7 \
  -keyout /tmp/sare-local-tls/ca.key -out /tmp/sare-local-tls/ca.crt \
  -subj '/CN=SARE local test CA' -addext 'basicConstraints=critical,CA:TRUE' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign'
openssl req -newkey rsa:2048 -nodes -sha256 \
  -keyout /tmp/sare-local-tls/server.key -out /tmp/sare-local-tls/server.csr \
  -subj '/CN=SARE local test'
printf 'subjectAltName=IP:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$SARE_LAN_IP" > /tmp/sare-local-tls/server.ext
openssl x509 -req -sha256 -days 7 -in /tmp/sare-local-tls/server.csr \
  -CA /tmp/sare-local-tls/ca.crt -CAkey /tmp/sare-local-tls/ca.key -CAcreateserial \
  -out /tmp/sare-local-tls/server.crt -extfile /tmp/sare-local-tls/server.ext
export SARE_TLS_CERTFILE=/tmp/sare-local-tls/server.crt
export SARE_TLS_KEYFILE=/tmp/sare-local-tls/server.key
export SARE_GOOGLE_STT_PROJECT_ID="your-google-cloud-project-id"
export SARE_GOOGLE_STT_LOCATION=us
export SARE_GOOGLE_STT_MODEL=chirp_3
export SARE_GOOGLE_STT_DAILY_SECONDS_LIMIT=1800
./start_sare.sh --lan
```

Transfer `/tmp/sare-local-tls/ca.crt` to the iPhone through a trusted channel, install its profile in Settings, and enable full trust for the certificate under Settings → General → About → Certificate Trust Settings. On the same network, open `https://<SARE_LAN_IP>:8000` in Safari, select the language, tap the microphone, accept the cloud notice and microphone permission, then tap Stop. Review and correct the transcript before sending and confirming. The certificate expires in seven days; remove the test CA from the phone when finished. This setup has not been verified on a physical iPhone.

The resident chat uses conservative deterministic extraction. Optional experimental extraction remains separate from the resident chat.

## Resident demonstration and iPhone acceptance

Tamil is the initial resident language. The language selector is saved locally in the browser; it can be changed without discarding the active draft. Six languages are available. Voice uses the selected language explicitly with Chirp 3; no language detection or silent switching is used. Code-mixed speech and text are accepted, but recognition and deterministic extraction can be wrong. Check the original words and all suggested details before confirming. The Edit action allows typing a correction or recording again; the first voice transcript is preserved separately. A new conversation clears the current browser interaction. Tracking is started explicitly from the welcome screen using the private code.

For the demo use `export SARE_MAINTENANCE_LANGUAGE=tamil` before starting `./start_sare.sh`. Registration creates a durable mock telephone job; a completed mock job does not mean a real person was called. Emergency-related complaints are isolated from routine telephone notification. See [TELEPHONE_DEMO.md](TELEPHONE_DEMO.md) for role mappings, inspection commands, and the separately guarded one-call Twilio test. The app never enables real calls automatically.

On an iPhone, use the trusted HTTPS setup above and then:

1. Open the HTTPS address in Safari. Select Tamil, reload, and verify Tamil remains selected.
2. Type `B block la thanni 3 naala varla`, send, and verify water, B Block and three days appear on one review card. Select Edit, correct the text, and check the new review; nothing is registered before Confirm.
3. Start a new conversation. Send `Thanni varla`, provide B Block when asked, and verify the review. Repeat with `A block ah B block ah therila, lift vela pannala` and choose the location when asked.
4. Allow microphone and cloud transcription, record a complaint, stop and inspect the transcript and details. Use Edit to correct or re-record if needed. Confirm once; save the complaint ID and private tracking code. Verify the mock job locally using TELEPHONE_DEMO.md.
5. Start a new conversation, select tracking, and enter the ID and private code. Start another conversation and verify a new complaint works normally. Check SOS separately.
6. Deny microphone permission or disconnect the network, verify an error appears, restore access and retry. Change language during a draft and verify the draft remains.

Physical iPhone and live cloud speech behavior require a controlled manual test; the offline tests do not establish recognition accuracy.

## Maintenance notification portal

The maintenance portal is at `/maintenance`. New routine complaints confirmed after the database migration create one in-app notification in the same SQLite transaction as the complaint and the existing mock telephone job. Existing complaints are not backfilled. Emergency-screened drafts do not create routine notifications. Telephone jobs still use the mock provider; the portal does not place calls.

Each user has exactly one server-configured role. No accounts or passwords are built in. Create demonstration users in the server's shell using the interactive helper below; it asks for usernames, exact role names and passwords without displaying the passwords. Add as many users as needed, then enter a blank username. This command stores only salted password hashes and roles in the current shell environment, not plaintext passwords. Use strong, unique passwords and a trusted private shell.

```bash
cd /home/abirami/Desktop/sare-community-agent
export SARE_MAINTENANCE_USERS_JSON="$(.venv/bin/python -m app.maintenance_credentials)"
test -n "$SARE_MAINTENANCE_USERS_JSON" || { echo 'No maintenance users configured' >&2; return 1 2>/dev/null || exit 1; }
export SARE_MAINTENANCE_LANGUAGE=tamil
./start_sare.sh
```

When prompted, enter for example username `water` and role `Water maintenance`, then a unique password of at least 12 characters. Add `lift` with `Lift technician`, `electric` with `Electrician`, `cleaning` with `Housekeeping`, and `plumbing` with `Plumber`, as required. A separate account can be assigned `Community administrator` only for complaints routed to that role; it does not provide an association administration dashboard. The helper also lists additional supported and configured custom role names. Do not copy the resulting JSON, hashes or passwords into this repository, screenshots, logs or chat. Configuration is read by the running server; restart it from the shell containing the same variables when changing accounts. To revoke access, remove or change the user configuration and restart. Ordinary sessions expire after eight hours and are lost on restart. Optional remembered sessions require HTTPS and default to seven days; only a hash of the session token is stored server-side. Login attempts are limited per source address in each process; this is a demonstration mechanism, not a production identity system.

Install the existing requirements before starting. The `websockets` package is needed by Uvicorn to serve WebSockets; no broker or cloud service is used. On the same computer, open `http://127.0.0.1:8000/maintenance` or `http://localhost:8000/maintenance` and sign in. HTTP login is accepted only for localhost; a remote device must use HTTPS. The browser receives a same-site, HTTP-only session cookie, with `Secure` enabled on HTTPS. The server chooses the role from the authenticated account and checks it on every notification and acknowledgement request. Do not expose this demo directly to the public internet.

### Local and Tailscale demonstration

1. Start the server with the credentials and Tamil language configuration above. Open the local maintenance portal and sign in as the relevant role. Keep the page open and check that its connection status says connected.
2. In another browser tab, open the resident page at `/`. Submit and explicitly confirm a routine complaint such as `B block la thanni 3 naala varla`. The water user should see one new notification with the complaint ID, category, location, duration and Tamil message. Other roles should not see it.
3. Tap **Listen** on the complaint card. When cloud audio is enabled, the cached recording plays; if the phone asks for another tap, use the displayed player. The control changes to Pause and Listen again. If audio is unavailable, choose device voice or open the message text. Device voice uses Tamil only when a Tamil voice is available.
4. Tap **Acknowledge**. The item leaves New and appears in Acknowledged for the assigned role; the New count changes. Acknowledgement is recorded separately and does not resolve the complaint. Disconnect or close the portal before creating another complaint, then reconnect to verify the pending item returns.
5. For an iPhone over Tailscale, connect the computer and phone to the same tailnet. Inspect `tailscale serve status` first. If it is safe to configure Serve for this app, run `tailscale serve --bg 8000` on the server and run `tailscale serve status` again. On the phone, open the reported **HTTPS** address with `/maintenance` appended. Sign in, then create a new complaint from the resident page on the same HTTPS origin. Confirm that the assigned role sees it, test playback and acknowledgement, and sign in as another role to check isolation. Do not enable Funnel. Serve configuration changes affect the device's existing configuration; coordinate with its operator before changing it.

Notifications are persisted before socket delivery. `QUEUED` means no socket send has been recorded, `SENT_TO_SOCKET` means a server send was attempted successfully, and `ACKNOWLEDGED` means an authorized user explicitly acknowledged it. A socket send does **not** prove a person received, read or listened to the message. Pending rows are loaded on each connection and the browser deduplicates by notification ID. The server polls SQLite about once per second for each connected session; it does not use a broker. Ordinary sessions and active WebSocket connections are process-local, so run one Uvicorn process; multi-worker deployments require shared session and delivery coordination that is not implemented. Synchronous password verification and SQLite operations also make this suitable only for a small controlled demo. Notifications and remembered sessions remain durable across a restart.

Focused offline checks:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q \
  tests/test_maintenance_portal.py tests/test_telephone_jobs.py tests/test_manual_resident_flow.py
```

Physical device playback and Tailscale behavior should be checked on the actual demonstration devices. Safari may have no Tamil voice installed, in which case text remains available. Cloud speech synthesis is optional and disabled by default; routine message text does not use AI or translation services.

## Maintenance audio with Google Cloud Text-to-Speech

Maintenance audio is disabled by default. When explicitly enabled, a new routine notification queues an audio job in the same transaction as the notification; the background worker generates audio after commit. Registration and WebSocket delivery do not wait for synthesis. The generated MP3 is stored as a BLOB in the same SQLite database and reused. An authorized user can tap **Listen** on an older pending notification, including complaint #24, to queue that one notification on demand. No bulk backfill occurs. The page shows preparation and failure states, retains the message, and offers **Use device voice** as a fallback. If iPhone Safari blocks playback after preparation, tap the visible audio control to play it; replay uses the saved MP3.

Install the updated requirements in the existing environment before starting the server:

```bash
cd /home/abirami/Desktop/sare-community-agent
.venv/bin/python -m pip install -r requirements.txt
```

The settings below are shell environment variables; `.env.example` is a template and is not automatically loaded by `start_sare.sh`:

```bash
export SARE_TTS_ENABLED=false
export SARE_TTS_MODE=mock
export SARE_TTS_DAILY_CHAR_LIMIT=5000
export SARE_TTS_MONTHLY_CHAR_LIMIT=100000
export SARE_TTS_TAMIL_VOICE=ta-IN-Standard-A
export SARE_TTS_SPEAKING_RATE=0.95
```

For an **offline mock test**, use a separate test database and enable mock mode. The mock returns a short silent MP3 and performs no network request. Do not use the demonstration database for this mock test: a cached mock MP3 is kept and is not automatically replaced by a live one.

```bash
export SARE_DB_PATH=/tmp/sare-tts-demo.db
export SARE_TTS_ENABLED=true
export SARE_TTS_MODE=mock
export SARE_MAINTENANCE_LANGUAGE=tamil
export SARE_MAINTENANCE_USERS_JSON="$(.venv/bin/python -m app.maintenance_credentials)"
test -n "$SARE_MAINTENANCE_USERS_JSON" || { echo 'No maintenance users configured' >&2; return 1 2>/dev/null || exit 1; }
./start_sare.sh
```

Open `http://127.0.0.1:8000/maintenance`, sign in as the matching role, register and confirm a routine complaint, and tap **Listen**. The silent recording is identified as mock audio. Use another terminal with the same `SARE_DB_PATH` to inspect state and reserved usage without displaying notification text:

```bash
.venv/bin/python -c "from app import database; c=database._connect(); print([dict(r) for r in c.execute('SELECT notification_id,state,provider,error_code FROM maintenance_audio ORDER BY notification_id DESC LIMIT 10')]); print([dict(r) for r in c.execute('SELECT * FROM tts_usage_daily ORDER BY usage_date DESC LIMIT 10')]); c.close()"
```

If the earlier mock commands were run in this same shell, reset the database selection first: run `unset SARE_DB_PATH` if the existing demonstration uses the default `complaints.db`, or set `SARE_DB_PATH` to the existing demonstration database path. Restart the server after changing it.

For the controlled **live demonstration**, use the existing demonstration database and existing Application Default Credentials in the server's environment. The account must have Text-to-Speech API access and an appropriate billing project; the adapter uses ADC rather than accepting credentials in the browser. Confirm billing and project settings before enabling. Live mode can incur charges: once enabled, every *new* routine notification queues one live synthesis, even if nobody taps Listen. Configure maintenance users as described in the previous section, then start the server with:

```bash
# Use the same SARE_DB_PATH as the existing demonstration, or leave it unset
# if the application has been using its default database.
export SARE_TTS_ENABLED=true
export SARE_TTS_MODE=live
export SARE_TTS_DAILY_CHAR_LIMIT=5000
export SARE_TTS_MONTHLY_CHAR_LIMIT=100000
export SARE_TTS_TAMIL_VOICE=ta-IN-Standard-A
export SARE_TTS_SPEAKING_RATE=0.95
export SARE_MAINTENANCE_LANGUAGE=tamil
./start_sare.sh
```

On the Tailscale iPhone portal, sign in as Water maintenance, find pending complaint #24 and tap **Listen**. The first request queues its stored Tamil notification text if audio is missing; wait for audio preparation and use the audio control if needed. Tap Listen or play again to replay the cached MP3. Verify other roles cannot access that notification's audio. For new complaints, the worker prepares audio automatically. Use the same private HTTPS/Tailscale setup described above; do not enable Funnel.

Only the deterministic maintenance message is sent to Google: no resident recordings, tracking codes, free-form descriptions, or credentials are included in that request. Tamil uses `ta-IN-Standard-A` by default, MP3 and speaking rate 0.95. English notifications use `en-IN-Standard-A`. The Google request has a 15-second deadline and provider retries are disabled. The UI never exposes credentials or audio to a different role.

Daily and monthly character limits are reserved atomically before a provider call, using Pacific calendar dates. Both mock and live jobs consume the local counters so that the quota mechanism can be tested offline. These are local application limits, not a view of other applications' Google Cloud usage or a guarantee of total billing. Reservations remain counted after errors or timeouts. If a quota is exhausted, no provider request is made; tapping Listen later explicitly rechecks the quota. Provider errors, timeouts and jobs interrupted after claiming are terminal and are not retried automatically, because the provider outcome may be uncertain. A process restart marks interrupted jobs `UNKNOWN_OUTCOME`; inspect the local state and provider records before any operator-directed recovery. A cached MP3 remains available if generation is later disabled. SQLite backups include the generated audio, so protect and retain them accordingly.

Use a single server process, as for the maintenance portal. Changing mode does not rewrite existing cached audio; an unsent job created under another mode is processed only after an authorized user explicitly requests it in the current mode. Settings are checked before a job is claimed; disabling TTS cannot cancel a provider request already in progress. This integration was tested offline with mock providers and has not been used here to make a live synthesis request.

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q \
  tests/test_maintenance_tts.py tests/test_maintenance_portal.py tests/test_telephone_jobs.py
```

### Team sign-in and remembered devices

The association creates the shared team accounts using the credential helper above; workers do not register or need email addresses. Distribute each team name and password privately. Shared accounts provide team-level acknowledgement records, not individual worker identification. The maintenance portal does not grant access to an association dashboard or administration controls. Keep any association administrator credentials separate from these team credentials.

The **Remember this device** option is unchecked by default. It requires HTTPS and issues a Secure, HttpOnly, SameSite=Strict cookie. The browser stores neither passwords nor session tokens in local storage. A hash of the token and its expiry are kept in SQLite, so a remembered session survives server restart. Without Remember, the browser session is limited to eight hours and ends on server restart. The remembered duration defaults to seven days and can be configured from one to 30 days before starting the server:

```bash
export SARE_MAINTENANCE_REMEMBER_DAYS=7
./start_sare.sh
```

Sign out on a device to revoke its remembered session. To revoke every remembered device for one team immediately, set the same `SARE_DB_PATH` as the running server and run the following locally, replacing the example team name. This removes remembered sessions only; restart the server to terminate ordinary in-memory sessions as well.

```bash
export SARE_REVOKE_TEAM=water
.venv/bin/python -c "import os; from app import database; c=database._connect(); c.execute('DELETE FROM maintenance_remembered_sessions WHERE username=?', (os.environ['SARE_REVOKE_TEAM'],)); c.commit(); c.close()"
```

To revoke a compromised team account, rotate or remove it from `SARE_MAINTENANCE_USERS_JSON` and restart the server with the updated configuration. The server checks the current role and password-hash fingerprint for every session request; a changed account invalidates its remembered sessions. As with other shared accounts, anyone with the team password can sign in as that team, so use Remember only on devices controlled by the association.

For an iPhone demonstration, open the existing private Tailscale HTTPS address followed by `/maintenance`, select Tamil or English, and sign in using a team account. Optionally select Remember, close and reopen Safari, and confirm the team remains signed in. Under **New**, tap the large Listen button on an assigned complaint, pause and resume, then acknowledge it. Confirm the count decreases and the card appears under **Acknowledged**, where it can be replayed. Acknowledged does not mean resolved. Sign out and confirm that reopening the page requires sign-in. Test without a network connection and after reconnecting to verify the connection indicator and pending list recover. The earlier physical iPhone test verified the existing audio path; this redesigned interface and remembered-session flow still need device acceptance testing.

## Association administration and complaint lifecycle

The association portal is at `/admin`. It has its own administrator accounts and cookie; maintenance team accounts do not grant administrator access. The existing `SARE_ADMIN_KEY`-protected operator endpoints remain separate. No password is built in. Create an association administrator in the server's private shell, independently of maintenance users:

```bash
cd /home/abirami/Desktop/sare-community-agent
export SARE_ASSOCIATION_ADMIN_USERS_JSON="$(.venv/bin/python -m app.admin_credentials)"
test -n "$SARE_ASSOCIATION_ADMIN_USERS_JSON" || { echo 'No administrator configured' >&2; return 1 2>/dev/null || exit 1; }
# Keep your existing maintenance, speech and TTS settings in this shell.
./start_sare.sh
```

The helper prompts for a username and a password of at least 12 characters and outputs only a salted hash configuration. Do not copy the JSON or password into source control, logs or chat. For multiple administrators, provide a JSON object mapping usernames to objects with `password_hash` values generated by the helper. Restart the server with updated configuration to revoke an administrator. Administrator sessions expire after eight hours, are not remembered, and are lost on restart. The portal requires HTTPS except on localhost; use the existing private Tailscale HTTPS setup, not Funnel.

SQLite migration is additive: it adds `routine_notification_blocked` and `work_completed_at` to complaints and creates `complaint_status_history`. It does not rewrite or delete existing complaint rows. New registrations record the actual registration and routine assignment events in the same transaction. Existing records keep their stored timestamps and statuses; no historical events or timestamps are invented. The dashboard displays an existing `OPEN` complaint as Assigned when a routine notification and assignment exist, Registered otherwise. An existing notification's actual acknowledgement can display the complaint as Acknowledged, without creating a retrospective history event. Older complaints without recorded history show an empty history. For safety, older complaints with no routine notification and unknown screening provenance cannot be assigned through this portal; investigate them outside the routine workflow.

The supported workflow is Registered → Assigned → Acknowledged → In progress → Resolved → Closed. A maintenance team acknowledges its own notification, starts work and reports work completed; the complaint remains In progress until an association administrator confirms resolution, then the administrator can close it. Work completion is not itself resolution. Each new transition records the account, team where applicable, and timestamp. The original SQLite `OPEN` representation is retained for new registrations for compatibility, while resident tracking displays the logical lifecycle status. The protected legacy status API follows the same validation rules. Notification delivery state and mock telephone outcomes are separate from complaint status.

An administrator can reassign an unresolved routine complaint to a supported team. This atomically changes the assigned role and the existing notification's role, resets its acknowledgement and work progress for the new team, and records the reassignment. The previous team's subsequent access and updates are rejected. When reassigning an older acknowledged notification, its recorded acknowledgement time and user are retained in the history before the notification is reset. The same notification and cached audio are reused; no duplicate notification or real call is created. A pending mock telephone job's role is updated; completed mock outcomes are retained as history. Emergency-screened complaints are not routed into routine maintenance, even when their text was later edited.

### Demonstration

1. Start the server with both the existing maintenance configuration and the separate administrator configuration above. Open `http://127.0.0.1:8000/admin` locally, or `/admin` on the existing private Tailscale HTTPS origin. Sign in as the association administrator.
2. In the resident page, confirm a new routine complaint. Refresh the dashboard and verify the actual totals, category, block and new table row. Search or filter it, open Details and inspect its registration and assignment history.
3. Sign in to `/maintenance` as the assigned team. Acknowledge the complaint, open Acknowledged, select **Start work**, then **Work completed**. Check resident tracking with the complaint's private ID and access code: it should show In progress.
4. Return to the administrator's complaint details, refresh, select **Confirm resolution**, then **Close complaint**. Verify the dashboard and resident tracking show Closed. The administrator confirmation is separate from the team's completion report.
5. For another unresolved complaint, use **Assign team** to reassign it. Verify the new team receives the existing notification and the previous team can no longer update or access its audio. Try an emergency-screened complaint and verify reassignment is refused. No real telephone call is made.

Focused offline checks:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 SARE_TTS_ENABLED=false SARE_GEMINI_EXTRACTION_ENABLED=false \
  .venv/bin/python -m pytest -q tests/test_admin_lifecycle.py tests/test_maintenance_portal.py \
  tests/test_maintenance_tts.py tests/test_telephone_jobs.py tests/test_manual_resident_flow.py
```

This remains a single-process demonstration. The new administrator interface and lifecycle actions require physical device acceptance testing. Google speech and TTS integrations are unchanged; no live cloud request is needed for the offline tests.

## Unified local application

The home page at `http://127.0.0.1:8000/` links to complaint registration, private tracking, and the common staff login. Residents do not need an account. Google Speech is optional and requires separate private configuration; text intake works without it. Audio is sent to Google only after the resident agrees. The transcript is presented for review before the complaint is sent for registration.

In the shell used to start the application, create private staff configurations interactively (choose different usernames). The commands print prompts to the terminal and place the generated password hashes in environment variables; they do not put plaintext passwords in command history:

```bash
export SARE_ASSOCIATION_ADMIN_USERS_JSON="$(./.venv/bin/python -m app.admin_credentials)"
export SARE_MAINTENANCE_USERS_JSON="$(./.venv/bin/python -m app.maintenance_credentials)"
./start_sare.sh
```

Choose `All maintenance teams` for the shared demonstration worker, or a specific listed team for a restricted worker. Configure and store the resulting environment variables securely; they are not automatically loaded from `.env`. A new process needs the variables configured again. Both staff accounts use `/staff`; the server selects the appropriate dashboard. For a local test, submit and confirm a resident complaint, save its ID and private code, sign in as administrator to assign its team, then sign in as the shared worker to acknowledge, start and resolve it with a comment. Return home and track it using the ID and code. Older team-scoped accounts retain their restrictions.

Run automated tests with `./run_tests.sh -q`. The runner removes inherited ROS Python paths and uses a temporary SQLite database. Tests block live external client construction and IP network connections; in restricted execution sandboxes that block local asyncio socket pairs, run the tests outside that sandbox. The application remains a local prototype: protect and back up the SQLite file, and do not expose it publicly without addressing the limitations in `ARCHITECTURE_REVIEW.md`.

To prepare a fresh isolated test environment, run `python3 -m venv .venv` and `./.venv/bin/python -m pip install -r requirements-dev.txt`; the JavaScript harnesses also need Node.js. Do not copy ROS packages or secrets into the virtual environment.

### Voice diagnostics and live verification

Speech diagnostics report an allowlisted browser MIME type, upload size, decoded container and codec, duration, sample rate, channel count, approximate first-five-second and full-recording levels, a first-five-second low-signal indicator, requested language code, and Google result/alternative counts. They do not include transcript text, audio bytes, credentials or arbitrary provider messages. Low signal is a rough recording-level indication, not proof that no one spoke. Audio is held in memory during the request and is not written to a temporary file. The daily speech reservation is still made once before a provider call; failed and empty responses retain the reservation.

For a real-device check, use a trusted HTTPS origin and configured Google Speech credentials. With the resident's permission, record a short known phrase in the selected language on both iPhone Safari and Chrome, and separately try a quiet and a normal-volume recording. Check that the transcript can be edited before registration and that the server logs show expected container/codec, rate, channel count, signal and response counts without the words or audio. Do not copy private audio or transcript text into logs or issue reports. An empty Google response can result from silence, low signal, microphone permissions, language mismatch, or recognition quality; the diagnostic fields narrow the possibilities but do not by themselves prove a cause. Tests use synthetic audio and fake Google responses, not live devices or the cloud.
