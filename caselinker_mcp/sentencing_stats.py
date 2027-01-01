"""Imposed-only sentencing stats over the persisted sentence-kind buckets (#29).

Reads the latest ``sentence`` resolution of each case's current extraction run
(``final_value`` buckets: imposed / exposure / supervised_release / probation /
fine / custody / prior). The legacy ``prosecution_outcome.sentences`` list is
never read: it flattens the kinds. Each case gets exactly one outcome; anything
that cannot honestly be reduced to one imposed prison term is dropped with a
named reason and counted.
"""

from __future__ import annotations

import importlib.util
import re
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SPAN_GATE = _REPO_ROOT / "src" / "processing" / "field_assertions" / "span_gate.py"

_spec = importlib.util.spec_from_file_location("caselinker_span_gate", _SPAN_GATE)
sg = importlib.util.module_from_spec(_spec)
assert _spec.loader
_spec.loader.exec_module(sg)

_spec = importlib.util.spec_from_file_location("caselinker_case_jurisdiction", _REPO_ROOT / "run" / "case_jurisdiction.py")
cj = importlib.util.module_from_spec(_spec)
assert _spec.loader
_spec.loader.exec_module(cj)

INTERPRETATION_KIND = "imposed_sentence_summary"
INTERPRETATION_NOTE = (
    "Descriptive summary of extracted imposed terms only; not a validated disparity or "
    "sentencing-severity claim. Unit is the release (case), not the defendant. A term taken from a "
    "judgment is counted once however many releases are about it (judgment_already_counted). The value is the "
    "longest single imposed custodial term, nominal as written. Life is counted, not given "
    "months. Dropped and counted, never guessed: spans the resolver left unlabelled or under "
    "review (kind_unknown), multi-defendant or split/suspended terms, terms without one fixed "
    "length (indeterminate_term: '10 to 20 years', '25 years to life', 'up to life'), several "
    "imposed terms that differ twofold or more (multiple_terms_ambiguous), imposed "
    "spans without sentencing context (plea terms, recommendations, what the law provides, "
    "earlier sentences, restitution and payments), exposure-only and statutory fines "
    "(statutory_max) and not-yet-sentenced "
    "cases. 'pending' is a heuristic from booking_status. Death sentences are not extracted. "
    "by_jurisdiction splits the same counts by the derived prosecuting forum; 'unknown' is its "
    "own group (no prosecutor or court named, both forums named, or a non-US source) and is "
    "never federal or state. A group's drop mix differs by forum, so compare n_used and "
    "dropped before comparing medians."
)

USED = ("custodial", "life", "non_custodial")
DROP_REASONS = (
    "not_found",
    "kind_unknown",
    "unparseable_term",
    "doubtful_imposed_context",
    "multi_defendant_suspected",
    "split_or_suspended_term",
    "multiple_terms_ambiguous",
    "indeterminate_term",
    "statutory_max",
    "pending",
    "no_sentence",
    "judgment_already_counted",
)
PENDING_STATUSES = frozenset({"arrested", "booked", "charged", "indicted", "pleaded_guilty", "convicted"})
_WINDOW = 150

_MULTI_DEFENDANT_RE = re.compile(
    r"\bco-?defendants?\b|\brespectively\b|\beach\s+(?:was\s+|were\s+)?sentenced\b"
    r"|\bboth\s+(?:men|women|defendants)\b|\bthe\s+(?:two|three|four|five)\s+(?:men|women|defendants|brothers)\b",
    re.IGNORECASE,
)
_SPLIT_RE = re.compile(
    r"\bsuspended\b|\ball\s+but\b|\bactively\s+serve\b|\bparole\s+eligib|\beligible\s+for\s+parole\b"
    r"|\bbefore\s+(?:being\s+)?eligible\b|\bminimum\s+of\b|\bhome\s+(?:confinement|detention)\b|\bwork\s+release\b"
    r"|\bcredit\s+for\b",
    re.IGNORECASE,
)
# A resolver-labelled imposed span needs sentencing context in its own sentence: a sentencing
# verb before it or a custody noun right after it ("may one day wear the uniform" is not a
# term), no statutory wording just before it ("mandatory minimum period of imprisonment of 15
# years"), and a sentence that is not a plea term, a recommendation, what the law provides, or
# an earlier sentence.
_SENTENCING_VERB_RE = re.compile(r"\bsentenc|\bto\s+serve\b|\bwas\s+given\b|\breceived\b", re.IGNORECASE)
_CUSTODY_AFTER_RE = re.compile(
    r"^\W{0,3}(?:term\s+)?(?:of\s+)?(?:in\s+(?:a\s+)?(?:federal\s+|state\s+|county\s+)?(?:prison|jail|custody)|imprisonment|incarceration|behind\s+bars)",
    re.IGNORECASE,
)
_JAILED_FOR_RE = re.compile(r"\b(?:jailed|imprisoned|locked\s+up)\s+(?:for\s+)?$|\bimposed\s+(?:a|an|the)?\s*$", re.IGNORECASE)
_STATUTORY_BEFORE_RE = re.compile(
    r"\bmandatory\s+minimum\b|\bmaximum\b|\bminimum\s+(?:penalty|sentence|term)\b|\bfaces?\b|\bpunishable\b|\bup\s+to\s*$",
    re.IGNORECASE,
)
_PLEA_TERM_RE = re.compile(
    r"\bplea\s+agreement\s+(?:calls|contemplates|provides|requires)\b|\bterms\s+of\s+(?:the\s+|today['’]s\s+)?plea\b"
    r"|\bagreed\s+to\s+be\s+sentenced\b|\bagreed-upon\b|\bcannot\s+be\s+sentenced\b",
    re.IGNORECASE,
)
_RECOMMENDATION_RE = re.compile(
    r"\brecommend|\basked\s+(?:for|the\s+(?:judge|court))\b|\brequest(?:s|ed)?\s+(?:the\s+court|a\s+(?:total\s+)?sentence)\b"
    r"|\bsought\s+a\s+sentence\b|\bprosecutors?\s+(?:want|seek)",
    re.IGNORECASE,
)
_LAW_PROVIDES_RE = re.compile(r"\b(?:law|statute)s?\s+provides?\b|\bprovides\s+for\s+a\b|\bcarr(?:y|ies)\s+a\b", re.IGNORECASE)
_PRIOR_SENTENCE_RE = re.compile(
    r"\bpreviously\s+sentenced\b|\bfor\s+which\s+(?:he|she)\s+was\s+sentenced\b|\bprior\s+(?:\w+\s+){0,2}conviction\b"
    r"|^\W*in\s+(?:19|20)\d\d\b|\bconvicted\s+in\s+(?:[A-Z][a-z]+\s+)?(?:19|20)\d\d\b",
    re.IGNORECASE,
)
_NOT_IMPOSED_RES = (_PLEA_TERM_RE, _RECOMMENDATION_RE, _LAW_PROVIDES_RE, _PRIOR_SENTENCE_RE)
_SENTENCE_END_RE = re.compile(r"(\w*)[.;!?]\s|\n\s*\n")
# Periods that do not end a sentence: initials ("James D. Cain"), "U.S.", "Jr.", "Hon." and the like.
_ABBREVIATIONS = frozenset({"jr", "sr", "dr", "mr", "mrs", "ms", "st", "hon", "no", "inc", "co", "gov", "lt", "sgt", "det", "capt", "ofc"})
_VERB_WINDOW, _STATUTORY_WINDOW = 250, 60


def _clause_before(text: str, start: int) -> str:
    """Text from the start of the span's sentence (at most 250 characters back) to the span."""
    window = text[max(0, start - _VERB_WINDOW) : start]
    cut = 0
    for m in _SENTENCE_END_RE.finditer(window):
        word = m.group(1) or ""
        if word and (len(word) == 1 or word.lower() in _ABBREVIATIONS):
            continue
        cut = m.end()
    return window[cut:]


def _imposed_disqualified(text: str, start: int) -> bool:
    """Statutory, plea, recommendation, law-provides or earlier-sentence wording around the span."""
    if _STATUTORY_BEFORE_RE.search(text[max(0, start - _STATUTORY_WINDOW) : start]):
        return True
    clause = _clause_before(text, start)
    return any(rx.search(clause) for rx in _NOT_IMPOSED_RES)


def _imposed_context_ok(text: str, start: int, end: int) -> bool:
    if _imposed_disqualified(text, start):
        return False
    clause = _clause_before(text, start)
    return bool(
        _SENTENCING_VERB_RE.search(clause)
        or _JAILED_FOR_RE.search(text[max(0, start - 25) : start])
        or _CUSTODY_AFTER_RE.search(text[end : end + 40])
    )


# Probation and fines count only when the span itself was imposed: "fined $500", "a $5,000
# fine", "sentenced to two years of probation". Statutory fines ("a fine of up to $250,000"),
# restitution, special assessments, forfeiture and payments in the facts of the case do not.
_NON_CUSTODIAL_VERB_RE = re.compile(r"\bsentenc|\bplaced\s+on\b|\bfined\b|\bordered\b|\bwill\s+serve\b|\bto\s+serve\b|\bwas\s+given\b", re.IGNORECASE)
_STATUTORY_FINE_RE = re.compile(
    r"\bmaximum\b|\bup\s+to\b|\bnot\s+(?:more\s+than|to\s+exceed)\b|\branging\s+from\b|\bpossible\b|\bpunishable\b"
    r"|\bfaces?\b|\bcarr(?:y|ies)\b|\bsubject\s+to\b|\bprovides\b|\bcould\b",
    re.IGNORECASE,
)
_NOT_A_FINE_RE = re.compile(
    r"\brestitution\b|\bassessment\b|\bforfeit|\bcosts?\b|\bfees\b|\b(?:agreed|offered|negotiated)\s+to\s+pay\b",
    re.IGNORECASE,
)
_FINE_WORD_RE = re.compile(r"\bfine[ds]?\b", re.IGNORECASE)
_PROBATION_WORD_RE = re.compile(r"\bprobation\b", re.IGNORECASE)


def _non_custodial_context_ok(text: str, role: str, start: int, end: int) -> bool:
    clause = _clause_before(text, start)
    after = text[end : end + 40]
    if _STATUTORY_FINE_RE.search(clause) or any(rx.search(clause) for rx in _NOT_IMPOSED_RES):
        return False
    if not _NON_CUSTODIAL_VERB_RE.search(clause):
        return False
    if role == "fine":
        near = text[max(0, start - 20) : start] + after[:15]
        return bool(_FINE_WORD_RE.search(near)) and not _NOT_A_FINE_RE.search(text[max(0, start - 40) : end + 12])
    return bool(_PROBATION_WORD_RE.search(text[max(0, start - 25) : start] + after))


# The span kept only the top of a range: "will serve 16½ to [[33 years]]".
_RANGE_BEFORE_RE = re.compile(r"(?<![\d,])\b\d{1,3}(?:[½¼¾]|\.\d+)?\s*(?:years?\s+|months?\s+)?(?:to|-|–)\s*$", re.IGNORECASE)
_INDETERMINATE_LIFE_RE = re.compile(r"\bup\s+to\s+life\b|\b(?:years?|yrs?|months?)\s+to\s+life\b", re.IGNORECASE)


def parse_term(value: str) -> Dict[str, Any]:
    """{'kind': 'months'|'life'|'indeterminate'|'unparseable', 'months', 'list_form'}."""
    v = sg.normalize_surface(str(value)).strip()
    if _INDETERMINATE_LIFE_RE.search(v) or sg.OPEN_LIFE_RE.fullmatch(v):
        return {"kind": "indeterminate", "months": None, "list_form": False}
    if sg.LIFE_RE.fullmatch(v) or v.lower() in ("life", "lifetime"):
        return {"kind": "life", "months": None, "list_form": False}
    m = sg.DURATION_RE.fullmatch(v)
    if not m:
        return {"kind": "unparseable", "months": None, "list_form": False}
    months = sg.duration_months(m)
    if months is None:
        return {"kind": "unparseable", "months": None, "list_form": False}
    if m.group("low") is None:
        return {"kind": "months", "months": months, "list_form": False}
    connector = v[m.end("low"):m.start("n")].strip().lower()
    if connector != "and":
        return {"kind": "indeterminate", "months": None, "list_form": False}
    # "360 and 24 months" is a list of two terms, not a range: duration_months returns the second.
    low = sg.parse_number(m.group("low")) or 0
    unit = m.group("unit").lower().rstrip("s")
    low_months = low * sg._UNIT_MONTHS.get(unit, 0)
    return {"kind": "months", "months": max(months, low_months), "list_form": True}


def _kind_unknown_detail(resolution: Optional[Dict[str, Any]]) -> Optional[str]:
    if not resolution:
        return "no_current_resolution"
    if not str(resolution.get("rule_set_version") or "").startswith("resolve_v3"):
        return "old_rule_set"
    if resolution.get("status") in ("needs_review", "disagreement"):
        return "review_status"
    final = resolution.get("final_value") or {}
    disagreement = resolution.get("disagreement") or {}
    if final.get("contested") or disagreement.get("contested") or disagreement.get("unknown_spans"):
        return "unlabelled_span"
    return None


def _norm(value: Any) -> str:
    return sg.normalize_surface(str(value)).strip().lower()


def _spans(final: Dict[str, Any], assertions: Sequence[Dict[str, Any]], role: str) -> List[Dict[str, Any]]:
    """Assertions of ``role`` whose value made it into that final bucket."""
    wanted = {_norm(v) for v in final.get(role) or []}
    return [
        a for a in assertions
        if a.get("role") == role and a.get("span_start") is not None and _norm(a.get("value")) in wanted
    ]


def _near_imposed(text: str, assertions: Sequence[Dict[str, Any]], rx: re.Pattern) -> bool:
    for a in assertions:
        s, e = a.get("span_start"), a.get("span_end")
        if a.get("role") != "imposed" or s is None or e is None:
            continue
        if rx.search(text[max(0, s - _WINDOW) : e + _WINDOW]):
            return True
    return False


def classify_case(
    case: Optional[Dict[str, Any]],
    resolution: Optional[Dict[str, Any]],
    assertions: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    """One outcome (used) or drop reason per case, first match wins."""
    if case is None:
        return {"outcome": None, "reason": "not_found"}
    detail = _kind_unknown_detail(resolution)
    if detail:
        return {"outcome": None, "reason": "kind_unknown", "detail": detail}
    final = (resolution or {}).get("final_value") or {}
    imposed = [str(v) for v in final.get("imposed") or []]
    text = str(case.get("case_text") or "")
    if imposed:
        terms = [parse_term(v) for v in imposed]
        base = {"imposed": imposed, "list_form": any(t["list_form"] for t in terms)}
        if any(t["kind"] == "unparseable" for t in terms):
            return {**base, "outcome": None, "reason": "unparseable_term"}
        spans = _spans(final, assertions, "imposed")
        # A value that passes in one place ("sentenced to 360 months") is not doubtful because a
        # restatement elsewhere ("term of imprisonment consists of 360 months") lacks the verb.
        # Disqualifying wording ("Co-Conspirator Previously Sentenced to 27 Years") always fails.
        passing = {_norm(a["value"]) for a in spans if _imposed_context_ok(text, a["span_start"], a["span_end"])}
        if not spans or any(
            _norm(a["value"]) not in passing or _imposed_disqualified(text, a["span_start"]) for a in spans
        ):
            return {**base, "outcome": None, "reason": "doubtful_imposed_context"}
        defendants = {(a.get("extras") or {}).get("defendant") for a in assertions if a.get("role") == "imposed"}
        if len(defendants - {None, ""}) > 1 or _near_imposed(text, assertions, _MULTI_DEFENDANT_RE):
            return {**base, "outcome": None, "reason": "multi_defendant_suspected"}
        months = [t["months"] for t in terms if t["kind"] == "months"]
        if _near_imposed(text, assertions, _SPLIT_RE):
            return {**base, "outcome": None, "reason": "split_or_suspended_term"}
        # "10 years" and "5 years" in one release: counts, defendants or a credit, not one term.
        if len(months) > 1 and min(months) > 0 and max(months) / min(months) >= 2:
            return {**base, "outcome": None, "reason": "multiple_terms_ambiguous"}
        if any(t["kind"] == "indeterminate" for t in terms) or any(
            _RANGE_BEFORE_RE.search(text[max(0, a["span_start"] - 14) : a["span_start"]]) for a in spans
        ):
            return {**base, "outcome": None, "reason": "indeterminate_term"}
        if any(t["kind"] == "life" for t in terms):
            return {**base, "outcome": "life", "reason": None, "months": None}
        return {**base, "outcome": "custodial", "reason": None, "months": max(months), "multiple_terms": len(imposed) > 1}
    # Statutory fines and exposure never become non-custodial: a probation or fine bucket
    # counts only through a span that was itself imposed.
    nc_spans = [(role, a) for role in ("probation", "fine") for a in _spans(final, assertions, role)]
    if any(_non_custodial_context_ok(text, role, a["span_start"], a["span_end"]) for role, a in nc_spans):
        return {"outcome": "non_custodial", "reason": None}
    statutory_fine = any(
        role == "fine" and _STATUTORY_FINE_RE.search(_clause_before(text, a["span_start"])) for role, a in nc_spans
    )
    if final.get("exposure") or statutory_fine:
        return {"outcome": None, "reason": "statutory_max"}
    status = (case.get("prosecution_outcome") or {}).get("status") or (case.get("prosecution_outcome") or {}).get("booking_status")
    if status in PENDING_STATUSES:
        return {"outcome": None, "reason": "pending", "booking_status": status}
    if final.get("probation") or final.get("fine"):
        return {"outcome": None, "reason": "doubtful_imposed_context"}
    return {"outcome": None, "reason": "no_sentence"}


def classify_judgments(court_cases: Sequence[str], terms: Dict[str, List[Any]]) -> Dict[str, Any]:
    """The prison term the judgments of these court cases state, when it is one term for one defendant."""
    stated = [{k: v for k, v in term.items() if k != "defendant"} for case_id in court_cases for term in terms.get(case_id) or ()]
    base = {"court_case_ids": list(court_cases)}
    if not stated:
        return {**base, "outcome": None, "reason": "no_sentence"}
    if any(term != stated[0] for term in stated):
        return {**base, "outcome": None, "reason": "multi_defendant_suspected"}
    if stated[0].get("life"):
        return {**base, "outcome": "life", "reason": None, "months": None}
    if stated[0].get("months") is None:
        return {**base, "outcome": None, "reason": "unparseable_term"}
    return {**base, "outcome": "custodial", "reason": None, "months": stated[0]["months"]}


def _aggregate(results: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    dropped = {r: 0 for r in DROP_REASONS}
    detail: Dict[str, int] = {}
    outcomes = {o: 0 for o in USED}
    months: List[float] = []
    flags = {"multiple_imposed_terms": 0, "list_form": 0}
    for res in results:
        if res.get("outcome"):
            outcomes[res["outcome"]] += 1
            if res.get("months") is not None:
                months.append(float(res["months"]))
            flags["multiple_imposed_terms"] += bool(res.get("multiple_terms"))
            flags["list_form"] += bool(res.get("list_form"))
        else:
            dropped[res["reason"]] += 1
            if res.get("detail"):
                detail[res["detail"]] = detail.get(res["detail"], 0) + 1
    stats = {"n": len(months)}
    if months:
        stats.update(
            median=statistics.median(months),
            mean=round(statistics.fmean(months), 1),
            min=min(months),
            max=max(months),
        )
    n_used = sum(outcomes.values())
    return {
        "n_requested": len(results),
        "n_used": n_used,
        "n_dropped": len(results) - n_used,
        "dropped": dropped,
        "kind_unknown_detail": detail,
        "outcomes": outcomes,
        "custodial_months": stats,
        "flags": flags,
    }


def summarize(results: Dict[str, Dict[str, Any]], by_jurisdiction: bool = False) -> Dict[str, Any]:
    out = _aggregate(list(results.values()))
    if by_jurisdiction:
        # Cases not in the DB have no text to label and sit in no group.
        out["by_jurisdiction"] = {
            j: _aggregate([r for r in results.values() if r.get("jurisdiction") == j]) for j in cj.JURISDICTIONS
        }
    out.update(
        cases=[{"case_id": cid, **res} for cid, res in results.items()],
        interpretation_kind=INTERPRETATION_KIND,
        interpretation_note=INTERPRETATION_NOTE,
    )
    return out


def sentencing_stats_payload(case_ids: Sequence[str], by_jurisdiction: bool = True, scope: str = "all") -> Dict[str, Any]:
    """Load only the requested cases from the local DB and summarize (MCP-local).

    A release that gives no usable term is filled from the judgment of its court case, unless ``scope`` is press.
    A judgment fills one release, and none when a release about the same court case already gives its term.
    """
    from caselinker.analysis.scope import SCOPES
    from caselinker_mcp.facet_local import CaseStorage, _db_path
    from caselinker.storage.assertion_store import read_case_assertions
    from caselinker.storage.document_store import read_judged_terms
    from caselinker.storage.storage import get_connection

    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}")
    ids = list(dict.fromkeys(c.strip() for c in case_ids if c and c.strip()))
    db = _db_path()
    if not db.exists():
        raise FileNotFoundError(f"Database not found: {db}")
    storage = CaseStorage(str(db))
    cases = {c["id"]: c for c in storage.get_cases_by_ids(ids, include_raw_data=True) or []}
    results: Dict[str, Dict[str, Any]] = {}
    # One connection for the whole list: `get_case_assertions` opens and closes one
    # per call, so this loop used to open up to 1,000 of them (#150). The reader
    # already takes a cursor and already applies the current-run rule, so reading
    # it through one cursor returns what the per-id reads returned.
    conn = get_connection(storage.db_path)
    try:
        cursor = conn.cursor()
        behind: Dict[str, List[str]] = {}
        if scope != "press":
            behind = {court["id"]: [court["id"]] for court in storage.get_document_cases(ids)}
            for link in storage.get_document_links():
                if link["method"] != "codefendant":  # there the judgment sentences someone else
                    behind.setdefault(link["press_case_id"], []).append(link["case_id"])
        for cid in ids:
            case = cases.get(cid) if scope != "pacer" else None
            got = read_case_assertions(cursor, cid, field="sentence", dialect="sqlite") if case else {}
            results[cid] = classify_case(case, (got.get("resolutions") or {}).get("sentence"), got.get("assertions") or [])
            if by_jurisdiction and case:
                results[cid].update(cj.derive_jurisdiction(case))
        # Then what the judgments add, each once.
        terms = read_judged_terms(cursor) if behind else {}
        counted = {court for cid, res in results.items() if res["outcome"] for court in behind.get(cid, ())}
        for cid in ids:
            if results[cid]["outcome"] or cid not in behind:
                continue
            judged = classify_judgments(behind[cid], terms)
            if judged["outcome"] and counted & set(behind[cid]):
                judged = {"outcome": None, "reason": "judgment_already_counted", "court_case_ids": behind[cid]}
            counted |= set(behind[cid]) if judged["outcome"] else set()
            forum = {k: v for k, v in results[cid].items() if k.startswith("jurisdiction")}
            if by_jurisdiction and not forum:
                forum = {"jurisdiction": "federal", "jurisdiction_basis": ["federal_court_filing"]}
            results[cid] = {**judged, **forum}
    finally:
        conn.close()
    out = summarize(results, by_jurisdiction=by_jurisdiction)
    if behind:
        out["from_court_filings"] = sum(1 for r in results.values() if r.get("outcome") and r.get("court_case_ids"))
    return out
