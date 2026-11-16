"""Compare saved Faster-Whisper benchmark results without running a model.

This tool compares lexical ASR metrics only when a human has supplied a
verified reference transcript.  It does not evaluate complaint-field
preservation and it never selects an accuracy "winner" automatically.
"""

from __future__ import annotations

import argparse
import json
import os
import unicodedata
from collections.abc import Mapping, Sequence
from numbers import Real
from pathlib import Path
from typing import Any


REQUIRED_RESULT_FIELDS = (
    "model",
    "audio_file",
    "detected_language",
    "language_probability",
    "transcript",
    "inference_seconds",
)
NORMALIZATION_DESCRIPTION = (
    "Unicode NFKC, case-folding, and collapse of all whitespace. "
    "Punctuation is retained; no transliteration, translation, or correction is applied."
)


class ResultFileError(ValueError):
    """A saved benchmark result could not be read or does not match its schema."""


def normalize_for_metrics(text: str) -> str:
    """Apply the narrow, documented normalization used only for ASR metrics."""
    if not isinstance(text, str):
        raise TypeError("Text used for lexical metrics must be a string.")
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _levenshtein_distance(left: Sequence[Any], right: Sequence[Any]) -> int:
    """Return an offline Levenshtein edit distance using linear extra space."""
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_value in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_value in enumerate(right, start=1):
            substitution_cost = 0 if left_value == right_value else 1
            current.append(
                min(
                    current[-1] + 1,
                    previous[len(current)] + 1,
                    previous[len(current) - 1] + substitution_cost,
                )
            )
        previous = current
    return previous[-1]


def _is_number_or_none(value: Any) -> bool:
    return value is None or (isinstance(value, Real) and not isinstance(value, bool))


def _validate_result(data: Any, result_path: Path, expected_model: str) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise ResultFileError(f"Malformed result {result_path}: expected a JSON object.")

    missing = [field for field in REQUIRED_RESULT_FIELDS if field not in data]
    if missing:
        raise ResultFileError(
            f"Malformed result {result_path}: missing required field(s): {', '.join(missing)}."
        )
    if not isinstance(data["model"], str) or data["model"] != expected_model:
        raise ResultFileError(
            f"Malformed result {result_path}: expected model {expected_model!r}, "
            f"got {data['model']!r}."
        )
    if not isinstance(data["audio_file"], str) or not data["audio_file"]:
        raise ResultFileError(f"Malformed result {result_path}: audio_file must be a non-empty string.")
    if not isinstance(data["transcript"], str):
        raise ResultFileError(f"Malformed result {result_path}: transcript must be a string.")
    if data["detected_language"] is not None and not isinstance(data["detected_language"], str):
        raise ResultFileError(
            f"Malformed result {result_path}: detected_language must be a string or null."
        )
    if not _is_number_or_none(data["language_probability"]):
        raise ResultFileError(
            f"Malformed result {result_path}: language_probability must be a number or null."
        )
    if (
        not isinstance(data["inference_seconds"], Real)
        or isinstance(data["inference_seconds"], bool)
        or data["inference_seconds"] < 0
    ):
        raise ResultFileError(
            f"Malformed result {result_path}: inference_seconds must be a non-negative number."
        )
    return dict(data)


def load_result(result_path: str | Path, expected_model: str) -> dict[str, Any]:
    """Load and validate one saved benchmark result with a clear error message."""
    path = Path(result_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ResultFileError(f"Result file not found: {path}.") from error
    except OSError as error:
        raise ResultFileError(f"Could not read result file {path}: {error}.") from error
    except UnicodeError as error:
        raise ResultFileError(f"Malformed UTF-8 result file {path}: {error}.") from error
    except json.JSONDecodeError as error:
        raise ResultFileError(f"Malformed JSON in result file {path}: {error.msg}.") from error
    return _validate_result(data, path, expected_model)


def _canonical_audio_path(audio_file: str) -> str:
    """Normalize a path only for the same-recording comparison; retain raw paths in output."""
    return os.path.normcase(str(Path(audio_file).expanduser().resolve(strict=False)))


def _metrics(transcript: str, reference_transcript: str) -> dict[str, int | float | None]:
    normalized_hypothesis = normalize_for_metrics(transcript)
    normalized_reference = normalize_for_metrics(reference_transcript)
    reference_words = normalized_reference.split()
    hypothesis_words = normalized_hypothesis.split()
    word_distance = _levenshtein_distance(hypothesis_words, reference_words)
    character_distance = _levenshtein_distance(
        list(normalized_hypothesis), list(normalized_reference)
    )
    return {
        "word_edit_distance": word_distance,
        "reference_word_count": len(reference_words),
        "word_error_rate": word_distance / len(reference_words) if reference_words else None,
        "character_edit_distance": character_distance,
        "reference_character_count": len(normalized_reference),
        "character_error_rate": (
            character_distance / len(normalized_reference)
            if normalized_reference
            else None
        ),
    }


def compare_results(
    base_result_path: str | Path,
    small_result_path: str | Path,
    *,
    reference_transcript: str | None = None,
) -> dict[str, Any]:
    """Compare saved Base and Small results, without loading a model or audio.

    ``reference_transcript`` must come from human verification of what was
    spoken.  Leaving it as ``None`` deliberately produces ``NOT_EVALUATED``
    rather than an unsupported accuracy conclusion.
    """
    if reference_transcript is not None and not isinstance(reference_transcript, str):
        raise TypeError("reference_transcript must be a string or None.")
    if reference_transcript is not None and not normalize_for_metrics(reference_transcript):
        raise ValueError("A verified reference transcript must contain non-whitespace text.")

    base = load_result(base_result_path, "base")
    small = load_result(small_result_path, "small")
    same_recording = _canonical_audio_path(base["audio_file"]) == _canonical_audio_path(
        small["audio_file"]
    )

    result: dict[str, Any] = {
        "comparison_schema_version": "1.0",
        "comparison_status": "COMPARABLE" if same_recording else "DIFFERENT_AUDIO",
        "same_recording": same_recording,
        "audio_files": {"base": base["audio_file"], "small": small["audio_file"]},
        # Keep the complete saved payloads, including any future benchmark
        # metadata, instead of reconstructing or altering model evidence.
        "raw_benchmark_results": {"base": dict(base), "small": dict(small)},
        "results": {
            "base": {
                "model": base["model"],
                "transcript": base["transcript"],
                "detected_language": base["detected_language"],
                "language_probability": base["language_probability"],
                "inference_seconds": base["inference_seconds"],
            },
            "small": {
                "model": small["model"],
                "transcript": small["transcript"],
                "detected_language": small["detected_language"],
                "language_probability": small["language_probability"],
                "inference_seconds": small["inference_seconds"],
            },
        },
        "accuracy": {
            "status": (
                "NOT_EVALUATED"
                if reference_transcript is None or not same_recording
                else "EVALUATED"
            ),
            "normalization": NORMALIZATION_DESCRIPTION,
            "reference_transcript": reference_transcript,
            "base": None,
            "small": None,
            "note": (
                "No verified reference transcript was supplied; no accuracy conclusion is made."
                if reference_transcript is None
                else (
                    "Saved results identify different audio paths; do not apply one "
                    "reference transcript to both recordings."
                    if not same_recording
                    else "Lexical ASR metrics are separate from critical-field preservation evaluation."
                )
            ),
        },
    }
    if reference_transcript is not None and same_recording:
        result["accuracy"]["base"] = _metrics(base["transcript"], reference_transcript)
        result["accuracy"]["small"] = _metrics(small["transcript"], reference_transcript)
    return result


def save_comparison(comparison: Mapping[str, Any], output_path: str | Path) -> None:
    """Save an explicitly requested comparison as UTF-8 JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-result", required=True, type=Path)
    parser.add_argument("--small-result", required=True, type=Path)
    reference_group = parser.add_mutually_exclusive_group()
    reference_group.add_argument(
        "--reference",
        help="Optional human-verified reference transcript supplied literally (never model-generated).",
    )
    reference_group.add_argument(
        "--reference-file",
        type=Path,
        help="UTF-8 file containing an optional human-verified reference transcript.",
    )
    parser.add_argument("--output", type=Path, help="Optional path for the comparison JSON.")
    return parser


def _reference_from_args(args: argparse.Namespace) -> str | None:
    if args.reference_file is None:
        return args.reference
    try:
        return args.reference_file.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ResultFileError(f"Reference file not found: {args.reference_file}.") from error
    except OSError as error:
        raise ResultFileError(f"Could not read reference file {args.reference_file}: {error}.") from error
    except UnicodeError as error:
        raise ResultFileError(f"Reference file is not valid UTF-8: {args.reference_file}: {error}.") from error


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        comparison = compare_results(
            args.base_result,
            args.small_result,
            reference_transcript=_reference_from_args(args),
        )
    except (ResultFileError, TypeError, ValueError) as error:
        print(f"Comparison not run: {error}")
        return 2

    print(json.dumps(comparison, ensure_ascii=False, indent=2))
    if args.output:
        save_comparison(comparison, args.output)
        print(f"Saved comparison: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
