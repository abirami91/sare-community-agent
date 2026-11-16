import pytest

from evaluations.consistency import check_consistency
from evaluations.schemas import ComplaintExtraction, Duration


@pytest.mark.parametrize(
    "duration, description, should_pass",
    [
        (
            Duration(
                type="APPROXIMATE",
                value=None,
                unit=None,
                expression="romba naala",
            ),
            "Lift has not worked for a long time",
            True,
        ),
        (
            Duration(
                type="APPROXIMATE",
                value=None,
                unit=None,
                expression="romba naala",
            ),
            "Lift is not working",
            False,
        ),
        (
            Duration(
                type="RELATIVE",
                value=None,
                unit=None,
                expression="since yesterday",
            ),
            "Lift has not worked since yesterday",
            True,
        ),
        (
            Duration(
                type="RELATIVE",
                value=None,
                unit=None,
                expression="since yesterday",
            ),
            "Lift has not worked for a long time",
            False,
        ),
        (
            Duration(
                type="UNKNOWN",
                value=None,
                unit=None,
                expression=None,
            ),
            "Water has not been available since yesterday",
            False,
        ),
        (
            Duration(
                type="APPROXIMATE",
                value=None,
                unit=None,
                expression="romba naala",
            ),
            "The lift has not worked for a long time, since yesterday",
            False,
        ),
    ],
)
def test_duration_consistency(
    duration, description, should_pass
):
    extraction = ComplaintExtraction(
        category="LIFT",
        location="B Block",
        issue="NOT_WORKING",
        duration=duration,
        description=description,
    )

    problems = check_consistency(extraction)

    assert (len(problems) == 0) == should_pass
    
def test_exact_duration_correct():
    extraction = ComplaintExtraction(
        category="LIFT",
        location="A Block",
        issue="NOT_WORKING",
        duration=Duration(
            type="EXACT",
            value=2,
            unit="DAYS",
            expression="rendu naala",
        ),
        description="The lift in A Block has not worked for two days.",
    )

    problems = check_consistency(extraction)

    assert problems == []


def test_exact_duration_incorrect():
    extraction = ComplaintExtraction(
        category="LIFT",
        location="A Block",
        issue="NOT_WORKING",
        duration=Duration(
            type="EXACT",
            value=2,
            unit="DAYS",
            expression="rendu naala",
        ),
        description="The lift in A Block has not worked for three days.",
    )

    problems = check_consistency(extraction)

    assert len(problems) > 0