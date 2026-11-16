"""Controlled local Faster-Whisper comparison for resident-reviewed recordings.

This evaluation never submits a complaint, translates audio, or downloads a
model. It compares the locally cached Base and Small models on the same Tamil,
Tanglish, and English recordings. Raw transcripts remain evidence for a human
reviewer; the optional critical-detail checks only report whether verified
phrases occur in that raw output.
"""

from __future__ import annotations

import argparse
import json
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


SUPPORTED_MODELS = ("base", "small")
DEFAULT_RECORDINGS = (
    ("tamil", Path("test_audio/tamil.m4a"), "ta"),
    ("tanglish", Path("test_audio/tanglish.m4a"), "ta"),
    ("english", Path("test_audio/english.m4a"), "en"),
)
DETAIL_NAMES = ("block", "equipment", "negation", "duration")


class LocalModelUnavailableError(RuntimeError):
    """A requested Faster-Whisper model is not present in the local cache."""


@dataclass(frozen=True)
class Recording:
    """One fixed recording and the explicit Faster-Whisper language hint."""

    name: str
    audio_file: Path
    language_hint: str


def default_recordings() -> tuple[Recording, ...]:
    """Return the fixed, consent-managed recording set without opening it."""
    return tuple(Recording(*recording) for recording in DEFAULT_RECORDINGS)


def load_local_model(model_name: str) -> Any:
    """Load only an already-cached CPU/int8 model; never resolve a download."""
    if model_name not in SUPPORTED_MODELS:
        raise ValueError(f"Unsupported model {model_name!r}; choose one of: {', '.join(SUPPORTED_MODELS)}.")
    try:
        from faster_whisper import WhisperModel

        return WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            local_files_only=True,
        )
    except Exception as error:
        raise LocalModelUnavailableError(
            f"Model {model_name!r} is unavailable locally; no download was attempted: {error}"
        ) from error


def _normalise_for_phrase_check(text: str) -> str:
    """Use only Unicode/case/whitespace normalization for human-set phrases."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _detail_checks(transcript: str | None, reference: Any) -> dict[str, dict[str, Any]]:
    """Check human-verified phrases without inferring or correcting speech content."""
    reference = reference if isinstance(reference, Mapping) else {}
    verified_transcript = reference.get("reference_transcript")
    if not isinstance(verified_transcript, str) or not verified_transcript.strip():
        return {
            detail: {
                "status": "NOT_EVALUATED",
                "note": "No resident-verified reference transcript was supplied.",
            }
            for detail in DETAIL_NAMES
        }
    details = reference.get("critical_details")
    details = details if isinstance(details, Mapping) else {}
    checks: dict[str, dict[str, Any]] = {}
    normalised_transcript = _normalise_for_phrase_check(transcript) if transcript is not None else None

    for detail in DETAIL_NAMES:
        value = details.get(detail)
        if value == {"status": "UNKNOWN"}:
            checks[detail] = {"status": "UNKNOWN"}
            continue
        if value is None:
            checks[detail] = {"status": "NOT_EVALUATED"}
            continue
        if not isinstance(value, list) or not value or not all(isinstance(item, str) and item.strip() for item in value):
            checks[detail] = {
                "status": "NOT_EVALUATED",
                "note": "Reference detail must be a non-empty list of human-verified phrases.",
            }
            continue
        if normalised_transcript is None:
            checks[detail] = {"status": "NOT_EVALUATED", "note": "No transcript was produced."}
            continue
        phrases = [_normalise_for_phrase_check(item) for item in value]
        checks[detail] = {
            "status": "PRESENT_IN_RAW_TRANSCRIPT"
            if any(phrase in normalised_transcript for phrase in phrases)
            else "NOT_FOUND_IN_RAW_TRANSCRIPT",
            "reference_phrases": list(value),
        }
    return checks


def _transcribe(
    model: Any,
    recording: Recording,
    language_setting: str | None,
) -> dict[str, Any]:
    """Transcribe once with a hint or automatic detection, preserving raw text."""
    options: dict[str, Any] = {"beam_size": 5, "task": "transcribe", "vad_filter": True}
    if language_setting is not None:
        options["language"] = language_setting
    started = time.perf_counter()
    segments, info = model.transcribe(str(recording.audio_file), **options)
    transcript = "".join(segment.text for segment in segments)
    return {
        "status": "TRANSCRIBED",
        "transcript": transcript,
        "execution_seconds": time.perf_counter() - started,
        "detected_language": getattr(info, "language", None),
        "language_probability": getattr(info, "language_probability", None),
    }


def run_evaluation(
    *,
    recordings: Sequence[Recording] | None = None,
    models: Sequence[str] = SUPPORTED_MODELS,
    include_auto_detect: bool = False,
    model_loader: Callable[[str], Any] = load_local_model,
    references: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run each requested local model against every fixed recording.

    Missing audio, unavailable models, and individual transcription failures
    become explicit result rows so one failure does not hide other evidence.
    """
    recordings = tuple(default_recordings() if recordings is None else recordings)
    invalid_models = [model for model in models if model not in SUPPORTED_MODELS]
    if invalid_models:
        raise ValueError(f"Unsupported model(s): {', '.join(invalid_models)}.")
    references = references or {}
    rows: list[dict[str, Any]] = []

    for model_name in models:
        available_recordings = [recording for recording in recordings if recording.audio_file.is_file()]
        missing_recordings = [recording for recording in recordings if not recording.audio_file.is_file()]
        for recording in missing_recordings:
            for setting in _language_settings(recording, include_auto_detect):
                rows.append(
                    _row(
                        model_name,
                        recording,
                        setting,
                        {"status": "AUDIO_MISSING", "error": f"Audio file not found: {recording.audio_file}"},
                        references.get(recording.name),
                    )
                )
        if not available_recordings:
            continue

        try:
            model = model_loader(model_name)
        except LocalModelUnavailableError as error:
            for recording in available_recordings:
                for setting in _language_settings(recording, include_auto_detect):
                    rows.append(_row(model_name, recording, setting, {"status": "MODEL_UNAVAILABLE", "error": str(error)}, references.get(recording.name)))
            continue
        except Exception as error:
            for recording in available_recordings:
                for setting in _language_settings(recording, include_auto_detect):
                    rows.append(_row(model_name, recording, setting, {"status": "MODEL_LOAD_FAILED", "error": str(error)}, references.get(recording.name)))
            continue

        for recording in available_recordings:
            for setting in _language_settings(recording, include_auto_detect):
                try:
                    result = _transcribe(model, recording, setting)
                except Exception as error:
                    result = {"status": "TRANSCRIPTION_FAILED", "error": str(error)}
                rows.append(_row(model_name, recording, setting, result, references.get(recording.name)))

    return {
        "evaluation_schema_version": "1.0",
        "purpose": "Local ASR comparison only; no transcript is automatically declared correct.",
        "models": list(models),
        "include_automatic_detection": include_auto_detect,
        "runs": rows,
    }


def _language_settings(recording: Recording, include_auto_detect: bool) -> tuple[str | None, ...]:
    return (recording.language_hint, None) if include_auto_detect else (recording.language_hint,)


def _row(
    model_name: str,
    recording: Recording,
    language_setting: str | None,
    result: Mapping[str, Any],
    reference: Any,
) -> dict[str, Any]:
    transcript = result.get("transcript")
    return {
        "model": model_name,
        "recording": recording.name,
        "audio_file": str(recording.audio_file),
        "language_setting": language_setting if language_setting is not None else "automatic_detection",
        **dict(result),
        "critical_detail_checks": _detail_checks(transcript if isinstance(transcript, str) else None, reference),
    }


def render_table(evaluation: Mapping[str, Any]) -> str:
    """Render the raw results as a readable Markdown table for terminal review."""
    lines = [
        "| Model | Recording | Language setting | Status | Transcript | Time (s) | Detected language |",
        "| --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for row in evaluation["runs"]:
        transcript = row.get("transcript", "")
        transcript = transcript.replace("\n", " ↩ ").replace("|", "\\|") if isinstance(transcript, str) else ""
        execution = row.get("execution_seconds")
        execution_text = f"{execution:.2f}" if isinstance(execution, (int, float)) else ""
        detected = row.get("detected_language")
        probability = row.get("language_probability")
        detected_text = str(detected) if detected is not None else ""
        if isinstance(probability, (int, float)):
            detected_text = f"{detected_text} ({probability:.2f})"
        lines.append(
            "| {model} | {recording} | {language_setting} | {status} | {transcript} | {execution} | {detected} |".format(
                model=row["model"],
                recording=row["recording"],
                language_setting=row["language_setting"],
                status=row["status"],
                transcript=transcript,
                execution=execution_text,
                detected=detected_text,
            )
        )
    return "\n".join(lines)


def load_references(path: str | Path | None) -> Mapping[str, Any] | None:
    """Load optional resident-verified references without manufacturing one."""
    if path is None:
        return None
    reference_path = Path(path)
    try:
        payload = json.loads(reference_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"Reference file not found: {reference_path}") from error
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read reference file {reference_path}: {error}") from error
    if not isinstance(payload, Mapping):
        raise ValueError("Reference file must contain a JSON object keyed by recording name.")
    return payload


def save_evaluation(evaluation: Mapping[str, Any], output_path: str | Path) -> None:
    """Save the raw evidence and explicit review statuses as UTF-8 JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evaluation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--include-auto-detect", action="store_true", help="Also run each recording without a language hint.")
    parser.add_argument("--references", type=Path, help="Optional local JSON containing resident-verified references and phrases.")
    parser.add_argument("--output-dir", type=Path, default=Path("evaluation_output"), help="Ignored directory for private result JSON (default: evaluation_output).")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        evaluation = run_evaluation(
            include_auto_detect=args.include_auto_detect,
            references=load_references(args.references),
        )
    except ValueError as error:
        print(f"Evaluation not run: {error}")
        return 2

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output_path = args.output_dir / f"speech_recognition_{timestamp}.json"
    save_evaluation(evaluation, output_path)
    print(render_table(evaluation))
    print("\nCritical-detail checks are phrase-presence evidence only; resident/human review remains required.")
    print(f"Saved evaluation: {output_path}")
    return 0 if all(row["status"] == "TRANSCRIBED" for row in evaluation["runs"]) else 2


if __name__ == "__main__":
    raise SystemExit(main())
