import json
from types import SimpleNamespace

import pytest

from evaluations import test_speech


class FakeModel:
    def transcribe(self, audio_path, **kwargs):
        assert kwargs["task"] == "transcribe"
        assert kwargs["vad_filter"] is True
        return (
            iter([SimpleNamespace(text=" raw "), SimpleNamespace(text="transcript")]),
            SimpleNamespace(language="ta", language_probability=0.91),
        )


def test_transcribe_audio_preserves_raw_transcript(tmp_path):
    audio = tmp_path / "sample.wav"
    audio.touch()

    result = test_speech.transcribe_audio(
        "base", audio, model_loader=lambda name: FakeModel()
    )

    assert result["transcript"] == " raw transcript"
    assert result["detected_language"] == "ta"
    assert result["language_probability"] == 0.91
    assert result["inference_seconds"] >= 0
    assert set(result) == {
        "model",
        "audio_file",
        "detected_language",
        "language_probability",
        "transcript",
        "inference_seconds",
    }
    assert result["model"] == "base"
    assert result["audio_file"] == str(audio)


def test_missing_audio_does_not_load_model(tmp_path):
    with pytest.raises(FileNotFoundError, match="Audio file not found"):
        test_speech.transcribe_audio(
            "base", tmp_path / "missing.wav", model_loader=lambda name: pytest.fail("loaded")
        )


def test_main_reports_missing_audio(tmp_path, capsys):
    exit_code = test_speech.main(["--model", "base", "--audio", str(tmp_path / "missing.wav")])

    assert exit_code == 2
    assert "Benchmark not run: Audio file not found" in capsys.readouterr().out


def test_parser_accepts_documented_model_audio_and_output_options(tmp_path):
    output = tmp_path / "result.json"

    args = test_speech.build_parser().parse_args(
        ["--model", "small", "--audio", "sample.wav", "--output", str(output)]
    )

    assert args.model == "small"
    assert str(args.audio) == "sample.wav"
    assert args.output == output


def test_main_reports_model_loading_or_decode_errors(monkeypatch, tmp_path, capsys):
    audio = tmp_path / "sample.wav"
    audio.touch()

    def fail_transcription(*_args, **_kwargs):
        raise RuntimeError("model cache is unavailable")

    monkeypatch.setattr(test_speech, "transcribe_audio", fail_transcription)

    exit_code = test_speech.main(["--model", "base", "--audio", str(audio)])

    assert exit_code == 1
    assert "audio decoding or transcription failed: model cache is unavailable" in capsys.readouterr().out


def test_save_result_serializes_json(tmp_path):
    output = tmp_path / "results" / "base.json"
    expected = {"model": "base", "transcript": " unchanged ", "inference_seconds": 1.25}

    test_speech.save_result(expected, output)

    assert json.loads(output.read_text(encoding="utf-8")) == expected
