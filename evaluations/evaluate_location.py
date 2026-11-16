
import json

from pydantic import ValidationError

from evaluations.evaluate_intake import MODELS, evaluate_model
from evaluations.location_tests import LOCATION_TEST_CASES
from evaluations.location_validator import (
    check_location_agreement,
    normalize_location,
)
from evaluations.schemas import ComplaintExtraction


def main():
    for model in MODELS:
        print(f"\n{'=' * 50}")
        print(f"Model: {model}")

        passed = 0

        for test_case in LOCATION_TEST_CASES:
            complaint = test_case["input"]

            try:
                # Step 1: Get the LLM response
                result = evaluate_model(model, complaint)
                parsed = json.loads(result)

                # Step 2: Validate the response schema
                extraction = ComplaintExtraction.model_validate(parsed)

                # Step 3: Check agreement with deterministic extraction
                agreement = check_location_agreement(
                    complaint,
                    extraction.location,
                )

                print(f"\nComplaint: {complaint}")
                print(f"Location agreement: {agreement}")

                if agreement != "MATCH":
                    print("Location verification required: YES")
                else:
                    print("Location verification required: NO")

                # Step 4: Compare against expected location
                actual = normalize_location(extraction.location)

                expected = normalize_location(
                    test_case["expected_location"]
                )

                success = actual == expected

                if success:
                    passed += 1

                print(f"Extracted location: {extraction.location}")
                print(
                    f"Expected location: {test_case['expected_location']}"
                )
                print(f"Result: {'PASS' if success else 'FAIL'}")

            except (ValidationError, ValueError, KeyError) as error:
                print(f"\nComplaint: {complaint}")
                print(f"Result: FAIL — {error}")

        print(
            f"\nLocation accuracy: "
            f"{passed}/{len(LOCATION_TEST_CASES)}"
        )


if __name__ == "__main__":
    main()
