import re

def check_consistency(extraction):
    problems = []

    duration = extraction.duration
    description = extraction.description.casefold()

    long_time_phrases = [
        "long time",
        "many days",
        "several days",
        "for weeks",
        "for months",
    ]

    if duration.type == "APPROXIMATE":
        if not any(
            phrase in description
            for phrase in long_time_phrases
        ):
            problems.append(
                "Approximate duration missing from description"
            )

        if "yesterday" in description:
            problems.append(
                "Description contains an unexpected relative duration"
            )

    elif duration.type == "RELATIVE":
        if "yesterday" not in description:
            problems.append(
                "Relative duration missing from description"
            )

    elif duration.type == "UNKNOWN":
        duration_phrases = long_time_phrases + ["yesterday"]

        if any(
            phrase in description
            for phrase in duration_phrases
        ):
            problems.append(
                "Description mentions a duration, "
                "but structured duration is UNKNOWN"
            )
    elif duration.type == "EXACT":
        number_words = {
            1: "one",
            2: "two",
            3: "three",
            4: "four",
            5: "five",
            6: "six",
            7: "seven",
            8: "eight",
            9: "nine",
            10: "ten",
        }

        unit_words = {
            "DAYS": "day",
            "WEEKS": "week",
            "MONTHS": "month",
        }

        expected_value = duration.value
        expected_unit = unit_words[duration.unit]

        # Recognize durations such as "2 days" or "three days"
        pattern = (
            r"\b(\d+|one|two|three|four|five|six|seven|"
            r"eight|nine|ten)\s+(day|days|week|weeks|month|months)\b"
        )

        matches = re.findall(pattern, description)

        expected_number = str(expected_value)
        expected_word = number_words.get(expected_value)

        valid_numbers = {expected_number}
        if expected_word:
            valid_numbers.add(expected_word)

        if not matches:
            problems.append(
                "Exact duration missing from description"
            )
        elif not any(
            number in valid_numbers
            and unit.rstrip("s") == expected_unit
            for number, unit in matches
        ):
            problems.append(
                "Exact duration does not match description"
            )

    return problems