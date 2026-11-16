
"""Repeatable, evaluation-only Faster-Whisper benchmark.

The transcript returned by this module is the raw concatenation of Whisper
segments. It is intentionally not translated, corrected, or normalized.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Callable, Sequence


SUPPORTED_MODELS = ("base", "small")


def load_model(model_name: str) -> Any:
    """Load a CPU/int8 Faster-Whisper model using its normal local cache."""
    # Import lazily so test collection and missing-file handling do not require
    # Faster-Whisper (or trigger model resolution).
    from faster_whisper import WhisperModel

    return WhisperModel(model_name, device="cpu", compute_type="int8")


def transcribe_audio(
    model_name: str,
    audio_path: str | Path,
    *,
    model_loader: Callable[[str], Any] = load_model,
) -> dict[str, Any]:
    """Run one transcription and return JSON-safe benchmark data.

    ``model_loader`` is injectable so the benchmark can be unit-tested without
    downloading a model or decoding audio.
    """
    if model_name not in SUPPORTED_MODELS:
        supported = ", ".join(SUPPORTED_MODELS)
        raise ValueError(f"Unsupported model {model_name!r}; choose one of: {supported}.")

    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Audio file not found: {path}. Pass a readable .wav or other FFmpeg-supported audio file."
        )

    model = model_loader(model_name)
    started = time.perf_counter()
    segments, info = model.transcribe(
        str(path),
        beam_size=5,
        task="transcribe",
        vad_filter=True,
        initial_prompt="பி பிளாக், லிஃப்ட், தண்ணீர், மின்சாரம்",
    )
    # Faster-Whisper yields segments lazily. Consume them inside the timing
    # window, and preserve their text exactly as supplied by the model.
    transcript = "".join(segment.text for segment in segments)
    inference_seconds = time.perf_counter() - started

    return {
        "model": model_name,
        "audio_file": str(path),
        "detected_language": getattr(info, "language", None),
        "language_probability": getattr(info, "language_probability", None),
        "transcript": transcript,
        "inference_seconds": inference_seconds,
    }


def save_result(result: dict[str, Any], output_path: str | Path) -> None:
    """Save an explicitly requested benchmark result as UTF-8 JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, choices=SUPPORTED_MODELS)
    parser.add_argument("--audio", required=True, type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional path to save machine-readable JSON results.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = transcribe_audio(args.model, args.audio)
    except FileNotFoundError as error:
        print(f"Benchmark not run: {error}")
        return 2
    except Exception as error:
        print(
            f"Benchmark failed for {args.audio}: audio decoding or transcription failed: {error}"
        )
        return 1

    print(f"Detected language: {result['detected_language']}")
    probability = result["language_probability"]
    if isinstance(probability, (int, float)):
        print(f"Language probability: {probability:.2f}")
    else:
        print("Language probability: unavailable")
    print(f"Inference time: {result['inference_seconds']:.2f}s")
    print("\nRaw transcript:")
    print(result["transcript"])

    if args.output:
        save_result(result, args.output)
        print(f"Saved result: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
