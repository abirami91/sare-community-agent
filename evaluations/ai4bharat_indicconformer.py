"""Offline, evaluation-only adapter for the gated AI4Bharat Tamil model.

This module deliberately loads a user-supplied local ``.nemo`` artifact with
``restore_from``.  It does not call Hugging Face, download a model, import the
SARE application, or interact with production data.  It is intended only for
the two consent-managed Tamil/Tanglish recordings used by the local ASR
comparison.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evaluations.evaluate_speech_recordings import Recording, _detail_checks, load_references


MODEL_ID = "ai4bharat/indicconformer_stt_ta_hybrid_ctc_rnnt_large"
MODEL_ARTIFACT_NAME = "indicconformer_stt_ta_hybrid_rnnt_large.nemo"
SUPPORTED_DECODERS = ("ctc", "rnnt")
DEFAULT_RECORDINGS = (
    Recording("tamil", Path("test_audio/tamil.m4a"), "ta"),
    Recording("tanglish", Path("test_audio/tanglish.m4a"), "ta"),
)


class OptionalDependencyUnavailableError(RuntimeError):
    """The isolated AI4Bharat NeMo stack has not been installed."""


class LocalModelUnavailableError(RuntimeError):
    """The explicitly supplied gated model artifact cannot be used locally."""


class AudioConversionError(RuntimeError):
    """ffmpeg could not create the required inference-only WAV copy."""


@dataclass(frozen=True)
class PreparedAudio:
    """An inference-only WAV and the source's immutable provenance."""

    source: Path
    wav_file: Path


def default_recordings() -> tuple[Recording, ...]:
    """Return only Tamil/Tanglish evaluation inputs, never the English control."""
    return DEFAULT_RECORDINGS


def build_ffmpeg_command(source: str | Path, destination: str | Path) -> list[str]:
    """Build the documented lossless PCM conversion without touching the source."""
    return [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(destination),
    ]


@contextmanager
def temporary_wav(
    source: str | Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    temp_parent: str | Path | None = None,
) -> Iterator[PreparedAudio]:
    """Convert an input to a 16 kHz mono WAV in an automatically deleted dir."""
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(f"Audio file not found: {source_path}")

    temp_directory = Path(
        tempfile.mkdtemp(prefix="sare-ai4bharat-asr-", dir=str(temp_parent) if temp_parent else None)
    )
    destination = temp_directory / f"{source_path.stem}.16khz-mono.wav"
    try:
        try:
            runner(
                build_ffmpeg_command(source_path, destination),
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except (OSError, subprocess.CalledProcessError) as error:
            raise AudioConversionError(f"Could not convert {source_path} to 16 kHz mono WAV: {error}") from error
        if not destination.is_file():
            raise AudioConversionError("ffmpeg reported success but did not create the temporary WAV file.")
        yield PreparedAudio(source=source_path, wav_file=destination)
    finally:
        shutil.rmtree(temp_directory, ignore_errors=True)


def load_local_model(model_file: str | Path) -> Any:
    """Load only an existing local artifact; this function never resolves a hub ID."""
    artifact = Path(model_file)
    if not artifact.is_file():
        raise LocalModelUnavailableError(
            f"Local model artifact not found: {artifact}. Download it explicitly after accepting its access terms."
        )
    try:
        import nemo.collections.asr as nemo_asr
    except ImportError as error:
        raise OptionalDependencyUnavailableError(
            "AI4Bharat NeMo is not available in this environment. Use the separate .venv-ai4bharat setup."
        ) from error

    try:
        model = nemo_asr.models.ASRModel.restore_from(str(artifact), map_location="cpu")
        model.freeze()
        model.to("cpu")
        return model
    except Exception as error:
        raise LocalModelUnavailableError(f"Could not load local model artifact {artifact}: {error}") from error


def _raw_transcript(model: Any, wav_file: Path, decoder: str) -> str:
    """Use the model-card decoder API and return its text unchanged."""
    model.cur_decoder = decoder
    options: dict[str, Any] = {"batch_size": 1, "language_id": "ta"}
    if decoder == "ctc":
        options["logprobs"] = False
    result = model.transcribe([str(wav_file)], **options)
    if isinstance(result, str) or not isinstance(result, Sequence) or not result:
        raise RuntimeError("Model returned no transcription sequence.")
    transcript = result[0]
    if not isinstance(transcript, str):
        raise RuntimeError(f"Model returned a non-text transcription: {type(transcript).__name__}")
    return transcript


AudioPreparer = Callable[[str | Path], Any]


def _row(
    *,
    recording: Recording,
    decoder: str,
    model_file: Path,
    result: Mapping[str, Any],
    reference: Any,
) -> dict[str, Any]:
    transcript = result.get("transcript")
    return {
        "model": MODEL_ID,
        "model_artifact": str(model_file),
        "recording": recording.name,
        "audio_file": str(recording.audio_file),
        "language_hint": "ta",
        "decoder": decoder,
        **dict(result),
        "critical_detail_checks": _detail_checks(transcript if isinstance(transcript, str) else None, reference),
    }


def run_evaluation(
    *,
    model_file: str | Path,
    recordings: Sequence[Recording] | None = None,
    decoders: Sequence[str] = SUPPORTED_DECODERS,
    model_loader: Callable[[str | Path], Any] = load_local_model,
    audio_preparer: AudioPreparer = temporary_wav,
    references: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run each requested decoder, retaining failures and raw text for review."""
    artifact = Path(model_file)
    recordings = tuple(default_recordings() if recordings is None else recordings)
    decoders = tuple(decoders)
    invalid_decoders = [decoder for decoder in decoders if decoder not in SUPPORTED_DECODERS]
    if invalid_decoders:
        raise ValueError(f"Unsupported decoder(s): {', '.join(invalid_decoders)}.")
    if not decoders:
        raise ValueError("At least one decoder is required.")
    references = references or {}
    rows: list[dict[str, Any]] = []

    available = [recording for recording in recordings if recording.audio_file.is_file()]
    for recording in recordings:
        if not recording.audio_file.is_file():
            for decoder in decoders:
                rows.append(
                    _row(
                        recording=recording,
                        decoder=decoder,
                        model_file=artifact,
                        result={"status": "AUDIO_MISSING", "error": f"Audio file not found: {recording.audio_file}"},
                        reference=references.get(recording.name),
                    )
                )
    if available:
        try:
            model = model_loader(artifact)
        except OptionalDependencyUnavailableError as error:
            failure = {"status": "OPTIONAL_DEPENDENCY_UNAVAILABLE", "error": str(error)}
        except LocalModelUnavailableError as error:
            failure = {"status": "MODEL_UNAVAILABLE", "error": str(error)}
        except Exception as error:
            failure = {"status": "MODEL_LOAD_FAILED", "error": str(error)}
        else:
            failure = None

        for recording in available:
            for decoder in decoders:
                if failure is not None:
                    result = failure
                else:
                    started = time.perf_counter()
                    try:
                        with audio_preparer(recording.audio_file) as prepared:
                            transcript = _raw_transcript(model, prepared.wav_file, decoder)
                        result = {
                            "status": "TRANSCRIBED",
                            "transcript": transcript,
                            "execution_seconds": time.perf_counter() - started,
                            "audio_conversion": "temporary_16khz_mono_wav",
                        }
                    except AudioConversionError as error:
                        result = {"status": "AUDIO_CONVERSION_FAILED", "error": str(error)}
                    except Exception as error:
                        result = {"status": "TRANSCRIPTION_FAILED", "error": str(error)}
                rows.append(
                    _row(
                        recording=recording,
                        decoder=decoder,
                        model_file=artifact,
                        result=result,
                        reference=references.get(recording.name),
                    )
                )

    return {
        "evaluation_schema_version": "1.0",
        "purpose": "Offline AI4Bharat Tamil ASR comparison only; human semantic review is required.",
        "model": MODEL_ID,
        "model_artifact": str(artifact),
        "decoders": list(decoders),
        "runs": rows,
    }


def add_baseline_results(evaluation: dict[str, Any], baseline_path: str | Path | None) -> None:
    """Embed only Faster-Whisper small's existing Tamil/Tanglish rows, if supplied."""
    if baseline_path is None:
        return
    path = Path(baseline_path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read Faster-Whisper baseline report {path}: {error}") from error
    runs = payload.get("runs") if isinstance(payload, Mapping) else None
    if not isinstance(runs, list):
        raise ValueError("Faster-Whisper baseline report must contain a 'runs' list.")
    evaluation["faster_whisper_small_baseline_runs"] = [
        row for row in runs if isinstance(row, Mapping) and row.get("model") == "small" and row.get("recording") in {"tamil", "tanglish"}
    ]


def save_evaluation(evaluation: Mapping[str, Any], output_path: str | Path) -> None:
    """Save reports only; callers choose the already ignored output directory."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def render_table(evaluation: Mapping[str, Any]) -> str:
    """Render an intentionally non-scoring review table."""
    lines = [
        "| Decoder | Recording | Status | Raw transcript | Time (s) |",
        "| --- | --- | --- | --- | ---: |",
    ]
    for row in evaluation["runs"]:
        transcript = row.get("transcript", "")
        transcript = transcript.replace("\n", " ↩ ").replace("|", "\\|") if isinstance(transcript, str) else ""
        elapsed = row.get("execution_seconds")
        elapsed_text = f"{elapsed:.2f}" if isinstance(elapsed, (int, float)) else ""
        lines.append(
            f"| {row['decoder']} | {row['recording']} | {row['status']} | {transcript} | {elapsed_text} |"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-file", type=Path, required=True, help="Previously authorized local .nemo artifact; no download is attempted.")
    parser.add_argument("--decoder", dest="decoders", choices=SUPPORTED_DECODERS, action="append", help="Decoder to run; repeat to compare both (default: both).")
    parser.add_argument("--references", type=Path, help="Optional local JSON containing human-verified references and phrases.")
    parser.add_argument("--baseline-report", type=Path, help="Existing evaluate_speech_recordings JSON; embeds only small Tamil/Tanglish rows.")
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation_output"), help="Ignored directory for private reports.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        evaluation = run_evaluation(
            model_file=args.model_file,
            decoders=args.decoders or SUPPORTED_DECODERS,
            references=load_references(args.references),
        )
        add_baseline_results(evaluation, args.baseline_report)
    except ValueError as error:
        print(f"Evaluation not run: {error}")
        return 2

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output_path = args.output_dir / f"ai4bharat_indicconformer_{timestamp}.json"
    save_evaluation(evaluation, output_path)
    print(render_table(evaluation))
    print("\nRaw output is evidence only. A human must verify B Block, lift, three days, and not working.")
    print(f"Saved evaluation: {output_path}")
    return 0 if all(row["status"] == "TRANSCRIBED" for row in evaluation["runs"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
