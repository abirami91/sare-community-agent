
MULTILINGUAL_TEST_CASES = [
    {
        "id": "ML001",
        "language": "Tamil (Romanized)",
        "input": "B block la lift moonu naala odala",
        "expected": {
            "category": "LIFT",
            "location": "B Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "EXACT",
                "value": 3,
                "unit": "DAYS",
                "expression": "moonu naala",
            },
        },
    },
    {
        "id": "ML002",
        "language": "Hindi (Romanized)",
        "input": "C block mein kal se paani nahi aa raha",
        "expected": {
            "category": "WATER",
            "location": "C Block",
            "issue": "NO_WATER",
            "duration": {
                "type": "RELATIVE",
                "value": None,
                "unit": None,
                "expression": "kal se",
            },
        },
    },
    {
        "id": "ML003",
        "language": "Malayalam (Romanized)",
        "input": "A block il lift pravarthikkunnilla",
        "expected": {
            "category": "LIFT",
            "location": "A Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "UNKNOWN",
                "value": None,
                "unit": None,
                "expression": None,
            },
        },
    },
    {
        "id": "ML004",
        "language": "Telugu (Romanized)",
        "input": "D block lo water ravatledu",
        "expected": {
            "category": "WATER",
            "location": "D Block",
            "issue": "NO_WATER",
            "duration": {
                "type": "UNKNOWN",
                "value": None,
                "unit": None,
                "expression": None,
            },
        },
    },
    {
        "id": "ML005",
        "language": "English",
        "input": "The lift in E Block stopped working four days ago",
        "expected": {
            "category": "LIFT",
            "location": "E Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "RELATIVE",
                "value": None,
                "unit": None,
                "expression": "four days ago",
            },
        },
    },
]
