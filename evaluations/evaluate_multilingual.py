
import json

import requests
from pydantic import ValidationError

from evaluations.evaluate_intake import MODELS, evaluate_model
from evaluations.field_evaluation import (
    CORRECT,
    evaluate_critical_fields,
    summarize_field_statuses,
)
from evaluations.multilingual_tests import MULTILINGUAL_TEST_CASES
from evaluations.schemas import ComplaintExtraction


def evaluate_fields(extraction, expected):
    """Evaluate critical fields without obscuring missing/unknown values."""
    return evaluate_critical_fields(extraction, expected)


def main():
    for model in MODELS:
        print(f"\n{'=' * 60}")
        print(f"Model: {model}")

        passed_cases = 0

        for test_case in MULTILINGUAL_TEST_CASES:
            print(f"\nTest: {test_case['id']}")
            print(f"Language: {test_case['language']}")
            print(f"Complaint: {test_case['input']}")

            try:
                response = evaluate_model(
                    model,
                    test_case["input"],
                )

                parsed = json.loads(response)
                extraction = ComplaintExtraction.model_validate(parsed)

                checks = evaluate_fields(
                    extraction,
                    test_case["expected"],
                )

                print(f"Actual extraction: {extraction.model_dump()}")

                for field, status in checks.items():
                    print(f"{field}: {status}")

                if all(status == CORRECT for status in checks.values()):
                    passed_cases += 1

                print(
                    "Status summary: "
                    f"{summarize_field_statuses(checks)}"
                )

                print(f"English description: {extraction.description}")

            except (
                requests.RequestException,
                ValidationError,
                ValueError,
                KeyError,
            ) as error:
                print(f"Evaluation failed: {error}")

        print(
            f"\nFully correct extractions: "
            f"{passed_cases}/{len(MULTILINGUAL_TEST_CASES)}"
        )


if __name__ == "__main__":
    main()

