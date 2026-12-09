import asyncio
from pathlib import Path

import pytest
from fastapi import HTTPException
from app import main
from app.extraction import suggest_details


@pytest.mark.parametrize('text,category,location,duration', [
    ('B block la thanni 3 naala varla', 'WATER', 'B Block', '3 days'),
    ('பி பிளாக் தண்ணீர் மூன்று நாட்களாக வரவில்லை', 'WATER', 'B Block', '3 days'),
    ('Thanni varla', 'WATER', None, None),
    ('A block ah B block ah therila, lift vela pannala', 'LIFT', None, None),
    ('B block la the ni 3 naala varla', None, 'B Block', '3 days'),
    ('B block water and lift 2 3 naala', None, 'B Block', '2 3 naala'),
])
def test_conservative_extraction(text, category, location, duration):
    result = suggest_details(text)
    assert (result.category, result.location, result.duration_text) == (category, location, duration)


def test_voice_rejects_unsupported_language():
    for language in ('unknown',):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(main.prepare_resident_voice_intake(object(), language=language))
        assert exc.value.status_code == 422


def test_manual_language_and_reset_guards_present():
    static = Path(__file__).resolve().parents[1] / 'app/static'
    html = (static / 'index.html').read_text()
    js = (static / 'app.js').read_text()
    assert 'value="auto"' not in html
    assert 'localStorage.setItem(\'sare-language\'' in js
    assert 'current!==generation' in js
    assert "&language='+encodeURIComponent(selectedLanguage)" in js
