from types import SimpleNamespace

from evaluations.evaluate_speech_recordings import (
    LocalModelUnavailableError,
    Recording,
    render_table,
    run_evaluation,
)


class FakeModel:
    def __init__(self, transcript=" raw transcript "):
        self.transcript = transcript
        self.calls = []

    def transcribe(self, audio_path, **kwargs):
        self.calls.append((audio_path, kwargs))
        return iter([SimpleNamespace(text=self.transcript)]), SimpleNamespace(
            language=kwargs.get("language", "auto"), language_probability=0.9
        )


def recordings(tmp_path):
    result = []
    for name, hint in (("tamil", "ta"), ("tanglish", "ta"), ("english", "en")):
        audio = tmp_path / f"{name}.m4a"
        audio.touch()
        result.append(Recording(name, audio, hint))
    return result


def test_evaluation_runs_base_and_small_with_expected_hints_and_raw_transcripts(tmp_path):
    loaded = {}

    def loader(model_name):
        loaded[model_name] = FakeModel()
        return loaded[model_name]

    evaluation = run_evaluation(recordings=recordings(tmp_path), model_loader=loader)

    assert len(evaluation["runs"]) == 6
    assert all(row["status"] == "TRANSCRIBED" for row in evaluation["runs"])
    assert all(row["transcript"] == " raw transcript " for row in evaluation["runs"])
    assert [call[1]["language"] for call in loaded["base"].calls] == ["ta", "ta", "en"]
    assert [call[1]["task"] for call in loaded["small"].calls] == ["transcribe"] * 3
    table = render_table(evaluation)
    assert "| base | tamil | ta | TRANSCRIBED |  raw transcript  |" in table
    assert "en (0.90)" in table


def test_automatic_detection_and_verified_detail_checks_are_explicit(tmp_path):
    model = FakeModel(" B Block lift is not working for two days. ")
    reference = {
        "tamil": {
            "reference_transcript": "Resident-verified source transcript.",
            "critical_details": {
                "block": ["B Block"],
                "equipment": ["lift"],
                "negation": ["not working"],
                "duration": ["two days"],
            },
        }
    }
    tamil = recordings(tmp_path)[0]

    evaluation = run_evaluation(
        recordings=[tamil],
        models=["base"],
        include_auto_detect=True,
        model_loader=lambda _model_name: model,
        references=reference,
    )

    assert [row["language_setting"] for row in evaluation["runs"]] == ["ta", "automatic_detection"]
    assert model.calls[0][1]["language"] == "ta"
    assert "language" not in model.calls[1][1]
    assert {
        name: check["status"]
        for name, check in evaluation["runs"][0]["critical_detail_checks"].items()
    } == {
        "block": "PRESENT_IN_RAW_TRANSCRIPT",
        "equipment": "PRESENT_IN_RAW_TRANSCRIPT",
        "negation": "PRESENT_IN_RAW_TRANSCRIPT",
        "duration": "PRESENT_IN_RAW_TRANSCRIPT",
    }


def test_missing_reference_and_unavailable_model_are_reported_without_a_verdict(tmp_path):
    recording = recordings(tmp_path)[0]

    evaluation = run_evaluation(
        recordings=[recording],
        models=["small"],
        model_loader=lambda _model_name: (_ for _ in ()).throw(
            LocalModelUnavailableError("Model 'small' is unavailable locally; no download was attempted")
        ),
    )

    row = evaluation["runs"][0]
    assert row["status"] == "MODEL_UNAVAILABLE"
    assert "no download was attempted" in row["error"]
    assert all(
        check["status"] == "NOT_EVALUATED" for check in row["critical_detail_checks"].values()
    )
