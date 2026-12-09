> Historical research only: these offline comparison experiments are not part of the SARE application or its supported speech provider. The application uses Google Cloud STT V2.

# Evaluation benchmark

This directory evaluates speech recognition and complaint extraction separately.
It does not submit complaints, access SQLite, or change the FastAPI workflow.

## Speech benchmark

Activate the supplied environment, then run either supported CPU/int8 model:

```bash
source .venv/bin/activate
python -m evaluations.test_speech --model base --audio Sare_voice.wav
python -m evaluations.test_speech --model small --audio Sare_voice.wav --output results/small.json
```

Faster-Whisper uses its normal local model cache, so an already downloaded
`base` or `small` model is reused. A first run may need model access; tests do
not download models. The result JSON is only written with `--output` and
contains the source path, raw transcript, detected language, probability, and
inference time. These fields are intentionally retained unchanged for audit:
`model`, `audio_file`, `transcript`, `detected_language`,
`language_probability`, and `inference_seconds`. Run
`python -m evaluations.test_speech --help` to inspect the `--model`, `--audio`,
and `--output` interface without loading a model. A missing audio file reports
a clear non-zero error; loading, decoding, or transcription failures also
report a non-zero error and do not write a result JSON.

Do not put resident audio or transcript results in shared artifacts unless
consent and retention rules allow it.

Detected language is diagnostic only; it does not establish transcript
accuracy. Compare the preserved raw transcript to a human-verified reference
transcript before making a speech-accuracy claim. `Sare_voice.wav` currently
has no verified reference transcript and is explicitly marked
`NEEDS_HUMAN_TRANSCRIPTION` in the example dataset.

## Controlled Tamil, Tanglish, and English comparison

`evaluate_speech_recordings` is a standalone, evaluation-only runner for the
three consent-managed files below. It does not import the live FastAPI app,
write SQLite, submit a complaint, translate audio, or download a model.

- `test_audio/tamil.m4a` — language hint `ta`
- `test_audio/tanglish.m4a` — language hint `ta`
- `test_audio/english.m4a` — language hint `en`

Both `base` and `small` are loaded once using CPU/int8 with
`local_files_only=True`. A locally unavailable model is shown as
`MODEL_UNAVAILABLE` with the failed rows retained in the report; the runner
never attempts a download. Each successful run explicitly sets
`task="transcribe"` and preserves the model's raw transcript.

Run the hinted comparison locally:

```bash
source .venv/bin/activate
python -m evaluations.evaluate_speech_recordings
```

Add automatic detection as a second run for each recording when needed:

```bash
python -m evaluations.evaluate_speech_recordings --include-auto-detect
```

The terminal prints a table with model, recording, language setting, raw
transcript, execution time, and detected-language metadata. Each run is also
written to a timestamped JSON file under `evaluation_output/`. Both
`test_audio/` and `evaluation_output/` are Git-ignored: do not commit resident
recordings, raw transcripts, or private result files.

Optional human/resident-verified references belong in restricted local storage.
Copy [`speech_references.example.json`](speech_references.example.json) there,
fill `reference_transcript` only after verification, and supply the exact
verified phrases for block, equipment, negation, and duration:

```bash
python -m evaluations.evaluate_speech_recordings \
  --references private_annotations/speech_references.json \
  --include-auto-detect
```

The resulting `PRESENT_IN_RAW_TRANSCRIPT` and
`NOT_FOUND_IN_RAW_TRANSCRIPT` statuses are phrase-presence evidence only, not
an accuracy declaration. With no verified reference transcript, every detail
is explicitly `NOT_EVALUATED`; the utility never invents a reference or marks
a transcript correct.

## Base versus Small comparison

After a person has authorized local inference and both result files were made
from the same recording, compare the saved outputs without loading any model:

```bash
python -m evaluations.test_speech --model base --audio Sare_voice.wav --output evaluations/base_result.json
python -m evaluations.test_speech --model small --audio Sare_voice.wav --output evaluations/small_result.json
python -m evaluations.compare_speech_results \
  --base-result evaluations/base_result.json \
  --small-result evaluations/small_result.json \
  --output evaluations/base_vs_small.json
```

The comparison preserves the complete saved benchmark payloads, and presents
the two raw transcripts side-by-side with their detected languages,
probabilities, and inference times. It checks normalized
source paths and returns `DIFFERENT_AUDIO` if the files do not refer to the
same recording. In that case, it deliberately leaves accuracy
`NOT_EVALUATED`, even if a reference was supplied; do not use a mismatched pair
as a model comparison. Path matching is provenance evidence, not proof of
identical content: the utility does not open or hash potentially private audio.

Accuracy remains `NOT_EVALUATED` unless a human supplies a verified transcript
of what was actually spoken:

```bash
python -m evaluations.compare_speech_results \
  --base-result evaluations/base_result.json \
  --small-result evaluations/small_result.json \
  --reference-file private_annotations/sare_voice.reference.txt \
  --output private_annotations/sare_voice.base_vs_small.json
```

Use `--reference` only for a short, already verified transcript; it is placed
in shell history. `--reference-file` reads a local UTF-8 file and is safer for
the normal annotation workflow. With either option, the tool reports word and
character edit distances plus WER/CER for each saved result. For those metrics
alone it applies Unicode NFKC, case-folding, and whitespace collapsing;
punctuation remains, and it performs no transliteration, translation, or
correction. These lexical metrics are not critical-field preservation scores
and the tool never declares a winner.

## Human ground-truth workflow

Use [`voice_annotation_template.example.json`](voice_annotation_template.example.json)
once per consented recording. It is deliberately blank and includes coverage
placeholders for Tamil, Hindi, Malayalam, Telugu, English, and
Romanized/code-mixed speech.

1. Confirm recording consent and assign a pseudonymous recording ID. Keep the
   audio and any consent record in restricted storage; the template stores only
   a restricted reference, not the recording.
2. A human transcriber listens to the audio and writes what was actually
   spoken. Do not seed the transcription from chat examples, a prior model
   result, or an inferred complaint. Identify every language heard and label
   the speech form (native-script, Romanized/code-mixed, mixed, or unknown).
3. Record expected location/block, issue, and duration only when the speech
   supports them. A second reviewer should check both the transcript and those
   fields against the audio. If a word, language, or field is unclear, leave
   it unscored and add a time-stamped note in `ambiguities_for_human_review`.
4. Only a reviewed, verified transcript may be supplied as `--reference` or
   `--reference-file`. Keep transcription/ASR assessment separate from downstream
   `evaluate_critical_fields` results. A resident still reviews and confirms
   all critical complaint details before any submission.

Before a pilot, the project owner must publish a retention and deletion policy
covering the consent basis, permitted reviewers, access controls, storage
location, maximum retention period, deletion owner/method, and a process for a
participant's deletion request. Do not commit resident audio, names, contact
details, apartment identifiers, consent records, or raw transcript outputs to
a public Git repository. Remove copies from working and backup storage at the
policy's retention deadline.

## AI4Bharat IndicConformer Tamil experiment (separate, opt-in environment)

`evaluations.ai4bharat_indicconformer` is a separate local-only experiment for
the exact Tamil model [`ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large`](https://huggingface.co/ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large).
It runs only `tamil.m4a` and `tanglish.m4a`; `english.m4a` remains a
Faster-Whisper control and is not sent to this Tamil-only model. The adapter
converts each input into a temporary 16 kHz, mono, signed-16-bit PCM WAV with
`ffmpeg`, then deletes that temporary directory whether inference succeeds or
fails. The original recording is never modified.

The adapter deliberately requires `--model-file` and calls local NeMo
`restore_from`; it never calls a hosted inference API, `from_pretrained`, or a
model hub. It retains raw decoder output unchanged, records each CTC and RNNT
run separately, and reports failures instead of falling back to another model.
It does not import SARE's app, database, notifications, or FastAPI endpoints.

### Preflight and access status (checked 2026-10-29)

- The model card identifies a Tamil, hybrid CTC/RNNT Conformer-Large model
  with 120M parameters. It documents 16 kHz mono WAV input, `cur_decoder =
  "ctc"` or `"rnnt"`, and `language_id="ta"`.
- The model card says the model license is MIT. The IndicConformer project is
  also MIT; AI4Bharat's required NeMo fork is Apache-2.0.
- The card's file listing currently exposes
  `indicconformer_stt_ta_hybrid_rnnt_large.nemo` at 523 MB, but marks the
  repository **gated**: a user must log in and accept its contact-information
  terms before the artifact can be downloaded. The model card's regular
  `from_pretrained` example and its CTC/RNNT example use slightly different
  identifiers; this experiment records the canonical page ID above and uses
  the listed local artifact instead.
- AI4Bharat's documented installation is `git clone
  https://github.com/AI4Bharat/NeMo.git`, `git checkout nemo-v2`, and `bash
  reinstall.sh`. That branch advertises Python 3.10, whereas SARE's existing
  `.venv` is Python 3.12. Python 3.10 is not currently installed on this
  computer. Do not install the fork into `.venv`.
- On this computer, `ffmpeg` is present, 15 GiB RAM (about 9 GiB available)
  and 17 GiB disk are available, and no CUDA GPU is available. The 120M model
  alone is roughly 0.5 GiB on disk, but the NeMo/PyTorch environment, package
  caches, and artifact need several additional GiB. Reserve at least 8 GiB
  free disk before proceeding. CPU inference for these short clips is
  plausible, but its speed and peak RAM are unverified and must be measured
  after the gated artifact is authorized. No model or NeMo package has been
  downloaded by this project.

Because the artifact is gated and Python 3.12 compatibility is not documented
for the required fork, the actual model run is blocked pending an explicit
approval, accepted access terms, and a usable Python 3.10 interpreter. Do not
substitute a different AI4Bharat model.

### Explicit setup and download (run only after approval)

These commands change only the separate environment and `/tmp`; they do not
modify `.venv`, `requirements.txt`, system packages, or SARE's runtime. First
confirm that `python3.10 --version` succeeds. If it does not, stop rather than
installing a system Python without approval.

```bash
cd ~/Desktop/sare-community-agent
python3.10 -m venv .venv-ai4bharat
source .venv-ai4bharat/bin/activate
python -m pip install --upgrade pip
git clone https://github.com/AI4Bharat/NeMo.git /tmp/AI4Bharat-NeMo
cd /tmp/AI4Bharat-NeMo
git checkout nemo-v2
bash reinstall.sh
```

`reinstall.sh` is AI4Bharat's documented command and installs its broad
`[all]` dependency set into the active virtual environment. It is intentionally
not run automatically. After logging into Hugging Face and accepting the model
terms in a browser, download the exact listed file to a private local location
outside the repository (replace the destination and token handling to meet
your local retention policy):

```bash
source ~/Desktop/sare-community-agent/.venv-ai4bharat/bin/activate
export AI4BHARAT_MODEL_DIR="$HOME/private-ai4bharat-models"
mkdir -p "$AI4BHARAT_MODEL_DIR"
huggingface-cli download \
  --token "$HF_TOKEN" \
  ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large \
  indicconformer_stt_ta_hybrid_rnnt_large.nemo \
  --local-dir "$AI4BHARAT_MODEL_DIR"
```

Keep the token out of shell history and do not put the artifact or result
reports in Git. A 523 MB artifact needs enough additional space for transfer
and cache use; confirm disk headroom immediately before downloading.

### Run and compare

After setup and download are explicitly approved, run both documented decoders
and optionally embed only existing Faster-Whisper `small` Tamil/Tanglish rows:

```bash
cd ~/Desktop/sare-community-agent
source .venv-ai4bharat/bin/activate
python -m evaluations.evaluate_speech_recordings --output-dir evaluation_output
python -m evaluations.ai4bharat_indicconformer \
  --model-file "$HOME/private-ai4bharat-models/indicconformer_stt_ta_hybrid_rnnt_large.nemo" \
  --baseline-report evaluation_output/speech_recognition_YYYYMMDDTHHMMSSZ.json \
  --output-dir evaluation_output
```

Pass `--decoder ctc` or `--decoder rnnt` to isolate one decoder; by default
both run and neither is silently selected as the winner. The AI4Bharat report
includes raw output, exact model ID/artifact path, decoder, runtime, explicit
failure status, and the same human-reference phrase-presence checks used by the
existing evaluator. Those checks are never a correctness score: a reviewer
must listen to the audio and verify `B Block`, `lift`, `three days`, and the
negation `not working` before any recommendation or production change.

## Dataset format

[`evaluation_dataset.example.json`](evaluation_dataset.example.json) is a
safe, non-ground-truth template. Every case specifies `language` (Tamil,
Hindi, Malayalam, Telugu, English, or `UNKNOWN`), `input_type`
(`native-script`, `romanized-code-mixed`, or `voice`), and either `input_text`
or an `audio_file` reference. Voice cases add `reference_transcript` only after
human verification. `expected` holds `location`, `issue`, and `duration` only
when ground truth is verified. `model_outputs` and `evaluation_results` are
append-only slots for an evaluator's records; the template intentionally keeps
them empty.

When recording a run, use one `model_outputs` item with `model`, optional
`transcript_result` (the JSON from the speech benchmark), and `extraction`
(the model's unmodified structured output). Add a matching
`evaluation_results` item with `model`, `field_statuses` (the return value of
`evaluate_critical_fields`), and `status_summary` (the return value of
`summarize_field_statuses`). Keep the speech result beside, rather than inside,
the downstream extraction result so an ASR error cannot be mistaken for an
extractor error.

For a verified extraction, an expected payload follows the existing
`ComplaintExtraction` schema:

```json
{
  "location": "B Block",
  "issue": "NOT_WORKING",
  "duration": {
    "type": "EXACT",
    "value": 2,
    "unit": "DAYS",
    "expression": "rendu naala"
  }
}
```

`evaluate_critical_fields` reports each field as `CORRECT`, `INCORRECT`,
`MISSING`, `NOT_EVALUATED`, or `UNKNOWN`; it never collapses these statuses to
one opaque score. Omit an expected field for `NOT_EVALUATED`; use
`{"status": "UNKNOWN"}` when it is deliberately unscorable. `null` is a
concrete expected value and can therefore verify a correctly absent value.

Normalization is deliberately narrow: locations use the existing equivalence
between `Block B` and `B Block`; duration expressions only ignore case and
surrounding/repeated whitespace. The evaluator does not assume spelling,
transliteration, `EXACT`, and `RELATIVE` labels are interchangeable. Mark
ambiguous duration expectations for human review rather than changing them to
fit a model output.

## Limits and next experiment

Code-mixed and Romanized speech remains difficult, and a fluent-looking
transcript can still change a block or duration. Build a consented set of
human-transcribed voice clips, then run both models on the identical clips and
compare raw transcripts before evaluating extraction. PyAV 16.0.1 is currently
installed with Faster-Whisper 1.2.1; no dependency change was made. If decoding
fails, record the error and investigate that compatible pair before upgrading.
