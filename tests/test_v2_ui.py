import json
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / 'app' / 'static'


def detect(text):
    script = "const e=require(process.argv[1]); process.stdout.write(e.detect(process.argv[2]));"
    return subprocess.check_output(['node', '-e', script, str(STATIC / 'emergency.js'), text], text=True)


@pytest.mark.parametrize('text', ['தீ மற்றும் புகை', 'आग और धुआं', 'തീയും പുകയും', 'మంట మరియు పొగ', 'ಬೆಂಕಿ ಮತ್ತು ಹೊಗೆ', 'lift la stuck inside', 'gas leak in kitchen', 'electric shock', 'someone is unconscious', 'person under attack'])
def test_emergency_detection(text):
    assert detect(text) == 'suspected'


@pytest.mark.parametrize('text', ['lift is broken', 'water is leaking', 'light not working'])
def test_routine_complaints(text):
    assert detect(text) == 'none'


@pytest.mark.parametrize('text', ['no fire', 'there was fire yesterday'])
def test_ambiguous_emergencies(text):
    assert detect(text) == 'ambiguous'


def test_interface_languages_sos_and_no_duplicate_prompt():
    html = (STATIC / 'index.html').read_text()
    js = (STATIC / 'app.js').read_text()
    for lang in ('english', 'tamil', 'hindi', 'malayalam', 'telugu', 'kannada'):
        assert f'value="{lang}"' in html
        assert f'{lang}:' in js
    assert "$('sos').onclick=()=>emergency()" in js
    assert "a.href='tel:112'" in js
    assert "if(state==='welcome'){state='complaint';buttons([]);}" in js
    assert "encodeURIComponent(selectedLanguage)" in js


def test_code_mixed_negation_remains_cautious_and_other_danger_is_not_suppressed():
    text = 'A block ah B block ah nu sure illa. Lift vela pannala; romba naala problem irukku. Yaarum lift la stuck illa, please technician anuppunga.'
    assert detect(text) == 'ambiguous'
    assert detect(text + ' gas leak') == 'suspected'
    assert detect('fire alarm is broken') == 'ambiguous'
    assert detect('fire alarm is broken and gas leak') == 'suspected'
