"""Conservative, deterministic hints for the resident complaint review flow.

This module deliberately does not translate, call a model, or fill in facts
that are not plainly present in the resident's text.  It is a small extension
point for future language-specific and code-mixed rules.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
import unicodedata


EXTRACTION_VERSION = "resident-rules-v1"

CATEGORY_ISSUES = {
    "WATER": "NO_WATER",
    "LIFT": "LIFT_NOT_WORKING",
    "ELECTRICAL": "ELECTRICAL_ISSUE",
    "PLUMBING": "PLUMBING_ISSUE",
    "CLEANLINESS": "CLEANLINESS_ISSUE",
    "SECURITY": "SECURITY_ISSUE",
    "OTHER": "OTHER_ISSUE",
}

# These are intentionally precise complaint words rather than broad topic
# classifiers.  Add verified phrases here when extending another language.
CATEGORY_PATTERNS = {
    "WATER": (
        r"\bwater\b", r"\bpani\b(?=.{0,50}\b(?:nahin|nahi)\b)", r"\bthanni\b", r"\bthanneer\b", r"தண்ணீர்", r"தண்ணி", r"నీరు", r"വെള്ളം", r"पानी", r"ನೀರು",
    ),
    "LIFT": (r"\blift\b", r"\belevator\b", r"லிஃப்ட்", r"లిఫ్ట్", r"ലിഫ്റ്റ്", r"लिफ्ट", r"ಲಿಫ್ಟ್"),
    "ELECTRICAL": (
        r"\belectric(?:ity|al)?\b", r"\bpower\b", r"\bcurrent\b", r"மின்சாரம்", r"విద్యుత్", r"വൈദ്യുതി", r"बिजली", r"ವಿದ್ಯುತ್",
    ),
    "PLUMBING": (r"\bplumb(?:ing)?\b", r"\bdrain(?:age)?\b", r"\bleak(?:ing)?\b", r"கசிவு", r"ചോർച്ച", r"लीक", r"ಸೋರಿಕೆ"),
    "CLEANLINESS": (r"\bgarbage\b", r"\brubbish\b", r"\bclean(?:ing|liness)?\b", r"குப்பை", r"മാലിന്യം", r"कचरा", r"ಕಸ"),
    "SECURITY": (r"\bsecurity\b", r"\bgate\b", r"\bguard\b", r"பாதுகாப்ப", r"സുരക്ഷ", r"सुरक्षा", r"ಭದ್ರತೆ"),
}

BLOCK_PATTERNS = (
    ("A Block", (r"\ba\s*-?\s*block\b", r"\ba\s*-?\s*பிளாக்", r"ஏ\s*-?\s*பிளாக்", r"\ba\s*-?\s*ब्लॉक", r"\ba\s*-?\s*ബ്ലോക്ക്", r"\ba\s*-?\s*బ్లాక్", r"\ba\s*-?\s*ಬ್ಲಾಕ್")),
    ("B Block", (r"\bb\s*-?\s*block\b", r"\bb\s*-?\s*பிளாக்", r"பி\s*-?\s*பிளாக்", r"\bb\s*-?\s*ब्लॉक", r"\bb\s*-?\s*ബ്ലോക്ക്", r"\bb\s*-?\s*బ్లాక్", r"\bb\s*-?\s*ಬ್ಲಾಕ್")),
    ("C Block", (r"\bc\s*-?\s*block\b", r"\bc\s*-?\s*பிளாக்", r"சி\s*-?\s*பிளாக்", r"\bc\s*-?\s*ब्लॉक", r"\bc\s*-?\s*ബ്ലോക്ക്", r"\bc\s*-?\s*బ్లాక్", r"\bc\s*-?\s*ಬ್ಲಾಕ್")),
)

DURATION_PATTERNS = (
    (r"\b(?:for|since)?\s*(one|1)\s+day\b", "1 day"),
    (r"\b(?:for|since)?\s*(two|2)\s+days\b", "2 days"),
    (r"\b(?:for|since)?\s*(three|3)\s+days\b", "3 days"),
    (r"\b(?:for|since)?\s*(four|4)\s+days\b", "4 days"),
    (r"\b(?:for|since)?\s*(five|5)\s+days\b", "5 days"),
    (r"\b(?:for|since)?\s*(\d+)\s+days?\b", None),
    (r"(?<![\w.])3\s*நாளா", "3 days"),
    (r"(?<![\w.])3\s+din\b", "3 days"),
    (r"இரண்டு\s*நாட்களாக", "2 days"),
    (r"மூன்று\s*நாட்களாக", "3 days"),
    (r"\b(?:rendu|2)\s*(?:naal(?:a|aga)?|nala)\b", "2 days"),
    (r"\b(?:moonu|3)\s*(?:naal(?:a|aga)?|nala)\b", "3 days"),
)


@dataclass(frozen=True)
class ResidentSuggestions:
    category: str | None
    location: str | None
    duration_text: str | None
    category_status: str
    location_status: str
    duration_status: str
    extraction_version: str = EXTRACTION_VERSION

    def response(self) -> dict[str, str | None]:
        return asdict(self)


def _normalise(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _matches(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in patterns)


def detect_input_style(text: str) -> str:
    """Expose a future-facing audit hint without deciding whether text is valid."""
    has_latin = bool(re.search(r"[a-zA-Z]", text))
    has_indic = bool(re.search(r"[\u0900-\u0dff]", text))
    if has_latin and has_indic:
        return "code_mixed"
    if has_latin:
        return "romanized"
    return "native_script"


def suggest_details(text: str) -> ResidentSuggestions:
    normalised = _normalise(text)
    categories = [category for category, patterns in CATEGORY_PATTERNS.items() if _matches(normalised, patterns)]
    locations = [location for location, patterns in BLOCK_PATTERNS if _matches(normalised, patterns)]

    category = categories[0] if len(categories) == 1 else None
    location = locations[0] if len(locations) == 1 else None
    duration_text = None
    range_match = re.search(r"(?<![\w.])(\d+)\s*(?:-|–|to|or|\s)\s*(\d+)\s*(?:days?|naal(?:a|aga)?|nala)\b", normalised)
    # Do not reinterpret the tail of a decimal or longer range as one day count.
    if re.search(r"(?<![\w.])\d+(?:\s*[-–]\s*|\s+)\d+(?:\s*[-–]\s*|\s+)\d+\s*(?:days?|naal(?:a|aga)?|nala)\b", normalised):
        return ResidentSuggestions(category, location, None,
            "suggested" if category else ("ambiguous" if categories else "missing"),
            "suggested" if location else ("ambiguous" if locations else "missing"),
            "not_found")
    if range_match:
        duration_text = range_match.group(0)
    for pattern, value in (() if duration_text else DURATION_PATTERNS):
        match = re.search(pattern, normalised, re.IGNORECASE)
        if match:
            if match.start() and normalised[match.start() - 1] == ".":
                continue
            duration_text = value or f"{match.group(1)} day" + ("" if match.group(1) == "1" else "s")
            break

    return ResidentSuggestions(
        category=category,
        location=location,
        duration_text=duration_text,
        category_status="suggested" if category else ("ambiguous" if categories else "missing"),
        location_status="suggested" if location else ("ambiguous" if locations else "missing"),
        duration_status="suggested" if duration_text else "not_found",
    )
