# SARE Community Agent — Codex Evaluation Task

## Project context

I'm developing a multilingual **SARE Community Complaint Agent** using Python 3.12, FastAPI, SQLite, Ollama, AI4Bharat IndicTrans2, and Faster-Whisper.

Project directory:

```text
/home/abirami/Desktop/sare-community-agent
```

The application is intended to receive residential-community complaints in **Tamil, Hindi, Malayalam, Telugu, and English**, including native-script, Romanized/code-mixed, and spoken input. Accuracy and faithful preservation of complaint details matter more than generating fluent-sounding text.

## Goal

Improve the existing evaluation framework so we can systematically measure the reliability of multilingual speech recognition and complaint extraction. **Focus on evaluation tooling; do not build or modify the production agent workflow in this task.**

## Task 1 — Inspect the existing project

1. Review the code under `app/`, `evaluations/`, and `tests/`.
2. Understand the existing complaint schema, extraction pipeline, evaluation scripts, location validation, and speech-recognition experiment.
3. Identify reusable functionality and existing tests before modifying files.
4. Do not unnecessarily refactor working components.

## Task 2 — Build a repeatable speech-to-text benchmark

Extend `evaluations/test_speech.py` so that it:

- Accepts a model name and audio path through command-line arguments.
- Supports multilingual Faster-Whisper `base` and `small` using CPU with `int8` quantization.
- Reports the detected language, language probability, transcript, and inference time.
- Optionally saves machine-readable results as JSON.
- Reuses downloaded/cached models where possible.
- Handles missing audio files and decoding errors with useful messages.
- Preserves the raw transcript; don't silently rewrite misrecognized words.

Example commands:

```bash
source .venv/bin/activate
python -m evaluations.test_speech --model base --audio Sare_voice.wav
python -m evaluations.test_speech --model small --audio Sare_voice.wav
```

**Compatibility note:** An earlier run encountered `TypeError: open() got an unexpected keyword argument 'metadata_errors'` with `faster-whisper==1.2.1` and `av==19.0.1`. Speech transcription subsequently ran after testing an earlier PyAV version. Inspect the currently installed environment before considering dependency changes; do not upgrade packages indiscriminately.

## Task 3 — Add evaluation capabilities

Design a small, extensible evaluation dataset format supporting:

- Language: Tamil, Hindi, Malayalam, Telugu, and English.
- Input type: native-script text, Romanized/code-mixed text, or voice.
- Audio-file reference where applicable.
- Human-verified reference transcript for voice inputs.
- Expected complaint location/block, issue, and duration.
- Model outputs and evaluation results.

Implement deterministic checks for **critical complaint-field preservation**. Distinguish **correct**, **incorrect**, **missing**, and **not evaluated/unknown** fields rather than giving an unexplained single score.

Important evaluation considerations:

- Language detection does not establish transcription accuracy.
- An accurate-looking paraphrase must not hide a changed block or duration.
- Avoid penalizing harmless orthographic variations without a clear normalization policy.
- Do not assume duration labels such as `EXACT` and `RELATIVE` are interchangeable; retain the project's existing schema and flag ambiguous expectations for review.
- Keep speech-recognition evaluation separate from downstream extraction evaluation so error sources can be identified.
- Do not fabricate reference transcripts or ground truth. If the spoken content of `Sare_voice.wav` is unverified, label it as needing human transcription.

## Task 4 — Tests and documentation

- Write `pytest` tests using mocked STT/model outputs; tests must not require model downloads or network access.
- Include tests for missing files, result serialization, and correct/incorrect/missing critical fields.
- Add a concise README explaining benchmark commands, dataset format, and interpretation of results.
- Run relevant existing and new tests, reporting exactly which passed or failed.
- Document limitations, including code-mixed speech and uncertain transcription.

## Engineering constraints

1. Work within the existing project structure and Python 3.12 virtual environment.
2. Prefer minimal dependencies and free/open-source tooling.
3. Do **not** modify NVIDIA drivers or CUDA.
4. Do **not** install additional models beyond the requested Whisper `base` and `small` models.
5. Do **not** change the SQLite database schema, complaint API, or production complaint workflow.
6. Do **not** invent expected answers or reference transcripts. Use clearly labeled placeholders when ground truth is unavailable.
7. Do **not** automatically submit complaints based on uncertain model outputs.
8. Preserve original user input for comparison, while avoiding unnecessary copying of resident audio or sensitive content into evaluation artifacts.
9. Do **not** change evaluation expectations simply to make tests pass.
10. Explain necessary compatibility or dependency changes before applying them.
11. Keep changes small and reviewable. Do not overwrite existing code without inspecting it.

## Deliverables

- Updated reusable speech benchmark script.
- Small example dataset or schema, clearly separating verified examples from placeholders.
- Deterministic critical-field evaluation helpers.
- Unit tests that run without downloading AI models.
- Short benchmark README and example commands.
- Concise summary of changed files, test results, limitations, and recommended next experiment.

## Working approach

1. Inspect the repository and summarize the proposed changes.
2. Implement incrementally, modifying the fewest files needed.
3. Run focused tests, then applicable existing tests.
4. Report results honestly; do not claim an unrun model benchmark passed.
5. Leave production APIs, persistence, and routing behavior unchanged.
