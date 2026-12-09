"""Deterministic maintenance call content and telephone provider contracts."""
from dataclasses import dataclass
import json
import os
import re
from typing import Protocol

DEFAULT_ROLES = {
    'WATER': 'Water maintenance', 'LIFT': 'Lift technician',
    'ELECTRICAL': 'Electrician', 'PLUMBING': 'Plumber',
    'CLEANLINESS': 'Housekeeping', 'GARBAGE': 'Housekeeping',
    'STREETLIGHT': 'Electrical maintenance', 'STREET_LIGHT': 'Electrical maintenance',
    'ROAD': 'Civil maintenance', 'SECURITY': 'Community administrator',
    'OTHER': 'Community administrator',
}
LABELS = {'WATER': ('water supply', 'குடிநீர்'), 'LIFT': ('lift', 'மின்தூக்கி'),
          'ELECTRICAL': ('electrical', 'மின்சாரம்'), 'PLUMBING': ('plumbing', 'குழாய்'),
          'CLEANLINESS': ('cleanliness', 'தூய்மை'), 'GARBAGE': ('garbage', 'குப்பை'),
          'STREETLIGHT': ('street light', 'தெருவிளக்கு'), 'STREET_LIGHT': ('street light', 'தெருவிளக்கு'),
          'ROAD': ('road', 'சாலை'), 'SECURITY': ('security', 'பாதுகாப்பு'),
          'OTHER': ('community', 'சமூக')}

# Conservative server-side routine-routing screen; independent of Gemini and browser.
HAZARD = re.compile(r'fire|flame|smoke|burning|\baag\b|dhua|neruppu|pugai|\bthee\b|തീ|പുക|தீ|புகை|आग|धुआ|మంట|పొగ|ಬೆಂಕಿ|ಹೊಗೆ|gas.{0,15}(leak|smell|kasivu)|गैस|வாயு கசிவு|ഗ്യാസ്|గ్యాస్|ಅನಿಲ|electric shock|electrocut|sparking|live wire|current adikk|करंट|மின்சாரம்.{0,15}தாக்க|ഷോക്ക്|విద్యుత్ షాక్|ವಿದ್ಯುತ್ షಾಕ್|trapped|stuck|फंस|अटक|சிக்க|மாட்டி|കുടുങ്ങ|చిక్క|ಸಿಲುಕ|unconscious|not breathing|heart attack|chest pain|bleeding|medical emergency|बेहोश|सांस नहीं|நினைவிழ|மூச்சு.{0,8}இல்லை|ബോധമില്ല|ശ്വാസമില്ല|స్పృహ లేదు|ಉಸಿರಾಡುತ್ತಿಲ್ಲ|attack|violence|assault|knife|हमला|தாக்குகிற|கத்தி|ആക്രമ|దాడి|ಹಲ್ಲೆ', re.I)


def routine_safe(*texts):
    return not any(HAZARD.search(str(text or '')) for text in texts)


def assignment(category):
    roles = dict(DEFAULT_ROLES)
    raw = os.getenv('SARE_MAINTENANCE_ROLES_JSON', '').strip()
    if raw:
        try:
            custom = json.loads(raw)
            if isinstance(custom, dict):
                roles.update({str(k).upper(): v.strip() for k, v in custom.items()
                              if isinstance(v, str) and v.strip() and len(v) <= 100})
        except (ValueError, TypeError):
            pass
    return roles.get(str(category or '').upper(), roles['OTHER'])


def message(complaint, language='english'):
    category = str(complaint.get('category') or 'OTHER').upper()
    label = LABELS.get(category, LABELS['OTHER'])
    # Location is untrusted text; include only a recognized block identifier.
    raw_location = str(complaint.get('location') or complaint.get('block') or '')
    match = re.fullmatch(r'\s*([A-Za-z])\s*(?:-\s*)?block\s*', raw_location, re.I)
    block = match.group(1).upper() if match else None
    duration = str(complaint.get('reported_duration_text') or '').strip()
    duration_match = re.fullmatch(r'(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\s+days?', duration, re.I)
    duration_value = (duration_match.group(1) + ('–' + duration_match.group(2) if duration_match.group(2) else '')) if duration_match else None
    if language == 'tamil':
        place = f' {block} பிளாக்கில்' if block else ''
        duration_sentence = f' இது {duration_value} நாட்களாக இருப்பதாக தெரிவிக்கப்பட்டுள்ளது.' if duration_value else ''
        return f'வணக்கம், இது SARE சமூக உதவியாளர். {label[1]} தொடர்பான புகார்{place} பதிவு செய்யப்பட்டுள்ளது.{duration_sentence} தயவுசெய்து விசாரிக்கவும்.'
    place = f' in {block} Block' if block else ''
    duration_sentence = f' The issue has been reported for {duration_value} days.' if duration_value else ''
    return f'Hello, this is the SARE Community Assistant. A {label[0]} complaint has been registered{place}.{duration_sentence} Please investigate the issue.'


@dataclass(frozen=True)
class CallResult:
    status: str
    provider: str
    detail: str | None = None
    provider_call_id: str | None = None


class TelephoneProvider(Protocol):
    def call(self, spoken_message: str) -> CallResult: ...


class MockTelephoneProvider:
    def __init__(self, outcome=None):
        self.outcome = outcome or os.getenv('SARE_MOCK_CALL_OUTCOME', 'completed').lower()

    def call(self, spoken_message):
        outcomes = {'completed': 'COMPLETED', 'no_answer': 'NO_ANSWER', 'failed': 'FAILED'}
        if self.outcome not in outcomes:
            return CallResult('FAILED', 'mock', 'Invalid mock outcome configuration')
        return CallResult(outcomes[self.outcome], 'mock', 'Simulated outcome; no call was placed')
