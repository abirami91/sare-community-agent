import json

import pytest

from evaluations.compare_speech_results import (
    ResultFileError,
    compare_results,
    main,
    normalize_for_metrics,
)


def _write_result(tmp_path, name, *, model, audio_file="Sare_voice.wav", transcript="raw text"):
    path = tmp_path / name
    path.write_text(
        json.dumps(
            {
                "model": model,
                "audio_file": audio_file,
                "detected_language": "ta",
                "language_probability": 0.91,
                "transcript": transcript,
                "inference_seconds": 1.25,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_comparison_without_reference_is_explicitly_not_evaluated(tmp_path):
    base = _write_result(tmp_path, "base.json", model="base", transcript=" raw Base ")
    small = _write_result(tmp_path, "small.json", model="small", transcript=" raw Small ")

    comparison = compare_results(base, small)

    assert comparison["comparison_status"] == "COMPARABLE"
    assert comparison["results"]["base"]["transcript"] == " raw Base "
    assert comparison["results"]["small"]["transcript"] == " raw Small "
    assert comparison["raw_benchmark_results"]["base"]["audio_file"] == "Sare_voice.wav"
    assert comparison["raw_benchmark_results"]["small"]["transcript"] == " raw Small "
    assert comparison["accuracy"]["status"] == "NOT_EVALUATED"
    assert comparison["accuracy"]["base"] is None
    assert comparison["accuracy"]["small"] is None


def test_comparison_reports_metrics_only_for_a_supplied_reference(tmp_path):
    base = _write_result(tmp_path, "base.json", model="base", transcript=" HELLO   world ")
    small = _write_result(tmp_path, "small.json", model="small", transcript="hello there")

    comparison = compare_results(base, small, reference_transcript="hello world")

    assert comparison["accuracy"]["status"] == "EVALUATED"
    assert comparison["accuracy"]["base"]["word_error_rate"] == 0
    assert comparison["accuracy"]["base"]["character_error_rate"] == 0
    assert comparison["accuracy"]["small"]["word_edit_distance"] == 1
    assert comparison["accuracy"]["small"]["word_error_rate"] == 0.5
    assert "critical-field preservation" in comparison["accuracy"]["note"]


def test_comparison_detects_mismatched_audio_paths(tmp_path):
    base = _write_result(tmp_path, "base.json", model="base", audio_file="one.wav")
    small = _write_result(tmp_path, "small.json", model="small", audio_file="two.wav")

    comparison = compare_results(base, small, reference_transcript="verified words")

    assert comparison["comparison_status"] == "DIFFERENT_AUDIO"
    assert comparison["same_recording"] is False
    assert comparison["audio_files"] == {"base": "one.wav", "small": "two.wav"}
    assert comparison["accuracy"]["status"] == "NOT_EVALUATED"
    assert comparison["accuracy"]["base"] is None
    assert "different audio paths" in comparison["accuracy"]["note"]


def test_comparison_rejects_malformed_saved_result(tmp_path):
    base = tmp_path / "base.json"
    base.write_text('{"model": "base"}', encoding="utf-8")
    small = _write_result(tmp_path, "small.json", model="small")

    with pytest.raises(ResultFileError, match="missing required field"):
        compare_results(base, small)


def test_comparison_rejects_invalid_json_and_blank_reference(tmp_path):
    base = tmp_path / "base.json"
    base.write_text("not json", encoding="utf-8")
    small = _write_result(tmp_path, "small.json", model="small")

    with pytest.raises(ResultFileError, match="Malformed JSON"):
        compare_results(base, small)

    valid_base = _write_result(tmp_path, "valid-base.json", model="base")
    with pytest.raises(ValueError, match="non-whitespace"):
        compare_results(valid_base, small, reference_transcript=" \t\n ")


def test_normalization_is_unicode_case_and_whitespace_only():
    assert normalize_for_metrics("  ＨELLO\tWORLD  ") == "hello world"
    assert normalize_for_metrics("Lift, not working!") == "lift, not working!"


def test_cli_reads_verified_reference_from_local_file(tmp_path):
    base = _write_result(tmp_path, "base.json", model="base", transcript="lift down")
    small = _write_result(tmp_path, "small.json", model="small", transcript="lift is down")
    reference = tmp_path / "verified-reference.txt"
    reference.write_text("lift is down", encoding="utf-8")
    output = tmp_path / "comparison.json"

    assert (
        main(
            [
                "--base-result",
                str(base),
                "--small-result",
                str(small),
                "--reference-file",
                str(reference),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["accuracy"]["small"]["word_error_rate"] == 0
