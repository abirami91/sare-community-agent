LOCATION_TEST_CASES = [
    {
        "input": "A block lift rendu naala odala",
        "expected_location": "A Block",
    },
    {
        "input": "Lift in A Block rendu naala odala",
        "expected_location": "A Block",
    },
    {
        "input": "A Block la lift rendu naala odala",
        "expected_location": "A Block",
    },
    {
        "input": "Block A lift has not worked for two days",
        "expected_location": "A Block",
    },
]