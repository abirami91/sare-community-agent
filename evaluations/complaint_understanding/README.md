# Offline complaint-understanding evaluation

Run from the repository root with `.venv/bin/python -m evaluations.complaint_understanding.runner`. By default this reads `golden_dataset.json`, runs the production `suggest_details` rules and the existing browser emergency detector through Node, and writes case-level JSON and CSV reports to `reports/`. This default deterministic mode uses no credentials, database, speech service or cloud API.

The 100 synthetic annotations are reviewable proposals, not a professionally validated reference standard. Development (80) and held-out (20) have disjoint text but contain related templates and vocabulary, so the held-out split is not an independent field population. Multiple issues are annotated with null category and category clarification because the current interface permits one category. `OTHER` means a specific issue outside the supported categories; null means the issue is missing or multiple categories need clarification. Missing duration is not a mandatory clarification in the existing workflow. Human review, independent examples and more varied negative and ambiguous emergencies are needed before drawing safety or deployment conclusions.

Category, location and duration accuracy are exact match, including correct nulls. Emergency precision and recall treat both suspected and ambiguous as alerts. Missing-field recall counts category/location expected to need clarification; exact clarification accuracy also penalizes unnecessary questions. False assumptions count non-null category/location/duration where the gold value is null; wrong non-null values are separately visible as errors. Timings measure only Python extraction on this machine, not browser detection, model calls or end-to-end latency.

`OfflineGeminiAdapter` defines an injected mock boundary and validates results using `ComplaintUnderstanding`; it has no live client, SDK dependency, credentials, database access, registration, calls or emergency override. It cannot verify whether a mock invented a non-null value: grounding and live integration need separate design and testing. The separate live adapter imports the Google Gen AI SDK only when explicitly invoked in live mode.

The browser uses tab-scoped session storage for recovery for up to 24 hours and does not save tracking codes. Anyone with access to that browser tab can read the recovered complaint and session token; avoid shared devices. Server sessions remain process-local and cannot survive a server restart or worker change. Recovery does not guarantee unsent text survives browser storage eviction or every iOS termination.

## Gemini evaluation (isolated)

The Gemini adapter is not connected to the resident application. Default mode is `mock`. Set the variables in `.env.example` in the shell; the app does not read that file automatically. Live mode requires `SARE_LLM_MODE=live`, project ID, location, model, and both `SARE_LLM_INPUT_PRICE_PER_MILLION_USD` and `SARE_LLM_OUTPUT_PRICE_PER_MILLION_USD`. Uses ADC with the explicit Cloud project and location; no API key. The `google-genai` SDK is used only when the live adapter is invoked. Missing configuration never affects application startup.

Suggested first run, **only after authorizing live evaluation** and verifying project, region and current prices:

```sh
SARE_LLM_MODE=live SARE_LLM_PROJECT_ID=YOUR_PROJECT_ID SARE_LLM_LOCATION=global SARE_LLM_MODEL=gemini-3.5-flash-lite SARE_LLM_INPUT_PRICE_PER_MILLION_USD=0.30 SARE_LLM_OUTPUT_PRICE_PER_MILLION_USD=2.50 .venv/bin/python -m evaluations.complaint_understanding.runner --backend live --allow-live --split development --limit 5 --output /tmp/sare-gemini-trial
```

The global standard pay-as-you-go list rates above are USD per million tokens, current on November 25, 2026, from [Google Cloud pricing](https://cloud.google.com/model-garden/pricing); validate them again before use, especially for non-global endpoints. Estimate uses uncached input and output plus thought tokens; it omits taxes, discounts, token counting charges if any, unknown metadata, other services and charges on failed requests. A budget alert, local request limits and estimates are not billing caps.

The [model page](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-5-flash-lite) lists global, `us`, `eu`, and `asia-south1` model availability, but lists standard PayGo for global, `us`, and `eu` only; availability and entitlements can change. The [lifecycle page](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/model-versions) lists the retirement of Gemini 2.5 Flash-Lite as October 20, 2026. [SDK documentation](https://googleapis.github.io/python-genai/genai.html) describes structured JSON and retry settings.

Each model evaluation reserves one request for count_tokens and a second for generate_content in a dedicated SQLite file, using UTC daily and monthly windows and `BEGIN IMMEDIATE`. Failures keep reservations, including timeouts with uncertain billing. A separate usage database is required for each project environment and must be shared by all processes that should share limits. Deleting or changing it resets local limits. Request limits do not control calls made outside this adapter. The token count includes the system instruction and generation schema as submitted to the count API; `max_output_tokens` is sent to the provider and response usage is checked. Timeout is per SDK request, so counting and generation may each take the configured time. Actual usage is persisted when returned even if validation fails; missing usage or provider failures produce unknown cost, not proof of zero charge. Automatic SDK retries are disabled.

`--backend deterministic`, `--backend mock` and `--backend live --allow-live` choose implementations; `--split` and `--limit` select examples. Mock mode is deterministic scaffolding, not a simulated LLM quality measurement. Gold labels are never sent to the model. Local emergency results remain separately reported and cannot be overridden by the model. Text is treated as untrusted; schema validation and location checks reduce risk but cannot guarantee resistance to prompt injection or prevent all invented categories, durations or locations. Do not use model emergency output for safety decisions. Raw synthetic cases appear in local reports; do not use real resident descriptions without separate privacy review.

## Duration scoring and multilingual development subset

Duration exact accuracy retains literal equality (including correct nulls); `duration_accuracy` remains its backward-compatible alias. Normalized accuracy additionally matches explicit standalone quantity and unit expressions, including supported written numbers and selected Tamil, Hindi, Malayalam, Telugu, Kannada and Romanized Tamil forms. The parser requires a complete recognized expression, preserves the original values in each case, and does not infer precise values from vague, relative, approximate, negated, compound or ambiguous phrases. Unsupported wording only matches when literally identical. Units are not converted across calendar units. Failed responses remain incorrect and all cases, including null expectations, are included in the denominator.

Re-score a saved report without loading a provider or making requests:

```sh
.venv/bin/python -m evaluations.complaint_understanding.runner --reevaluate /tmp/sare-gemini-trial/live.json --output /tmp/sare-gemini-trial
```

This writes `live-normalized.json` separately. The curated `development_multilingual_15.json` has 15 synthetic development cases: three Tamil, three Tamil-English code-mixed, two each Hindi, Malayalam, Telugu and Kannada, and one English negation case. Two new conversational cases cover ambiguous or missing locations and vague duration; their proposed annotations need human review. This is a targeted diagnostic subset, not a representative population, and no held-out examples were used for tuning. `--language` and `--case-id` can be repeated and combine as intersection filters; unknown IDs fail. The following command is for a future explicitly authorized live run, after setting the live project, region, model, prices and limits described above:

```sh
SARE_LLM_MODE=live .venv/bin/python -m evaluations.complaint_understanding.runner --backend live --allow-live --dataset evaluations/complaint_understanding/development_multilingual_15.json --split development --output /tmp/sare-gemini-multilingual-15
```

## V2 prompt and annotation review

`development_multilingual_15.json` now records DEV-101 duration as `சில நாட்களாக` and DEV-102 as `romba naala`; both describe vague elapsed time, not an absent duration. These are annotation corrections, not precise numeric estimates. The original report and its labels remain unchanged. When re-scoring an old report, `grounded_vague_duration_cases` and `unsubstantiated_assumption_cases` separately identify the two documented grounded phrases; the original null-based false-assumption metric remains for comparison. This narrowly defined check does not prove all other predictions are invented.

CU-017's broken fire alarm is annotated OTHER under the existing taxonomy, while ELECTRICAL is plausible and needs a human taxonomy decision. CU-057's active gas leak is annotated PLUMBING following the existing broad leak convention; OTHER is plausible because the text does not identify a pipe. Both labels are unchanged and need human review. Emergency risk is separate from category: gas leakage is an immediate safety concern, and a broken alarm requires safety attention even without active fire. These synthetic labels are not a safety validation set.
