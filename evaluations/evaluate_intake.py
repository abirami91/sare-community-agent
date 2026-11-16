import requests
import json
from evaluations.test_cases import TEST_CASES
from pydantic import ValidationError
from evaluations.schemas import ComplaintExtraction
from evaluations.consistency import check_consistency

OLLAMA_URL = "http://localhost:11434/api/chat"

MODELS = ["qwen3:1.7b", "qwen3:4b"]

COMPLAINT = "lift b block romba naala work aagala"

PROMPT = """
You are a multilingual complaint intake assistant
for a residential community in India.

Residents may use English, Tamil, Hindi, Malayalam,
Telugu, or mixed Romanized languages.

Extract the following fields into JSON:

- category: LIFT, WATER, STREETLIGHT, ROAD, GARBAGE, OTHER
- location: building or area mentioned, or null
- issue: NOT_WORKING, NO_WATER, OTHER
- duration: a structured object containing:
    - type: EXACT, APPROXIMATE, RELATIVE, UNKNOWN
    - value: positive integer or null
    - unit: DAYS, WEEKS, MONTHS, or null
    - expression: original duration phrase or null
- description: faithful English summary

Duration rules:
- EXACT: a specific duration, such as two days or three weeks.
- APPROXIMATE: an imprecise duration, such as a long time.
- RELATIVE: a time reference, such as since yesterday.
- UNKNOWN: no duration was mentioned.

Examples:
- "rendu naala" means two days.
- "romba naala" means for a long time.
- "since yesterday" is a relative duration.

For EXACT durations, provide value, unit, and expression.
For APPROXIMATE and RELATIVE durations, provide null
for value and unit, and preserve the original expression.
For UNKNOWN durations, use null for value, unit, and expression.

Rules:
- Do not invent information.
- If location is missing, use null.
- Preserve the resident's original meaning.
- Write the description in English.
- Return only valid JSON.

Complaint:
"""

def evaluate_model(model_name, complaint):
    response = requests.post(
        OLLAMA_URL,
        json={
            "model": model_name,
            "messages": [
                {
                    "role": "user",
                    "content": PROMPT + complaint
                }
            ],
            "stream": False,
            "format": ComplaintExtraction.model_json_schema(),
            "think": False
        },
        timeout=180
    )

    response.raise_for_status()
    return response.json()["message"]["content"]

def main():
    for test_case in TEST_CASES:
        print(f"\n{'=' * 60}")
        print(f"Test: {test_case['id']}")
        print(f"Complaint: {test_case['input']}")
        print(f"Expected: {test_case['expected']}")

        for model in MODELS:
            print(f"\nModel: {model}")

            try:
                result = evaluate_model(
                    model,
                    test_case["input"]
                )

                parsed_result = json.loads(result)
                print(f"Actual: {parsed_result}")

                try:
                    validated_result = ComplaintExtraction.model_validate(
                        parsed_result
                    )
                    print("Schema validation: PASS")

                except ValidationError as error:
                    print("Schema validation: FAIL")
                    print(error)
                    continue

                expected = test_case["expected"]

                # Compare category, location and issue
                category_pass = (
                    validated_result.category == expected["category"]
                )

                actual_location = (
                    validated_result.location or ""
                ).strip().casefold()

                expected_location = (
                    expected["location"] or ""
                ).strip().casefold()

                location_pass = (
                    actual_location == expected_location
                )

                issue_pass = (
                    validated_result.issue == expected["issue"]
                )

                print(
                    f"Category: {'PASS' if category_pass else 'FAIL'}"
                )
                print(
                    f"Location: {'PASS' if location_pass else 'FAIL'}"
                )
                print(
                    f"Issue: {'PASS' if issue_pass else 'FAIL'}"
                )

                # Compare structured duration
                expected_duration = expected["duration"]
                actual_duration = validated_result.duration

                duration_checks = {
                    "type": (
                        actual_duration.type
                        == expected_duration["type"]
                    ),
                    "value": (
                        actual_duration.value
                        == expected_duration["value"]
                    ),
                    "unit": (
                        actual_duration.unit
                        == expected_duration["unit"]
                    ),
                    "expression": (
                        (actual_duration.expression or "").strip().casefold()
                        == (expected_duration["expression"] or "").strip().casefold()
                    ),
                }

                for field, passed in duration_checks.items():
                    print(
                        f"Duration {field}: "
                        f"{'PASS' if passed else 'FAIL'}"
                    )

                # Check English description consistency
                problems = check_consistency(validated_result)

                if problems:
                    print("Description consistency: FAIL")
                    for problem in problems:
                        print(f"  - {problem}")
                else:
                    print("Description consistency: PASS")

            except (
                requests.RequestException,
                ValueError,
                KeyError,
            ) as error:
                print(f"Evaluation error: {error}")

if __name__ == "__main__":
    main()
