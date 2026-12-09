import pytest
from evaluations.complaint_understanding.duration import normalize_duration, durations_match

@pytest.mark.parametrize('text,expected', [
    ('three days', (3, 'day')), ('1 day', (1, 'day')), ('२ दिन', (2, 'day')),
    ('இரண்டு நாட்களாக', (2, 'day')), ('दो दिन', (2, 'day')),
    ('രണ്ടു ദിവസമായി', (2, 'day')), ('రెండు రోజులు', (2, 'day')),
    ('ಎರಡು ದಿನಗಳಿಂದ', (2, 'day')), ('rendu naala', (2, 'day')),
    ('3 weeks', (3, 'week')),
])
def test_explicit_expressions(text, expected):
    assert normalize_duration(text) == expected

@pytest.mark.parametrize('text', [None, '', 'unknown', 'a few days', 'several days', 'about 2 days', '2 or 3 days', 'yesterday', '2 days ago', 'not 2 days', '2 days 3 hours', 'day'])
def test_unsafe_or_unknown_expressions_are_not_parsed(text):
    assert normalize_duration(text) is None


def test_matching_is_conservative():
    assert durations_match('three days', '3 days')
    assert durations_match(None, None)
    assert not durations_match('a few days', '3 days')
    assert not durations_match('1 week', '7 days')
    assert not durations_match(None, 'unknown')


def test_duration_metrics_count_failures_and_keep_exact_separate():
    from evaluations.complaint_understanding.runner import metrics
    def row(actual, expected, error=None):
        return {'error': error, 'predicted': {'category': None, 'location': None, 'duration': actual, 'emergency_risk': 'none', 'required_clarification': []}, 'expected': {'category': None, 'location': None, 'duration': expected, 'emergency_risk': 'none', 'required_clarification': []}, 'input_tokens': None, 'output_tokens': None, 'estimated_usd': None, 'false_assumptions': [], 'latency_ms': 1}
    result = metrics([row('three days', '3 days'), row(None, None), row(None, None, 'schema_validation')])
    assert result['duration_exact_accuracy'] == 1 / 3
    assert result['duration_normalized_accuracy'] == 2 / 3
