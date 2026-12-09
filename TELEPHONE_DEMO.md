# Maintenance notification demo

This is a controlled demo, not a production or emergency dispatch system. Explicit resident confirmation is required for the resident chat. Confirming a routine draft atomically registers the complaint, records the demo assignment and inserts one SQLite telephone job. A background thread started with the FastAPI application processes pending jobs using **only the mock provider**. No actual maintenance call is made automatically. An emergency-related complaint is assigned a role for the record but does not get a routine telephone job. Local screening is conservative and imperfect; it is not a safety guarantee. SOS does not notify anyone automatically.

## Start locally and use the existing private iPhone connection

Install the existing dependencies if needed using `.venv/bin/python -m pip install -r requirements.txt` in an appropriately configured environment. Set the voice project and Application Default Credentials only if available; this is the existing speech integration and recordings are sent to Google when used. Leave Gemini disabled unless separately configured.

```bash
cd /home/abirami/Desktop/sare-community-agent
export SARE_GOOGLE_STT_PROJECT_ID='YOUR_EXISTING_GOOGLE_PROJECT_ID'
export SARE_GOOGLE_STT_LOCATION=us
export SARE_GOOGLE_STT_MODEL=chirp_3
export SARE_MAINTENANCE_LANGUAGE=tamil
./start_sare.sh
```

The server listens on `127.0.0.1:8000`. If the existing Tailscale HTTPS setup already serves this port, retain it. Otherwise, after checking `tailscale serve status` and ensuring its configuration is not in use by another application, configure private tailnet serving in a second terminal:

```bash
tailscale serve --bg 8000
tailscale serve status
```

Open the HTTPS address reported by `tailscale serve status` in Safari on an iPhone connected to the same tailnet. Allow microphone access. Tailscale Serve is tailnet-only; do not enable Funnel. Depending on tailnet configuration, an administrator may need to enable HTTPS. The command modifies the device's existing Serve configuration; do not run it blindly over an existing setup. [Tailscale Serve documentation](https://tailscale.com/docs/reference/tailscale-cli/serve)

On the iPhone:

1. Select Tamil, allow microphone and cloud transcription, speak the Tamil sample, and stop recording. No extra Send action should be necessary. Check the original text, category, block and duration before explicitly registering. Real speech recognition has not been live-tested here and can be wrong.
2. Start a new conversation and speak “A block ah B block ah nu sure illa. Lift 2 3 naala vela pannala.” If both blocks are recognized, the assistant should ask for the location. Say or type “B Block”, check that the original range is retained, then explicitly confirm.
3. Note the complaint ID and save the private tracking code. Check the mock job on the server as below. Try **Edit** before confirmation and verify the corrected description and details. A voice transcript is stored separately from the corrected description.

The automated extraction is conservative; romanized and code-mixed extraction and exact ASR output are not guaranteed. If the result is incorrect, edit it and recheck before confirming. Review and clarification sessions are process-local. Browser session storage can restore the in-progress view in the same tab, but server restart loses that session. A confirmed draft cannot register twice. If the confirmation response is lost, the complaint may exist while the one-time tracking code is unavailable; recovery across that failure is not implemented.

Inspect jobs locally without exposing an operator endpoint or displaying the spoken text:

```bash
.venv/bin/python -c "from app import database; c=database._connect(); [print(dict(r)) for r in c.execute('SELECT complaint_id, role, language, status, provider, failure_detail FROM telephone_jobs ORDER BY id DESC LIMIT 10')]; c.close()"
```

Use the same `SARE_DB_PATH` as the application if it was changed. The `provider` value is `mock`; `COMPLETED`, `NO_ANSWER` and `FAILED` are simulated and do not mean a real call was placed. `CALL_INITIATED` is written *before* handing the job to a provider, so after interruption it represents an uncertain result, not proof of an actual call. `UNKNOWN_OUTCOME` is also never retried automatically. Do not manually redial without reconciling the provider outcome. The administrative `GET /telephone-jobs` route is protected by the existing `SARE_ADMIN_KEY` middleware.

## Assignment and mock behavior

Defaults: WATER → Water maintenance; LIFT → Lift technician; ELECTRICAL → Electrician; PLUMBING → Plumber; CLEANLINESS/GARBAGE → Housekeeping; STREETLIGHT/STREET_LIGHT → Electrical maintenance; ROAD → Civil maintenance; SECURITY/OTHER/unknown → Community administrator. These are demo assignments, not SARE's verified operational assignments. Override category roles with a JSON object in `SARE_MAINTENANCE_ROLES_JSON`, for example `export SARE_MAINTENANCE_ROLES_JSON='{"WATER":"Water maintenance team"}'`. These values are role names, never telephone numbers. The global `SARE_MAINTENANCE_LANGUAGE` is `english` by default and can be `tamil`.

The message includes a category and recognized lettered block, and includes a numeric day duration only when it can be safely interpreted. It omits free-form complaint text and personal data. Other location and duration forms are omitted rather than guessed. Simulated default outcome is `completed`; set `SARE_MOCK_CALL_OUTCOME=no_answer` or `failed` before starting the application to exercise another result. No automatic retries occur.

A standalone offline mock test makes no request to a service:

```bash
.venv/bin/python -m app.call_test --outcome completed
.venv/bin/python -m app.call_test --outcome no_answer --language tamil
.venv/bin/python -m app.call_test --outcome failed
```

## Provider comparison and controlled live test

Twilio Programmable Voice is a practical candidate for one controlled demonstration: a single REST request can provide spoken TwiML, and a call ID can be used to inspect call status. No extra hardware is required. Twilio documents Indian mobile termination at **$0.0496/minute** on its published pricing page; this is an estimate, subject to billing increments, tax, caller-number costs and voice charges. English and Tamil use premium standard Google TTS voices, which may add charges. Verify current prices and eligibility before proceeding. Trial calls are limited to verified destinations. Twilio requires an eligible non-Indian caller ID for outbound calls to India; it does not support +91 outbound caller IDs. A connected/completed call may be voicemail and does not prove a person accepted the work. [Pricing](https://www.twilio.com/en-us/voice/pricing/in), [call API and status](https://www.twilio.com/docs/voice/api/call-resource), [Tamil voice options](https://www.twilio.com/docs/voice/twiml/say/text-speech), [India caller ID restrictions](https://help.twilio.com/articles/57566259695003), [trial restrictions](https://help.twilio.com/articles/360036052753).

An Indian cloud provider such as Exotel offers outbound APIs and status callbacks and may offer a more appropriate domestic route, but the applicable plan, prerecorded-message support, trial limits, and per-call rate for this exact use case need provider confirmation. Its published business plans show upfront plan pricing, so do not assume a cheaper one-call trial. [Exotel outbound callback](https://support.exotel.com/support/solutions/articles/34166-how-can-i-get-data-of-a-call-into-another-system-using-exotel-api-), [Exotel plans](https://exotel.com/pricing/business-phone-system/). SIP requires an additional SIP client/PBX and trunk configuration, adding setup without eliminating carrier charges. A phone or SIM gateway needs compatible hardware or phone automation, audio injection and carrier terms; call status and automation reliability must be verified for the specific device. Neither is implemented. [Twilio SIP trunk documentation](https://www.twilio.com/docs/sip-trunking)

Obtain the recipient's consent and confirm with the provider that this automated service notification and caller ID are permitted for the specific India route. TRAI's current rules and the correct treatment of the use case must be checked with the provider; consent in the command is an operator attestation, not a compliance determination. [TRAI sender guidance](https://trai.gov.in/advice-to-senders).

The live adapter is **only for this standalone test command**; it is not connected to automatic complaint jobs, has no webhook or polling reconciliation, and has not been live-tested. To prepare it:

1. Arrange a Twilio account and eligible international outbound caller ID without putting secrets in source files. Enable the account's required India voice permissions, and verify the destination if using a trial. Confirm costs, route and voice availability in the account. Obtain and record the test recipient's permission.
2. In a private shell, set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` (eligible non-Indian E.164 caller ID), and `SARE_TEST_RECIPIENT_ALLOWLIST` (the consenting Indian E.164 mobile number). Use your secret manager or shell prompts rather than committing values. The test only accepts an allowlisted `+91` mobile beginning with 6–9, which excludes short emergency numbers.
3. After the recipient has consented and you are ready for a billable call, set `SARE_LIVE_CALL_OPT_IN=YES`, then run exactly once, substituting the same recipient value:

```bash
.venv/bin/python -m app.call_test --live --consent --recipient "$SARE_TEST_RECIPIENT_ALLOWLIST" --language english
```

For this command use a single number in the allowlist. It sends at most one call request and has no automatic retry. An accepted request prints a provider call ID, not a final outcome. Check the ID in Twilio Console. A timeout or server error is `UNKNOWN_OUTCOME`; inspect the provider before any further attempt. The test does not write its outcome to the complaint job database. `--language tamil` uses the listed Tamil voice and may incur extra TTS cost. Never run this command without the explicit opt-in and consent.
