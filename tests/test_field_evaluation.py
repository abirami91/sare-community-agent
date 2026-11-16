from evaluations.field_evaluation import (
    CORRECT,
    INCORRECT,
    MISSING,
    NOT_EVALUATED,
    UNKNOWN,
    evaluate_critical_fields,
    summarize_field_statuses,
)
from evaluations.schemas import ComplaintExtraction


def test_critical_field_statuses_are_explicit():
    expected = {
        "category": "LIFT",
        "location": "Block B",
        "issue": "NOT_WORKING",
        "duration": {
            "type": "EXACT",
            "value": 2,
            "unit": "DAYS",
            "expression": "rendu naala",
        },
    }
    actual = {
        "category": "LIFT",
        "location": "B Block",
        "issue": None,
        "duration": {
            "type": "RELATIVE",
            "value": None,
            "unit": None,
            "expression": "rendu naala",
        },
    }

    checks = evaluate_critical_fields(actual, expected)

    assert checks["category"] == CORRECT
    assert checks["location"] == CORRECT
    assert checks["issue"] == MISSING
    assert checks["duration.type"] == INCORRECT
    assert checks["duration.value"] == MISSING
    assert checks["duration.unit"] == MISSING
    assert checks["duration.expression"] == CORRECT


def test_unscored_and_unknown_fields_are_not_marked_wrong():
    checks = evaluate_critical_fields(
        {"category": "WATER", "duration": {"type": "UNKNOWN"}},
        {"category": "WATER", "location": {"status": "UNKNOWN"}},
    )

    assert checks["category"] == CORRECT
    assert checks["location"] == UNKNOWN
    assert checks["issue"] == NOT_EVALUATED
    assert checks["duration.type"] == NOT_EVALUATED
    assert summarize_field_statuses(checks)[UNKNOWN] == 1


def test_pydantic_extraction_is_supported_and_concrete_null_is_checked():
    actual = ComplaintExtraction.model_validate(
        {
            "category": "WATER",
            "location": None,
            "issue": "NO_WATER",
            "duration": {
                "type": "UNKNOWN",
                "value": None,
                "unit": None,
                "expression": None,
            },
            "description": "Water is unavailable.",
        }
    )

    checks = evaluate_critical_fields(
        actual,
        {"location": None, "duration": {"expression": None}},
    )

    assert checks["location"] == CORRECT
    assert checks["duration.expression"] == CORRECT
