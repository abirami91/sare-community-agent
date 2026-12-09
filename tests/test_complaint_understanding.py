import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from evaluations.complaint_understanding.schema import GoldenCase, ComplaintUnderstanding
from evaluations.complaint_understanding.gemini_adapter import OfflineGeminiAdapter
from evaluations.complaint_understanding.runner import evaluate, metrics

DATA = Path('evaluations/complaint_understanding/golden_dataset.json')


def test_golden_dataset_is_reviewable_and_disjoint():
    cases = [GoldenCase.model_validate(x) for x in json.loads(DATA.read_text())]
    assert len(cases) == len({c.id for c in cases}) == 100
    assert {c.language for c in cases} == {'english', 'tamil', 'hindi', 'malayalam', 'telugu', 'kannada', 'code_mixed'}
    assert {c.split for c in cases} == {'development', 'held_out'}
    assert not ({c.text for c in cases if c.split == 'development'} & {c.text for c in cases if c.split == 'held_out'})
    assert all(set(c.expected.required_clarification) == {field for field in ('category','location') if getattr(c.expected, field) is None} for c in cases)


def test_mock_adapter_is_offline_and_strict():
    with pytest.raises(RuntimeError):
        OfflineGeminiAdapter().understand('test')
    adapter = OfflineGeminiAdapter(lambda text: {'emergency_risk': 'none', 'category': None, 'required_clarification': ['category', 'location']})
    assert adapter.understand('test').location is None
    with pytest.raises(ValidationError):
        ComplaintUnderstanding.model_validate({'emergency_risk': 'none', 'register_complaint': True})


def test_runner_uses_real_extraction_and_emergency_layer():
    case = GoldenCase.model_validate({'id':'1','split':'held_out','language':'english','text':'B Block lift is broken for 2 days','expected':{'category':'LIFT','location':'B Block','duration':'2 days','emergency_risk':'none','required_clarification':[]}})
    results = evaluate([case])
    assert results[0]['predicted'] == case.expected.model_dump()
    assert metrics(results)['category_accuracy'] == 1


def test_recovery_does_not_store_tracking_code():
    script = Path('app/static/app.js').read_text()
    assert "sessionStorage.setItem(storageKey" in script
    assert "input:safeState==='welcome'?'':$('input').value" in script
    assert "'track_id'].includes(state)" in script
    assert 'sessionStorage.removeItem(storageKey)' in script
