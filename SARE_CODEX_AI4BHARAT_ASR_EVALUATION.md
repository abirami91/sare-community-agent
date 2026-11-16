# SARE — AI4Bharat Tamil ASR evaluation (isolated experiment)

## Objective
Compare a practical AI4Bharat IndicConformer **Tamil** speech-to-text model with the existing Faster-Whisper `small` baseline, using the same locally stored recordings. We are evaluating whether the alternative preserves the actual complaint meaning, especially **not working**, location, and duration. Do **not** integrate or replace SARE's production transcription yet.

## Background
- Project: `~/Desktop/sare-community-agent` (Python 3.12 main `.venv`).
- Already have `evaluations/evaluate_speech_recordings.py`, `evaluations/README.md`, `test_audio/tamil.m4a`, `test_audio/tanglish.m4a`, `test_audio/english.m4a`, and Git-ignored `evaluation_output/`.
- Previous runs showed Faster-Whisper `small` can transcribe English well but often loses key information in colloquial Tamil / Tanglish. Preserve raw transcriptions and mandatory human verification.
- IndicConformer official project: https://github.com/AI4Bharat/IndicConformerASR
- Tamil model documentation: https://huggingface.co/ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large
- Model requires the AI4Bharat NeMo stack; its README documents 16 kHz mono WAV inputs and CTC/RNNT decoding. Confirm exact model ID, license, installation commands, environment compatibility, and artifact availability from current upstream documentation before installing anything.

## Work plan

### Stage 1 — Preflight (do this first; report findings)
1. Inspect existing evaluation tooling and tests. Reuse them where possible; don't create a redundant benchmark framework.
2. Check `python` versions, `ffmpeg`, RAM, free disk, and PyTorch/NeMo dependencies. Consider that the main project uses Python 3.12 and a potentially incompatible NeMo stack.
3. Confirm actual downloadable model, repository, license, dependencies, model size, and realistic CPU-only inference. If unavailable, gated, unsafe, or impractical on this PC, **stop and report**. Do not silently substitute a different model.
4. Propose a **separate virtual environment** such as `.venv-ai4bharat` (Git-ignored). Never modify the main `.venv`, `requirements.txt`, or SARE runtime.
5. Do not automatically download large model weights, clone/install NeMo, or change system packages. Provide exact opt-in commands and size/resource estimates first. Only proceed with setup/download when the user explicitly approves.

### Stage 2 — Evaluation runner (can implement safely without downloading the model)
1. Prepare a small standalone or extendable AI4Bharat inference adapter, gated by optional dependencies, entirely under `evaluations/`.
2. Accept existing test recordings from `test_audio/` without modifying their originals. Convert **temporary** copies to 16 kHz mono WAV via `ffmpeg` if required, preserving sample integrity and cleaning up temporary files.
3. Run Tamil model on `tamil.m4a` and `tanglish.m4a`. The English file can remain a Faster-Whisper control; **do not** imply a Tamil-only IndicConformer should recognize English well.
4. Preserve raw ASR output; do not translate, auto-correct, or hallucinate missing meaning.
5. Record model identifier, decoder (`ctc` or `rnnt`), runtime, status/errors, and transcript; label failure clearly. If both decoders are practical, compare them separately without silently selecting the best.
6. Put only reports in `evaluation_output/`, already Git-ignored. Never commit audio or resident identifiers. Include baseline results from the existing evaluation where useful.
7. Optionally use human-verified reference text, but do not invent ground truth. Evaluation should highlight preservation of `B Block`, `lift`, `three days`, and critical negation `not working`, requiring human review rather than solely phrase matching.
8. Ensure evaluation scripts never register complaints, access production SQLite records, send notifications, call hosted APIs, or alter FastAPI endpoints.

### Stage 3 — Offline tests & documentation
1. Add tests with fake/mock model objects and sample-path handling: optional dependency absent, inaccessible weights, temp-file cleanup, 16 kHz conversion command construction, output schema, and no production side effects.
2. Run focused tests with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`; do not repeatedly run the full suite inside Codex sandbox if known AnyIO/TestClient hang occurs.
3. Document setup commands, explicit download step (only after approval), model licensing, CPU/RAM limits, run command, and how to compare outputs with Faster-Whisper `small`.
4. Provide a summary showing exactly what was implemented, what ran, what requires approval, and what remains unverified.

## Acceptance criteria
- Existing SARE voice/UI/API/database behavior unchanged.
- Main project `.venv` untouched.
- No unexpected model downloads or heavyweight installs.
- A repeatable, local, privacy-conscious comparison is prepared for Tamil and Tanglish recordings.
- Human semantic judgment (especially negation) is required before recommending an alternative model.
