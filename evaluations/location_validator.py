import re


def extract_block_location(complaint):
    pattern = r"\b(?:([A-Z])\s+block|block\s+([A-Z]))\b"

    match = re.search(pattern, complaint, re.IGNORECASE)

    if not match:
        return None

    block = match.group(1) or match.group(2)

    return f"{block.upper()} Block"


def check_location_agreement(complaint, llm_location):
    deterministic_location = extract_block_location(complaint)

    if deterministic_location is None:
        return "UNVERIFIED"

    if llm_location is None:
        return "MISMATCH"

    if normalize_location(llm_location) == normalize_location(
        deterministic_location
    ):
        return "MATCH"

    return "MISMATCH"


def normalize_location(location):
    if location is None:
        return ""

    words = location.strip().casefold().split()

    # Treat "Block A" and "A Block" as equivalent.
    if len(words) == 2 and words[0] == "block":
        return f"{words[1]} block"

    return " ".join(words)