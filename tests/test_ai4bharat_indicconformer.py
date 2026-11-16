from __future__ import annotations

import builtins
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from evaluations.ai4bharat_indicconformer import (
    MODEL_ID,
    OptionalDependencyUnavailableError,
    Recording,
    build_ffmpeg_command,
    load_local_model,
    run_evaluation,
    temporary_wav,
)


def test_ffmpeg_command_constructs_16khz_mono_pcm_wav_conversion():
    command = build_ffmpeg_command("recording.m4a", "temporary.wav")

    assert command == [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        "recording.m4a",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "temporary.wav",
    ]


def test_temporary_wav_removes_its_directory_and_never_changes_source(tmp_path):
    source = tmp_path / "recording.m4a"
    source.write_bytes(b"original audio bytes")
    original_contents = source.read_bytes()
    observed: dict[str, Path] = {}

    def fake_runner(command, **kwargs):
        assert kwargs["check"] is True
        destination = Path(command[-1])
        destination.write_bytes(b"temporary wav")
        observed["directory"] = destination.parent
        return subprocess.CompletedProcess(command, 0)

    with temporary_wav(source, runner=fake_runner, temp_parent=tmp_path) as prepared:
        assert prepared.source == source
        assert prepared.wav_file.is_file()
        assert prepared.wav_file.parent == observed["directory"]

    assert not observed["directory"].exists()
    assert source.read_bytes() == original_contents


def test_missing_optional_dependency_is_clear_and_does_not_attempt_network(monkeypatch, tmp_path):
    artifact = tmp_path / "model.nemo"
    artifact.touch()
    real_import = builtins.__import__

    def deny_nemo(name, *args, **kwargs):
        if name == "nemo" or name.startswith("nemo."):
            raise ImportError("not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", deny_nemo)
    monkeypatch.delitem(sys.modules, "nemo", raising=False)

    with pytest.raises(OptionalDependencyUnavailableError, match="separate .venv-ai4bharat"):
        load_local_model(artifact)


class FakeModel:
    def __init__(self):
        self.decoders: list[str] = []

    def transcribe(self, files, **kwargs):
        assert len(files) == 1
        assert kwargs["batch_size"] == 1
        assert kwargs["language_id"] == "ta"
        self.decoders.append(self.cur_decoder)
        if self.cur_decoder == "ctc":
            assert kwargs["logprobs"] is False
            return [" raw CTC output "]
        assert "logprobs" not in kwargs
        return [" raw RNNT output "]


def test_evaluation_preserves_raw_output_and_uses_both_decoders(tmp_path):
    audio = tmp_path / "tamil.m4a"
    audio.touch()
    wav = tmp_path / "converted.wav"
    wav.touch()
    model = FakeModel()

    @contextmanager
    def fake_preparer(source):
        assert source == audio
        yield type("Prepared", (), {"wav_file": wav})()

    result = run_evaluation(
        model_file=tmp_path / "authorized-model.nemo",
        recordings=[Recording("tamil", audio, "ta")],
        model_loader=lambda _: model,
        audio_preparer=fake_preparer,
    )

    assert result["model"] == MODEL_ID
    assert model.decoders == ["ctc", "rnnt"]
    assert [(row["decoder"], row["transcript"]) for row in result["runs"]] == [
        ("ctc", " raw CTC output "),
        ("rnnt", " raw RNNT output "),
    ]
    assert all(row["status"] == "TRANSCRIBED" for row in result["runs"])
    assert all(row["critical_detail_checks"]["negation"]["status"] == "NOT_EVALUATED" for row in result["runs"])


def test_inaccessible_weights_are_reported_for_each_decoder(tmp_path):
    audio = tmp_path / "tanglish.m4a"
    audio.touch()

    result = run_evaluation(
        model_file=tmp_path / "missing.nemo",
        recordings=[Recording("tanglish", audio, "ta")],
    )

    assert [row["status"] for row in result["runs"]] == ["MODEL_UNAVAILABLE", "MODEL_UNAVAILABLE"]
    assert all("not found" in row["error"] for row in result["runs"])


def test_adapter_has_no_production_side_effect_imports():
    module = sys.modules["evaluations.ai4bharat_indicconformer"]

    assert not any(name == "app" or name.startswith("app.") for name in module.__dict__)
