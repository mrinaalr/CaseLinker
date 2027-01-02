"""How many agencies the corpus names, for ``/api/stats``.

One agency is one register number (``ori``), one federal agency, or one name in one state.
Names alone cannot say that: "Madison County Sheriff's Office" is eight agencies, and
"Sheriff's Department" and "Sheriff's Office" of one county are one. ``agency_grounds``
holds the register number and the state CaseLinker found for each mention.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from caselinker.processing.agency_label_normalize import (
    _tidy_distinct_agency_label,
    agency_variant_key,
    drop_non_le_agencies,
    normalize_agency_label_for_ingest,
)
from caselinker.processing.location_grounding import STATE_NAME_TO_USPS

# Part of an agency, or several agencies working together. Counted on their own.
_UNIT_RE = re.compile(
    r"task\s*force|\bicac\b|internet crimes against|\b(?:unit|squad|team|section|branch|troop|detail|coordinator)\b"
    r"|\b(?:division|bureau|center)$|\b(?:agents?|officers?|inspectors|detectives?)$|field office|district office",
    re.I,
)
# "Georgia Bureau of Investigation" and "Bucks County Detectives" are agencies.
_WHOLE_AGENCY_RE = re.compile(
    r"\bbureau of \w+|division of (?:criminal )?investigations?$|county detectives?$|fusion center$"
    r"|(?:police department|sheriff's (?:office|department))$",
    re.I,
)

# Bodies with one agency for the country, or one in each state, and many wordings: "Chicago ICE",
# "Pennsylvania Office of the Attorney General". Matched on ``agency_variant_key``.
_FEDERAL_BODIES = tuple((code, re.compile(pattern)) for code, pattern in (
    ("HSI", r"\bhsi\b|homeland security investigations?"),
    ("ICE", r"(?<!alert )(?<!alerts )(?<!black )\bices?\b|immigrations? (?:and )?customs?|customs and immigration"),
    ("USMS", r"\b(?:u s|us|united states|deputy) (?:air )?marshals|^marshals(?: service\b.*)?$"),
    ("USSS", r"\bsecret service"),
    ("CBP", r"customs and border"),
    ("USPIS", r"postal (?:inspection|investigation)"),
    ("IRS-CI", r"\birs\b|internal revenue"),
    ("BOP", r"bureau of prisons?\b"),
    ("DSS", r"diplomatic security"),
    ("DCIS", r"defense criminal investigat"),
    ("Army CID", r"army criminal investigation"),
    ("AFOSI", r"air force office of special"),
    ("U.S. Probation", r"\b(?:u s|us|united states) probation"),
))
_STATE_BODIES = tuple((body, re.compile(pattern)) for body, pattern in (
    ("attorney general", r"attorney genera"),
    ("state police", r"\bstate (?:police|patrol)\b|highway patrol"),
    ("bureau of investigation", r"(?:bureau|division|department) of (?:criminal )?(?:identification and )?(?:investigation|apprehension)"),
    ("corrections", r"department of (?:\w+ )?correction|rehabilitation and correction|probation and parole|department of criminal justice"),
    ("department of justice", r"department of justice|\bdoj\b"),
    ("public safety", r"department of public safety"),
))
_LOCAL_RE = re.compile(r"\b(?:county|city|metro|parish|township|judicial|tribal|nation|university)\b")
_STATES = sorted(((name.lower(), code) for name, code in STATE_NAME_TO_USPS.items()), key=lambda s: -len(s[0]))

BASES = ("register_number", "federal", "name_and_state", "name_only")


def count_agencies(mentions: Iterable[Tuple[str, Optional[Dict[str, Any]]]]) -> Dict[str, Any]:
    """Agencies, and task forces and units, among ``(name, agency_ground or None)`` mentions.

    ``agencies_by`` says what tells each one apart and adds up to ``agencies``. A name with no
    known state counts once, and only when no agency of that name is counted already, so
    agencies that share such a name are counted as one. Misspelled names still count.
    """
    found: set = set()
    named: set = set()  # the names and bodies of agencies with a register number
    bodies: set = set()
    loose: set = set()
    units: set = set()
    for name, ground in _distinct(mentions):
        ground = ground or {}
        grounded = ground.get("status") == "grounded"
        state = str(ground.get("state_hint") or "").strip().upper()
        if grounded and ground.get("agency_kind") == "task_force":
            units.add(agency_variant_key(name))
            continue
        labels = _labels(name)
        if len(labels) > 1:  # several agencies run together: the register number is of one of them
            ground, grounded, state = {}, False, ""
        for label in labels:
            key = agency_variant_key(label)
            body = _state_body(key, state)
            if grounded and ground.get("ori"):
                found.add(("register_number", ground["ori"]))
                named.update({key, body})
            elif _UNIT_RE.search(label) and not _WHOLE_AGENCY_RE.search(label):
                units.add(key)
            elif federal := _federal_body(key) or (ground.get("code") if grounded else None):
                found.add(("federal", federal))
                named.add(key)
            elif body:
                bodies.add(body)
            # A state taken from the source is a guess. When that state's register has no such
            # police force, the force is most likely somewhere else.
            elif state and ground.get("reason") != "no_cde_match":
                found.add(("name_and_state", (key, state)))
                named.add(key)
            else:
                loose.add(key)
    found |= {("name_and_state", body) for body in bodies - named}
    found |= {("name_only", key) for key in loose - named}
    by = Counter(basis for basis, _ in found)
    return {
        "agencies": len(found),
        "agencies_by": {basis: by[basis] for basis in BASES},
        "task_forces": len(units),
    }


def _federal_body(key: str) -> Optional[str]:
    return next((code for code, pattern in _FEDERAL_BODIES if pattern.search(key)), None)


def _state_body(key: str, state: str) -> Optional[Tuple[str, str]]:
    """``("attorney general", "PA")`` for a state's own agency. The state in the name comes before the source's."""
    if _LOCAL_RE.search(key):
        return None
    state = next((code for name, code in _STATES if re.search(rf"\b{name}s?\b", key)), state)
    body = next((body for body, pattern in _STATE_BODIES if pattern.search(key)), None)
    return (body, state) if body and state else None


def _distinct(mentions):
    """Each name once per register number, state and status."""
    seen = {}
    for name, ground in mentions:
        if isinstance(name, str) and name.strip():
            g = ground or {}
            seen.setdefault((name.strip(), g.get("status"), g.get("reason"), g.get("ori"), g.get("code"), g.get("state_hint")), ground)
    return ((key[0], ground) for key, ground in seen.items())


def _labels(name: str) -> List[str]:
    parts = drop_non_le_agencies(normalize_agency_label_for_ingest(name))
    return [label for label in map(_tidy_distinct_agency_label, parts) if label]
