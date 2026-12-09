"""Conservative normalization of standalone, explicit duration expressions."""
import re
import unicodedata
from evaluations.field_evaluation import normalize_text

NUMBERS = {
    'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10,
    'ஒரு': 1, 'ஒன்று': 1, 'இரண்டு': 2, 'மூன்று': 3, 'நான்கு': 4, 'ஐந்து': 5,
    'एक': 1, 'दो': 2, 'तीन': 3, 'चार': 4, 'पांच': 5, 'पाँच': 5,
    'ഒരു': 1, 'രണ്ട്': 2, 'രണ്ടു': 2, 'മൂന്ന്': 3,
    'ఒక': 1, 'రెండు': 2, 'మూడు': 3,
    'ಒಂದು': 1, 'ಎರಡು': 2, 'ಮೂರು': 3,
    'oru': 1, 'rendu': 2, 'moonru': 3, 'moonu': 3,
}
UNITS = {
    'hour': 'hour', 'hours': 'hour', 'day': 'day', 'days': 'day', 'week': 'week', 'weeks': 'week', 'month': 'month', 'months': 'month', 'year': 'year', 'years': 'year',
    'நாள்': 'day', 'நாட்கள்': 'day', 'நாட்களாக': 'day', 'दिन': 'day', 'दिनों': 'day',
    'ദിവസം': 'day', 'ദിവസങ്ങൾ': 'day', 'ദിവസമായി': 'day',
    'రోజు': 'day', 'రోజులు': 'day', 'రోజులుగా': 'day',
    'ದಿನ': 'day', 'ದಿನಗಳು': 'day', 'ದಿನಗಳಿಂದ': 'day', 'naal': 'day', 'naala': 'day', 'nala': 'day',
}


def normalize_duration(value):
    """Return (quantity, unit) only for an unambiguous whole expression.

    Unknown, vague, approximate, relative and compound expressions return None.
    Calendar units remain distinct; no conversion between months, weeks or days.
    """
    if not isinstance(value, str):
        return None
    text = normalize_text(unicodedata.normalize('NFC', value))
    match = re.fullmatch(r'(\S+)\s+(\S+)', text, re.UNICODE)
    if not match:
        return None
    number, unit = match.groups()
    quantity = int(number) if number.isdecimal() else NUMBERS.get(number)
    canonical_unit = UNITS.get(unit)
    return (quantity, canonical_unit) if quantity is not None and canonical_unit else None


def durations_match(actual, expected):
    if actual == expected:
        return True
    left, right = normalize_duration(actual), normalize_duration(expected)
    return left is not None and left == right
