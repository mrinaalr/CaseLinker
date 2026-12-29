"""Which cases an analysis counts: press releases, court cases, or both read as one corpus.

``all`` counts a press release and the court case it is about as one case, under the id of the release, with what
either document says. Two releases about one prosecution stay two cases, as they are without court cases. A court
case no release is about is a case of its own. ``press`` and ``pacer`` keep to one kind of document. With no court
cases stored, ``all`` and ``press`` are the same.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Iterable, List, Sequence, Tuple

SCOPES = ("all", "press", "pacer")
_LISTS = ("platforms_used", "agencies_involved", "investigation_types", "severity_indicators", "case_topics", "locations")
_STAGES = ("arrested", "booked", "charged", "indicted", "pleaded_guilty", "convicted", "sentenced")


def court_cases(storage: Any) -> List[Dict[str, Any]]:
    """The court cases of a database, each placed in the state of its district."""
    cases = storage.get_document_cases()
    for case in cases:
        legal = (case.get("extracted_features") or {}).get("legal_context") or {}
        case["locations"] = sorted({district.partition("District of ")[2] for district in legal.get("federal_districts") or ()} - {""})
    return cases


def cases_in_scope(storage: Any, scope: str = "all", *, include_raw_data: bool = False) -> List[Dict[str, Any]]:
    """The cases of one scope, a release and its court case as one."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
    if scope == "pacer":
        return court_cases(storage)
    press = storage.get_all_cases(include_raw_data=include_raw_data) or []
    return press if scope == "press" else join(press, court_cases(storage))


def join(press: Sequence[Dict[str, Any]], court: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Press cases, each filled from its court cases, then the court cases that belong to none."""
    if not court:
        return list(press)
    stored = {case.get("id") for case in press}
    behind: Dict[str, List[Dict[str, Any]]] = {}
    alone = []
    for case in court:
        releases = [link["case_id"] for link in case.get("linked_cases") or () if link["case_id"] in stored]
        for release in releases:
            behind.setdefault(release, []).append(case)
        if not releases:
            alone.append(dict(case))  # an analysis may write into its cases, and the caller may keep these
    return [_filled(case, behind[case["id"]]) if case.get("id") in behind else case for case in press] + alone


def corpus_version(court: Iterable[Dict[str, Any]]) -> str:
    """A hash of what the court cases say and link to, the same in every copy of a database. Empty without court cases."""
    rows = [{k: v for k, v in c.items() if k not in ("created_at", "updated_at")} for c in court]
    return hashlib.sha256(json.dumps(sorted(rows, key=lambda c: c["id"]), sort_keys=True, default=str).encode()).hexdigest()[:12] if rows else ""


def _filled(press: Dict[str, Any], court: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    case = dict(press)
    for name in _LISTS:
        values = [_as_list(c.get(name)) for c in (press, *court)]
        if any(values[1:]):
            case[name] = list(dict.fromkeys(value for some in values for value in some))
    if case.get("victim_count") is None:
        case["victim_count"] = max((c["victim_count"] for c in court if c.get("victim_count")), default=None)
    # A release about a co-defendant shares the case and not the outcome: the judgment sentences someone else.
    own = [c for c in court if {"case_id": press["id"], "method": "codefendant"} not in c["linked_cases"]]
    case["prosecution_outcome"] = _outcome([c.get("prosecution_outcome") or {} for c in (press, *own)], press["id"])
    case["court_case_ids"] = [c["id"] for c in court]
    return case


def _outcome(outcomes: Sequence[Dict[str, Any]], case_id: str) -> Dict[str, Any]:
    """Every charge and sentence once, and the furthest stage either document reports."""
    if not any(outcomes):
        return {}
    charges: Dict[str, Any] = {}
    sentences: Dict[str, None] = {}
    for outcome in outcomes:
        for charge in _as_list(outcome.get("charges")):
            charges.setdefault(str(charge.get("charge") if isinstance(charge, dict) else charge).casefold(), charge)
        sentences.update(dict.fromkeys(map(str, _as_list(outcome.get("sentences")))))
    return {
        **outcomes[0], "case_id": case_id, "status": max((_stage(o) for o in outcomes), default=(0, None), key=lambda s: s[0])[1],
        "charges": json.dumps(list(charges.values())), "sentences": json.dumps(list(sentences)),
    }


def _stage(outcome: Dict[str, Any]) -> Tuple[int, Any]:
    status = outcome.get("booking_status") or outcome.get("status")
    known = str(status or "").casefold()
    return (_STAGES.index(known) + 1 if known in _STAGES else 1 if status else 0), status


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return list(value) if isinstance(value, (list, tuple)) else []
