"""Deterministic comparison of critical complaint fields.

This module evaluates downstream extraction only. Speech-to-text quality is
evaluated separately by ``evaluations.test_speech`` against a human-verified
reference transcript.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from evaluations.location_validator import normalize_location


CORRECT = "CORRECT"
INCORRECT = "INCORRECT"
MISSING = "MISSING"
NOT_EVALUATED = "NOT_EVALUATED"
UNKNOWN = "UNKNOWN"

FIELD_STATUSES = (CORRECT, INCORRECT, MISSING, NOT_EVALUATED, UNKNOWN)
_UNKNOWN_MARKER = {"status": UNKNOWN}


def normalize_text(value: Any) -> str:
    """Apply the documented low-risk normalization policy for text fields."""
    return " ".join(str(value).strip().casefold().split())


def _get_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value.model_dump() if hasattr(value, "model_dump") else value
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _is_unknown_marker(value: Any) -> bool:
    return value == _UNKNOWN_MARKER


def _values_match(field: str, actual: Any, expected: Any) -> bool:
    if field == "location":
        return normalize_location(actual) == normalize_location(expected)
    if field == "duration.expression":
        return normalize_text(actual) == normalize_text(expected)
    return actual == expected


def evaluate_critical_fields(
    actual: Any,
    expected: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Return a status for every critical extraction field.

    An omitted expected field is ``NOT_EVALUATED``. An explicit
    ``{"status": "UNKNOWN"}`` expected value is ``UNKNOWN``; it records that
    the evaluator lacks ground truth and deliberately does not score output.
    ``None`` remains a concrete expected value, allowing tests to check that a
    field was correctly left empty.
    """
    fields = (
        "category",
        "location",
        "issue",
        "duration.type",
        "duration.value",
        "duration.unit",
        "duration.expression",
    )
    expected = expected or {}
    checks: dict[str, str] = {}

    for field in fields:
        has_expected, expected_value = _get_path(expected, field)
        has_actual, actual_value = _get_path(actual, field)
        if not has_expected:
            checks[field] = NOT_EVALUATED
        elif _is_unknown_marker(expected_value):
            checks[field] = UNKNOWN
        elif not has_actual or actual_value is None and expected_value is not None:
            checks[field] = MISSING
        elif _values_match(field, actual_value, expected_value):
            checks[field] = CORRECT
        else:
            checks[field] = INCORRECT
    return checks


def summarize_field_statuses(checks: Mapping[str, str]) -> dict[str, int]:
    """Count statuses without collapsing them into an unexplained score."""
    counts = Counter(checks.values())
    return {status: counts.get(status, 0) for status in FIELD_STATUSES}
