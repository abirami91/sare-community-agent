TEST_CASES = [
    {
        "id": "TC001",
        "input": "lift b block romba naala work aagala",
        "expected": {
            "category": "LIFT",
            "location": "B Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "APPROXIMATE",
                "value": None,
                "unit": None,
                "expression": "romba naala",
            },
        },
    },
    {
        "id": "TC002",
        "input": "The lift in B Block has not been working since yesterday",
        "expected": {
            "category": "LIFT",
            "location": "B Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "RELATIVE",
                "value": None,
                "unit": None,
                "expression": "since yesterday",
            },
        },
    },
    {
        "id": "TC003",
        "input": "C block mein paani nahi aa raha",
        "expected": {
            "category": "WATER",
            "location": "C Block",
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
        "id": "TC004",
        "input": "A block lift rendu naala odala",
        "expected": {
            "category": "LIFT",
            "location": "A Block",
            "issue": "NOT_WORKING",
            "duration": {
                "type": "EXACT",
                "value": 2,
                "unit": "DAYS",
                "expression": "rendu naala",
            },
        },
    },
]