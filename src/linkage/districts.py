"""Federal judicial district, from a DOJ office slug or from the release text.

The division table matches ``assertion_patterns._FEDERAL_DISTRICTS``. A slug is
used only when it names one real district. ``usao-md`` is Maryland, not a
middle district; ``usao-mdpa`` is the Middle District of Pennsylvania.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

# Divisions a state has, or () for a single district. "Columbia" is D.C.
FEDERAL_DISTRICTS: Dict[str, Tuple[str, ...]] = {
    "Alabama": ("Northern", "Middle", "Southern"), "Alaska": (), "Arizona": (),
    "Arkansas": ("Eastern", "Western"), "California": ("Northern", "Eastern", "Central", "Southern"),
    "Colorado": (), "Connecticut": (), "Delaware": (), "Columbia": (),
    "Florida": ("Northern", "Middle", "Southern"), "Georgia": ("Northern", "Middle", "Southern"),
    "Hawaii": (), "Idaho": (), "Illinois": ("Northern", "Central", "Southern"),
    "Indiana": ("Northern", "Southern"), "Iowa": ("Northern", "Southern"), "Kansas": (),
    "Kentucky": ("Eastern", "Western"), "Louisiana": ("Eastern", "Middle", "Western"),
    "Maine": (), "Maryland": (), "Massachusetts": (), "Michigan": ("Eastern", "Western"),
    "Minnesota": (), "Mississippi": ("Northern", "Southern"), "Missouri": ("Eastern", "Western"),
    "Montana": (), "Nebraska": (), "Nevada": (), "New Hampshire": (), "New Jersey": (),
    "New Mexico": (), "New York": ("Northern", "Southern", "Eastern", "Western"),
    "North Carolina": ("Eastern", "Middle", "Western"), "North Dakota": (),
    "Ohio": ("Northern", "Southern"), "Oklahoma": ("Northern", "Eastern", "Western"), "Oregon": (),
    "Pennsylvania": ("Eastern", "Middle", "Western"), "Puerto Rico": (), "Rhode Island": (),
    "South Carolina": (), "South Dakota": (), "Tennessee": ("Eastern", "Middle", "Western"),
    "Texas": ("Northern", "Southern", "Eastern", "Western"), "Utah": (), "Vermont": (),
    "Virginia": ("Eastern", "Western"), "Washington": ("Eastern", "Western"),
    "West Virginia": ("Northern", "Southern"), "Wisconsin": ("Eastern", "Western"), "Wyoming": (),
    "Guam": (), "the Northern Mariana Islands": (), "the Virgin Islands": (),
}

_POSTAL = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas", "ca": "California",
    "co": "Colorado", "ct": "Connecticut", "de": "Delaware", "dc": "Columbia", "fl": "Florida",
    "ga": "Georgia", "gu": "Guam", "hi": "Hawaii", "id": "Idaho", "il": "Illinois",
    "in": "Indiana", "ia": "Iowa", "ks": "Kansas", "ky": "Kentucky", "la": "Louisiana",
    "me": "Maine", "md": "Maryland", "ma": "Massachusetts", "mi": "Michigan", "mn": "Minnesota",
    "ms": "Mississippi", "mo": "Missouri", "mt": "Montana", "ne": "Nebraska", "nv": "Nevada",
    "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico", "ny": "New York",
    "nc": "North Carolina", "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma", "or": "Oregon",
    "pa": "Pennsylvania", "pr": "Puerto Rico", "ri": "Rhode Island", "sc": "South Carolina",
    "sd": "South Dakota", "tn": "Tennessee", "tx": "Texas", "ut": "Utah", "vt": "Vermont",
    "vi": "the Virgin Islands", "va": "Virginia", "wa": "Washington", "wv": "West Virginia",
    "wi": "Wisconsin", "wy": "Wyoming",
}
# Postal codes of single-district courts. Checked before a two-letter division
# prefix, so ``md`` is Maryland and ``mdpa`` is Middle Pennsylvania.
_SINGLE = {
    "ak", "az", "co", "ct", "de", "dc", "hi", "id", "ks", "me", "md", "ma", "mn", "mt",
    "ne", "nv", "nh", "nj", "nm", "nd", "or", "ri", "sc", "sd", "ut", "vt", "wy", "gu", "pr", "vi",
}
_DIV = {"nd": "Northern", "sd": "Southern", "ed": "Eastern", "wd": "Western", "md": "Middle", "cd": "Central"}
_LETTER_DIV = {"n": "Northern", "s": "Southern", "e": "Eastern", "w": "Western", "m": "Middle", "c": "Central"}

_USAO = re.compile(r"usao-([a-z0-9]+)", re.IGNORECASE)
_USAO_PATH = re.compile(r"/usao/([a-z]{2,3})(?:/|\?|$)", re.IGNORECASE)
_DIV_WORD = "Northern|Southern|Eastern|Western|Middle|Central"
_STATE_ALT = "|".join(re.escape(s) for s in sorted(FEDERAL_DISTRICTS, key=len, reverse=True))
_DISTRICT_PHRASE = re.compile(
    rf"\b(?:(?P<div>{_DIV_WORD})\s+)?District\s+of\s+(?P<state>{_STATE_ALT})\b",
    re.IGNORECASE,
)


def canonical_district(division: Optional[str], state: str) -> Optional[str]:
    """The label legal_context stores, or None if that division does not exist."""
    allowed = FEDERAL_DISTRICTS.get(state)
    if allowed is None:
        return None
    if state == "Columbia":
        return None if division else "District of Columbia"
    if not division:
        if allowed:
            return None
        return f"District of {state}"
    if division not in allowed:
        return None
    return f"{division} District of {state}"


def district_from_slug(code: str) -> Optional[str]:
    """``edva`` → ``Eastern District of Virginia``. None if the code is not a district."""
    code = (code or "").lower().strip()
    if code in _SINGLE:
        return canonical_district(None, _POSTAL[code])
    if len(code) > 2 and code[:2] in _DIV and code[2:] in _POSTAL:
        return canonical_district(_DIV[code[:2]], _POSTAL[code[2:]])
    return None


def district_from_court_id(court_id: str) -> Optional[str]:
    """``flmd`` or ``mdd``, the short name a federal court uses in its own address and in CourtListener."""
    state, division = _POSTAL.get(court_id[:2]), court_id[2:]
    if not state or division not in ("d", *_DIV):
        return None
    return canonical_district(_DIV.get(division), state)


def _district_from_legacy_usao_code(code: str) -> Optional[str]:
    """``gan`` -> ``Northern District of Georgia``, ``nv`` -> ``District of Nevada``."""
    code = (code or "").lower().strip()
    if len(code) == 2 and code in _SINGLE:
        return canonical_district(None, _POSTAL[code])
    if len(code) == 3 and code[:2] in _POSTAL and code[2] in _LETTER_DIV:
        return canonical_district(_LETTER_DIV[code[2]], _POSTAL[code[:2]])
    return None


def district_from_url(url: str) -> Optional[str]:
    """The USAO slug or legacy ``/usao/<office>/`` code in a justice.gov URL, if it names one district."""
    found = []
    text = url or ""
    for match in _USAO.finditer(text):
        district = district_from_slug(match.group(1))
        if district and district not in found:
            found.append(district)
    for match in _USAO_PATH.finditer(text):
        district = _district_from_legacy_usao_code(match.group(1))
        if district and district not in found:
            found.append(district)
    if len(found) == 1:
        return found[0]
    return None


def state_from_url(url: str) -> Optional[str]:
    """``KY`` for a ``usao-edky`` link. None if the link does not name one district."""
    state = (district_from_url(url) or "").rpartition("District of ")[2]
    return next((code.upper() for code, name in _POSTAL.items() if name == state), None)


def districts_in_text(text: str) -> Tuple[str, ...]:
    """Unique district phrases in the text, in order, canonicalised."""
    found = []
    for match in _DISTRICT_PHRASE.finditer(text or ""):
        division = match.group("div")
        division = division[:1].upper() + division[1:].lower() if division else None
        state = match.group("state")
        # The alternation is case-sensitive in the source list; recover the cased key.
        key = next((name for name in FEDERAL_DISTRICTS if name.lower() == state.lower()), None)
        if key is None:
            continue
        label = canonical_district(division, key)
        if label and label not in found:
            found.append(label)
    return tuple(found)


def resolve_district(source_url: str, stored: Tuple[str, ...], text: str) -> Optional[str]:
    """One district, or None.

    A justice.gov office slug wins: the office that published the release is the
    prosecuting district, even when the prose also names another state. With no
    slug, a single stored ``federal_districts`` value is used, then a single
    phrase in the text. Two conflicting values are left unresolved, and the
    docket rule will not fire.
    """
    from_url = district_from_url(source_url)
    if from_url:
        return from_url
    clean = tuple(dict.fromkeys(s.strip() for s in stored if s and s.strip()))
    if len(clean) == 1:
        return clean[0]
    phrases = districts_in_text(text)
    if len(phrases) == 1:
        return phrases[0]
    return None
