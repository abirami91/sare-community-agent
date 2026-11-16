# SARE Community Agent — Codex Task: Phase 2 Multilingual Speech Evaluation

## Background

Project: `/home/abirami/Desktop/sare-community-agent`

The SARE Community Agent is a local-first residential complaint system designed to support **Tamil, Hindi, Malayalam, Telugu, and English**. Residents may type native-script text, type Romanized/code-mixed text, or submit spoken complaints. The system must preserve critical details (block/location, issue, duration), use validation, and obtain resident confirmation before submission.

### Current state (already implemented)

- FastAPI + SQLite complaint endpoints and existing tests.
- Local Qwen extraction experiments and AI4Bharat IndicTrans2 native-script translation tests.
- Faster-Whisper CPU/int8 speech experiment; `Sare_voice.wav` exists in the project root.
- Speech benchmark CLI: `python -m evaluations.test_speech --model base --audio Sare_voice.wav --output evaluations/base_result.json` (and `--model small`).
- Reusable critical-field evaluation and multilingual dataset example in `evaluations/`.
- Codex reported **27 focused evaluation tests passed**.
- The three complaint API tests **passed in the normal Linux terminal** (`3 passed in 0.46s`). They had previously hung **only in Codex's sandbox**, where a minimal AnyIO blocking portal also hung. Do **not** change production code, dependency versions, or the test client to address this sandbox-specific issue.
- For pytest execution, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` avoids an unrelated Hydra plugin autoload problem.

## Objective

**Produce a trustworthy, repeatable comparison of Whisper Base versus Whisper Small on the same verified recordings, then prepare the evaluation workflow to expand across five languages.** Focus on data quality and measurement, not additional agent features.

## Tasks

### 1. Inspect before editing

Read the existing `evaluations/test_speech.py`, `evaluations/README.md`, `evaluations/field_evaluation.py`, `evaluations/evaluation_dataset.example.json`, relevant tests, and existing CLI options. Avoid duplicate code or broad refactoring.

### 2. Verify the benchmark CLI and output schema

- Confirm `--model`, `--audio`, and `--output` behave as documented.
- Check that each result preserves the unmodified transcript, detected language, probability, processing time, model ID, and input audio path.
- Ensure failures (missing audio, decoding errors, model-loading errors) are reported clearly.
- Do not download or run any new model unless the user explicitly permits it. Cached models may be used when the user authorizes a transcription run.

### 3. Create a comparison utility

Implement the smallest practical script or function that compares **saved Base and Small benchmark JSON results** for the same recording. It should:

- Detect/report if the files refer to different source recordings.
- Present transcripts side-by-side (or clearly separated), detected languages, and inference times.
- Include an optional manually supplied reference transcript.
- **Never invent ground truth**: if no verified reference is available, report `NOT_EVALUATED` for accuracy rather than declaring a winner.
- If a verified reference is provided, report transparent text similarity or WER/CER metrics with clearly documented normalization. Distinguish these from the critical-field preservation evaluation; lexical differences alone do not determine whether a complaint is correct.
- Do not use LLM judgment as a substitute for verified reference data.

### 4. Prepare human-ground-truth workflow

- Add concise documentation explaining how the user can transcribe `Sare_voice.wav` **from what was actually spoken**, identify the language(s), and record expected block, issue, and duration.
- Provide a small *blank or explicitly illustrative* annotation template for consented recordings in Tamil, Hindi, Malayalam, Telugu, and English, including Romanized/code-mixed cases.
- Mark ambiguous audio for human review. Do not infer spoken words from earlier chat examples or model output.
- Include privacy guidance: use consented clips, avoid committing private resident audio or identifying data to public Git repositories, and provide a retention/deletion policy before any pilot.

### 5. Tests and validation

- Add offline, deterministic tests for the comparison utility, missing ground truth, mismatched audio paths, malformed files, and any new normalization rules.
- Mock any model execution; unit tests must not require model downloads, live inference, or internet access.
- Run focused evaluation tests within a bounded time and report results accurately.
- Do not interpret timeouts from Codex's sandbox as failures of the production API. If API tests must be checked, provide commands for the user to run outside the sandbox.

## Constraints

1. Keep all work scoped to `evaluations/`, relevant test files, and evaluation documentation.
2. Do not change `app/`, SQLite schema, the complaint API, or production complaint submission behavior.
3. Do not alter NVIDIA/CUDA drivers, PyAV/Faster-Whisper versions, or other dependencies without explicit approval.
4. Preserve the original input, original STT transcript, and all model results for auditability.
5. Do not silently change expected labels to make tests pass.
6. A resident must review and confirm critical complaint details before submission; this phase must not automate submission.
7. Make changes incrementally and keep the existing working benchmark usable.

## Suggested commands (only after verifying actual CLI supports them)

```bash
cd ~/Desktop/sare-community-agent
source .venv/bin/activate
python -m evaluations.test_speech --help
```

When the user has approved local inference and the models are available:

```bash
python -m evaluations.test_speech --model base --audio Sare_voice.wav --output evaluations/base_result.json
python -m evaluations.test_speech --model small --audio Sare_voice.wav --output evaluations/small_result.json
```

Run focused unit tests without incompatible auto-loaded plugins:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q tests/test_speech_benchmark.py tests/test_field_evaluation.py
```

## Deliverables

- A small JSON-result comparison utility with offline tests.
- Clear instructions for collecting a verified reference transcript and annotating critical fields.
- Updated `evaluations/README.md` with example comparison commands.
- A concise report containing files changed, commands run, passing/failing tests, any skipped live inference, and known limitations.

**Stop and ask before** changing production code, installing new models/packages, or using personally identifiable resident recordings.
