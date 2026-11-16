import pytest
from pydantic import ValidationError

from evaluations.schemas import Duration


def test_exact_duration():
    duration = Duration(
        type="EXACT",
        value=2,
        unit="DAYS",
        expression="rendu naala",
    )

    assert duration.value == 2
    assert duration.unit == "DAYS"


def test_exact_duration_without_value():
    with pytest.raises(ValidationError):
        Duration(
            type="EXACT",
            value=None,
            unit="DAYS",
            expression="rendu naala",
        )


def test_unknown_duration():
    duration = Duration(
        type="UNKNOWN",
        value=None,
        unit=None,
        expression=None,
    )

    assert duration.value is None


def test_unknown_duration_with_value():
    with pytest.raises(ValidationError):
        Duration(
            type="UNKNOWN",
            value=2,
            unit="DAYS",
            expression=None,
        )
def test_approximate_duration():
    duration = Duration(
        type="APPROXIMATE",
        value=None,
        unit=None,
        expression="romba naala",
    )

    assert duration.type == "APPROXIMATE"
    assert duration.expression == "romba naala"


def test_relative_duration_without_expression():
    with pytest.raises(ValidationError):
        Duration(
            type="RELATIVE",
            value=None,
            unit=None,
            expression=None,
        )