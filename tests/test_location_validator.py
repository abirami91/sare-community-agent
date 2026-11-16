import pytest

from evaluations.location_validator import check_location_agreement


@pytest.mark.parametrize(
    "complaint, llm_location, expected",
    [
        ("A block lift rendu naala odala", None, "MISMATCH"),
        ("A block lift rendu naala odala", "block", "MISMATCH"),
        ("A block lift rendu naala odala", "A Block", "MATCH"),
        ("Block A lift has stopped", "A Block", "MATCH"),
        ("C block mein paani nahi aa raha", "B Block", "MISMATCH"),
        ("The lift is not working", None, "UNVERIFIED"),
    ],
)
def test_location_agreement(complaint, llm_location, expected):
    result = check_location_agreement(complaint, llm_location)

    assert result == expected