"""Pairwise record linkage over stored cases.

A case id is one publication. This module decides whether two publications are
the same court case. It does not merge rows, delete rows, or write the database.

Blocking keeps the comparison inside a 36-month window of the same state, the
same source when no state was stored, or an equal district-and-docket key.
Fellegi–Sunter weights turn each field into agree, disagree, or missing. A
missing field adds nothing. The same district and the same office-prefixed
docket is a deterministic same-proceeding link. A docket number with no
resolved district is only a weighted comparison, and that pair cannot rise
above possible_link. A number printed with no office (``22-cr-61``) is weaker,
because two offices in one district can reuse it: the same district and a
shared such number is a possible_link, never same_proceeding, and it is flagged
``shared_number_without_office``.

State and publication date define the block, so they are not comparison
fields: inside the block almost every pair agrees, and a disagreement would
be scored as evidence of a match. Weights are fit on one half of the docket
groups. The possible-link threshold is the 99th percentile of random in-block
non-matches, with the docket hidden, and it is not moved after the other half
is scored. A score, however high, is not a same-proceeding decision. In this
corpus the known pairs sit in that top percentile and do not outscore every
non-match, so identity is asserted only by the docket rule. The recall is
within-source. It is a ceiling for a publisher that does not share DOJ's
wording, not an estimate of it.

Names are not an input. ``same_person_other_proceeding`` is a count a caller
can compute from surname sets it holds in memory; this module never stores or
returns those strings.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from caselinker.linkage.districts import resolve_district
from caselinker.processing.field_assertions.span_gate import OPEN_LIFE_RE

WINDOW_DAYS = 36 * 30
SPLIT_VERSION = "sha256-even-train-v1"
PRECISION = "not measured; cross-source unlabelled"
RECALL_SCOPE = (
    "With the docket hidden, held-out pairs reach possible_link because they "
    "share a district, and district is part of how those pairs were chosen. "
    "With district hidden too, none of them do. Charge, stage, agency and "
    "sentence do not separate matches in this corpus. The score does not "
    "assert same_proceeding."
)
NO_DISTRICT = (
    "This case has no resolved district, so possible_link cannot be reached "
    "and same_proceeding cannot fire. An empty links list does not mean there "
    "are no related records."
)

_DOCKET = re.compile(
    r"\b(?:(?P<office>\d{1,2})\s*:\s*)?(?P<yy>\d{2})\s*[- ]\s*cr\s*[- ]\s*0*(?P<num>\d{1,6})\b",
    re.IGNORECASE,
)
# A number printed without an office. An office digit and colon before it means
# it is not bare: ``Case 2:22cr61`` is read by the group, then skipped.
_OFFICE = r"(?:(?P<office>\d{1,2})\s*:\s*)?"
_DOCKET_BARE = re.compile(
    r"\b" + _OFFICE + r"(?:(?P<yy>\d{2})\s*[- ]?\s*cr\s*[- ]?\s*|cr\s*[- ]?\s*(?P<yy2>\d{2})\s*-\s*)0*(?P<num>\d{1,6})\b",
    re.IGNORECASE,
)
_MONTHS = re.compile(r"(\d{1,3})\s*-?\s*months?\b", re.IGNORECASE)
_YEARS = re.compile(r"(\d{1,3})\s*-?\s*years?\b", re.IGNORECASE)
_LIFE = re.compile(r"\blife\b", re.IGNORECASE)
_STATE = re.compile(
    r"\b(Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|"
    r"Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|"
    r"Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|"
    r"Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|"
    r"North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|"
    r"South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|"
    r"Wisconsin|Wyoming|District of Columbia)\b"
)
_CHARGE = (
    ("production", re.compile(r"produc", re.IGNORECASE)),
    ("enticement", re.compile(r"entic", re.IGNORECASE)),
    ("distribution", re.compile(r"distribut|disseminat|transport", re.IGNORECASE)),
    ("receipt", re.compile(r"receiv|receipt", re.IGNORECASE)),
    ("possession", re.compile(r"possess", re.IGNORECASE)),
)
_STAGE = {
    "arrested": 0, "booked": 0,
    "charged": 1, "indicted": 1,
    "pleaded_guilty": 2, "pled_guilty": 2,
    "convicted": 3, "sentenced": 3,
}
# life is far from any term in months, so life-versus-a-term disagrees
_LIFE_MONTHS = 12000
# state and time are the block, not evidence. A disagreement on either is an
# artifact of how the candidates were chosen, not a sign of the same case.
FIELDS = ("docket_full", "district", "stage", "charge", "agency", "sentence")
_HERE = Path(__file__).resolve().parent
PARAMETERS_PATH = _HERE / "parameters.json"
GOLD_PATH = _HERE / "gold_groups.json"

Docket = Tuple[int, int, int]  # office, year, number


@dataclass(frozen=True)
class Record:
    case_id: str
    source: str
    ordinal: Optional[int]
    status: str
    states: frozenset
    agencies: frozenset
    charges: frozenset
    sentences: frozenset
    district: Optional[str]
    docket_full: frozenset
    operations: frozenset
    docket_bare: frozenset = frozenset()


def extract_dockets(text: str) -> Tuple[Docket, ...]:
    """Office-prefixed federal dockets. A number with no office is dropped."""
    found = []
    for match in _DOCKET.finditer(text or ""):
        if match.group("office") is None:
            continue
        key = (int(match.group("office")), int(match.group("yy")), int(match.group("num")))
        if key not in found:
            found.append(key)
    return tuple(found)


def extract_bare_dockets(text: str) -> Tuple[Tuple[int, int], ...]:
    """(year, number) for dockets printed with no office. Office-prefixed ones are dropped."""
    found = []
    for match in _DOCKET_BARE.finditer(text or ""):
        if match.group("office") is not None:
            continue
        key = (int(match.group("yy") or match.group("yy2")), int(match.group("num")))
        if key not in found:
            found.append(key)
    return tuple(found)


def charge_families(texts: Iterable[str]) -> frozenset:
    found = set()
    blob = " ".join(texts)
    for name, pattern in _CHARGE:
        if pattern.search(blob):
            found.add(name)
    return frozenset(found)


def sentence_months(texts: Iterable[str]) -> frozenset:
    texts = list(texts)
    blob = " ".join(texts)
    if not blob.strip():
        return frozenset()
    found = {int(m.group(1)) for m in _MONTHS.finditer(blob)}
    found.update(int(m.group(1)) * 12 for m in _YEARS.finditer(blob))
    # "25 years to life" is compared by its 25 years. Each text by itself: "20 years" and "to life" are two terms.
    if any(_LIFE.search(OPEN_LIFE_RE.sub(" ", text)) for text in texts):
        found.add(_LIFE_MONTHS)
    return frozenset(found)


def _as_list(value) -> list:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [value]
        return parsed if isinstance(parsed, list) else [parsed]
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _strings(value) -> Tuple[str, ...]:
    out = []
    for item in _as_list(value):
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            text = item.get("charge") or item.get("sentence") or item.get("text") or ""
            if str(text).strip():
                out.append(str(text).strip())
    return tuple(out)


def _ordinal(date_start: Optional[str]) -> Optional[int]:
    raw = (date_start or "").strip()
    for size, fmt in ((10, "%Y-%m-%d"), (7, "%Y-%m")):
        try:
            return datetime.strptime(raw[:size], fmt).toordinal()
        except ValueError:
            continue
    return None


def record_from_parts(
    *,
    case_id: str,
    source: str,
    source_url: str = "",
    date_start: Optional[str] = None,
    status: str = "",
    locations=(),
    agencies=(),
    charges=(),
    sentences=(),
    federal_districts=(),
    operations=(),
    text: str = "",
) -> Record:
    """Build one record. The text is read for the docket and the district, then dropped."""
    charge_text = _strings(charges)
    sentence_text = _strings(sentences)
    stored = tuple(str(x) for x in _as_list(federal_districts))
    full = frozenset(extract_dockets(text or ""))
    return Record(
        case_id=case_id,
        source=(source or "").strip(),
        ordinal=_ordinal(date_start),
        status=(status or "").strip().lower(),
        states=frozenset(_STATE.findall(" ".join(_strings(locations)))),
        agencies=frozenset(s.casefold() for s in _strings(agencies)),
        charges=charge_families(charge_text),
        sentences=sentence_months(sentence_text),
        district=resolve_district(source_url or "", stored, text or ""),
        docket_full=full,
        operations=frozenset(s.casefold() for s in _strings(operations)),
        docket_bare=frozenset() if full else frozenset(extract_bare_dockets(text or "")),
    )


def _close(left: int, right: int) -> bool:
    scale = max(left, right, 1)
    return abs(left - right) <= max(6, 0.25 * scale)


def outcome(field: str, left: Record, right: Record) -> str:
    """agree, disagree, or missing. Missing adds no weight."""
    if field == "docket_full":
        if not left.docket_full or not right.docket_full:
            return "missing"
        if left.docket_full & right.docket_full:
            if left.district and right.district and left.district != right.district:
                return "disagree"
            return "agree"
        return "disagree"
    if field == "district":
        if not left.district or not right.district:
            return "missing"
        return "agree" if left.district == right.district else "disagree"
    if field == "stage":
        if left.status not in _STAGE or right.status not in _STAGE:
            return "missing"
        if left.ordinal is not None and right.ordinal is not None:
            earlier, later = (left, right) if left.ordinal <= right.ordinal else (right, left)
            if _STAGE[earlier.status] > _STAGE[later.status]:
                return "disagree"
        return "agree"
    if field == "charge":
        if not left.charges or not right.charges:
            return "missing"
        return "agree" if left.charges & right.charges else "disagree"
    if field == "state":
        if not left.states or not right.states:
            return "missing"
        return "agree" if left.states & right.states else "disagree"
    if field == "agency":
        if not left.agencies or not right.agencies:
            return "missing"
        return "agree" if left.agencies & right.agencies else "disagree"
    if field == "sentence":
        if not left.sentences or not right.sentences:
            return "missing"
        for one in left.sentences:
            for other in right.sentences:
                if _close(one, other):
                    return "agree"
        return "disagree"
    raise KeyError(field)


def deterministic(left: Record, right: Record) -> bool:
    """Same district and the same office-prefixed docket. Nothing weaker qualifies."""
    if not left.district or left.district != right.district:
        return False
    return bool(left.docket_full & right.docket_full)


def _weight(match_rate: float, unmatch_rate: float) -> float:
    match_rate = min(max(match_rate, 1e-6), 1 - 1e-6)
    unmatch_rate = min(max(unmatch_rate, 1e-6), 1 - 1e-6)
    return max(-10.0, min(10.0, math.log(match_rate / unmatch_rate)))


def fit_weights(matches: Sequence[Tuple[Record, Record]], nonmatches: Sequence[Tuple[Record, Record]]) -> Dict[str, Dict[str, float]]:
    """m from known matches, u from in-block non-matches, Laplace smoothed.

    Pairs where the field is missing are not in the rate. The docket groups
    used as matches must be the training half only.
    """
    weights = {}
    for field in FIELDS:
        match_agree = match_seen = non_agree = non_seen = 0
        for left, right in matches:
            result = outcome(field, left, right)
            if result == "missing":
                continue
            match_seen += 1
            match_agree += result == "agree"
        for left, right in nonmatches:
            result = outcome(field, left, right)
            if result == "missing":
                continue
            non_seen += 1
            non_agree += result == "agree"
        match_rate = (match_agree + 1) / (match_seen + 2)
        unmatch_rate = (non_agree + 1) / (non_seen + 2)
        weights[field] = {
            "m": match_rate,
            "u": unmatch_rate,
            "agree": _weight(match_rate, unmatch_rate),
            "disagree": _weight(1 - match_rate, 1 - unmatch_rate),
            "match_seen": match_seen,
            "nonmatch_seen": non_seen,
        }
    return weights


def score_pair(
    left: Record,
    right: Record,
    weights: Dict[str, Dict[str, float]],
    *,
    hide_docket: bool = False,
    hide_fields: Sequence[str] = (),
) -> Tuple[float, Tuple[str, ...]]:
    hidden = set(hide_fields)
    if hide_docket:
        hidden.add("docket_full")
    total = 0.0
    agreed = []
    for field, column in weights.items():
        if field in hidden:
            continue
        result = outcome(field, left, right)
        if result == "agree":
            total += column["agree"]
            agreed.append(field)
        elif result == "disagree":
            total += column["disagree"]
    return total, tuple(agreed)


def percentile(values: Sequence[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    mix = position - low
    return ordered[low] * (1 - mix) + ordered[high] * mix


def thresholds_from_nonmatches(scores: Sequence[float]) -> Tuple[float, float]:
    """The hard ceiling is the highest non-match score; possible-link is the 99th percentile.

    Known-match scores are not an input. Clearing the ceiling still does not
    assert identity: ``decide`` keeps that for the docket rule.
    """
    if not scores:
        return 0.0, 0.0
    return max(scores), percentile(scores, 0.99)


def facets_for(left: Record, right: Record) -> Tuple[str, ...]:
    found = []
    if left.status in _STAGE and right.status in _STAGE and outcome("stage", left, right) == "agree":
        if _STAGE[left.status] != _STAGE[right.status]:
            found.append("stage_advance")
        else:
            found.append("later_account")
    if left.source and right.source and left.source != right.source:
        found.append("cross_source")
    return tuple(found)


def differences_for(left: Record, right: Record) -> Tuple[str, ...]:
    if left.agencies and right.agencies and left.agencies != right.agencies:
        return ("agencies",)
    return ()


def _conflict(left: Record, right: Record) -> bool:
    """Impossible stage order, or two stated sentences that do not match."""
    return outcome("stage", left, right) == "disagree" or outcome("sentence", left, right) == "disagree"


def decide(
    left: Record,
    right: Record,
    weights: Dict[str, Dict[str, float]],
    link_at: float,
    possible_at: float,
    *,
    hide_docket: bool = False,
    hide_fields: Sequence[str] = (),
) -> dict:
    """One decision for one pair.

    ``same_proceeding`` is the district-and-docket rule only. The score can
    reach ``possible_link`` and no higher. ``link_at`` is the best non-match
    score; beating it is recorded by the report and does not change the label.
    A shared operation name is not a proceeding. An impossible stage order or
    a conflicting sentence is ``non_link`` unless the docket rule fired or the
    pair shares a number printed without an office in one district, which is
    a ``possible_link`` and sets ``shared_number_without_office``.
    Hiding district or docket also turns the docket rule off, so a measurement
    can ask what the other fields do alone.
    """
    hidden = set(hide_fields)
    if hide_docket:
        hidden.add("docket_full")
    det = deterministic(left, right) and "district" not in hidden and "docket_full" not in hidden
    total, agreed = score_pair(left, right, weights, hide_fields=tuple(hidden))
    shared = bool(
        not det
        and left.district
        and left.district == right.district
        and left.docket_bare & right.docket_bare
        and "district" not in hidden
        and "docket_full" not in hidden
    )
    if det:
        decision = "same_proceeding"
        total, agreed = score_pair(left, right, weights, hide_docket=False)
    elif shared:
        decision = "possible_link"
    elif left.operations & right.operations or _conflict(left, right):
        decision = "non_link"
    elif total >= possible_at:
        decision = "possible_link"
    else:
        decision = "non_link"
    return {
        "case_id": left.case_id,
        "other_case_id": right.case_id,
        "decision": decision,
        "score": round(total, 4),
        "deterministic_docket": det,
        "shared_number_without_office": shared,
        "facets": list(facets_for(left, right)) if decision == "same_proceeding" else [],
        "differences": list(differences_for(left, right)) if decision == "same_proceeding" else [],
        "agreed": list(agreed) if decision != "non_link" else [],
    }


def split_name(case_ids: Sequence[str]) -> str:
    """Even hash → train, odd hash → held-out. Stable for a given group."""
    digest = hashlib.sha256("|".join(sorted(case_ids)).encode()).hexdigest()
    return "train" if int(digest[:2], 16) % 2 == 0 else "heldout"


def gold_groups(records: Sequence[Record]) -> List[Tuple[str, ...]]:
    """Groups that share one district and one office-prefixed docket."""
    buckets: Dict[Tuple, List[str]] = {}
    for record in records:
        if not record.district:
            continue
        for key in record.docket_full:
            buckets.setdefault((record.district, key), []).append(record.case_id)
    groups = []
    for ids in buckets.values():
        unique = tuple(sorted(set(ids)))
        if len(unique) >= 2:
            groups.append(unique)
    groups.sort()
    return groups


class Index:
    """In-memory block index. Built once per process from slim records."""

    def __init__(self, records: Sequence[Record]):
        self.by_id = {record.case_id: record for record in records}
        self._state: Dict[str, List[Tuple[int, str]]] = {}
        self._source: Dict[str, List[Tuple[int, str]]] = {}
        self._docket: Dict[Tuple, List[str]] = {}
        for record in records:
            if record.ordinal is not None:
                for state in record.states:
                    self._state.setdefault(state, []).append((record.ordinal, record.case_id))
                self._source.setdefault(record.source, []).append((record.ordinal, record.case_id))
            if record.district:
                for key in record.docket_full:
                    self._docket.setdefault((record.district, key), []).append(record.case_id)
        for rows in self._state.values():
            rows.sort()
        for rows in self._source.values():
            rows.sort()

    def _window(self, rows: Sequence[Tuple[int, str]], ordinal: Optional[int]) -> List[str]:
        if ordinal is None or not rows:
            return []
        # rows are sorted by ordinal; scan the band. Blocks are a few hundred.
        return [case_id for when, case_id in rows if abs(when - ordinal) <= WINDOW_DAYS]

    def candidates(self, case_id: str) -> List[Record]:
        record = self.by_id.get(case_id)
        if record is None:
            return []
        found: List[str] = []
        seen = {case_id}
        def take(ids: Iterable[str]) -> None:
            for other in ids:
                if other not in seen:
                    seen.add(other)
                    found.append(other)
        for state in sorted(record.states):
            take(self._window(self._state.get(state, ()), record.ordinal))
        if not record.states:
            take(self._window(self._source.get(record.source, ()), record.ordinal))
        if record.district:
            for key in record.docket_full:
                take(self._docket.get((record.district, key), ()))
        return [self.by_id[other] for other in found]


def iter_block_pairs(index: Index):
    """Each blocked pair once, in a stable order."""
    yielded: Set[Tuple[str, str]] = set()

    def emit(left_id: str, right_id: str):
        if left_id == right_id:
            return None
        pair = (left_id, right_id) if left_id < right_id else (right_id, left_id)
        if pair in yielded:
            return None
        yielded.add(pair)
        return pair

    for state in sorted(index._state):
        rows = index._state[state]
        for i, (when, left_id) in enumerate(rows):
            for other_when, right_id in rows[i + 1:]:
                if other_when - when > WINDOW_DAYS:
                    break
                pair = emit(left_id, right_id)
                if pair:
                    yield pair
    for source in sorted(index._source):
        rows = index._source[source]
        for i, (when, left_id) in enumerate(rows):
            left = index.by_id[left_id]
            for other_when, right_id in rows[i + 1:]:
                if other_when - when > WINDOW_DAYS:
                    break
                right = index.by_id[right_id]
                if left.states and right.states:
                    continue
                pair = emit(left_id, right_id)
                if pair:
                    yield pair
    for key in sorted(index._docket, key=str):
        ids = sorted(index._docket[key])
        for i, left_id in enumerate(ids):
            for right_id in ids[i + 1:]:
                pair = emit(left_id, right_id)
                if pair:
                    yield pair


def _pair_records(index: Index, pair: Tuple[str, str]) -> Tuple[Record, Record]:
    return index.by_id[pair[0]], index.by_id[pair[1]]


def sample_nonmatches(index: Index, gold_pairs: Set[Tuple[str, str]], *, size: int = 4000, seed: int = 114) -> List[Tuple[str, str]]:
    """Reservoir sample of blocked pairs that are not known docket matches."""
    rng = random.Random(seed)
    chosen: List[Tuple[str, str]] = []
    seen = 0
    for pair in iter_block_pairs(index):
        if pair in gold_pairs:
            continue
        seen += 1
        if len(chosen) < size:
            chosen.append(pair)
        else:
            slot = rng.randrange(seen)
            if slot < size:
                chosen[slot] = pair
    return chosen


def evaluate(records: Sequence[Record], *, nonmatch_size: int = 4000) -> dict:
    """Fit on the training docket groups. Report the held-out docket-hidden recall.

    The training recall is not a result. The thresholds come from non-match
    scores with the docket hidden, then the held-out pairs are scored once.
    """
    index = Index(records)
    groups = gold_groups(records)
    train_ids = [group for group in groups if split_name(group) == "train"]
    held_ids = [group for group in groups if split_name(group) == "heldout"]
    gold_pairs = set()
    train_pairs: List[Tuple[Record, Record]] = []
    held_pairs: List[Tuple[Record, Record]] = []
    for group, dest in ((train_ids, train_pairs), (held_ids, held_pairs)):
        for ids in group:
            for i, left_id in enumerate(ids):
                for right_id in ids[i + 1:]:
                    pair = (left_id, right_id) if left_id < right_id else (right_id, left_id)
                    gold_pairs.add(pair)
                    dest.append(_pair_records(index, pair))
    non_ids = sample_nonmatches(index, gold_pairs, size=nonmatch_size)
    non_pairs = [_pair_records(index, pair) for pair in non_ids]
    weights = fit_weights(train_pairs, non_pairs)
    hidden = [score_pair(left, right, weights, hide_docket=True)[0] for left, right in non_pairs]
    link_at, possible_at = thresholds_from_nonmatches(hidden)

    def recall(pairs: Sequence[Tuple[Record, Record]], hide_fields: Sequence[str] = ()) -> dict:
        if not pairs:
            return {"pairs": 0, "at_possible_link": 0, "above_every_training_nonmatch": 0,
                    "recall_possible_link": None}
        possible = above = 0
        for left, right in pairs:
            result = decide(
                left, right, weights, link_at, possible_at,
                hide_docket=True, hide_fields=hide_fields,
            )
            possible += result["decision"] == "possible_link"
            above += score_pair(
                left, right, weights, hide_docket=True, hide_fields=hide_fields,
            )[0] > link_at
        return {
            "pairs": len(pairs),
            "at_possible_link": possible,
            "recall_possible_link": round(possible / len(pairs), 4),
            "above_every_training_nonmatch": above,
        }

    proxy = _failure_proxy(index, weights, link_at, possible_at)
    return {
        "split": SPLIT_VERSION,
        "window_days": WINDOW_DAYS,
        "gold_groups": len(groups),
        "deterministic_pairs": len(gold_pairs),
        "train_groups": len(train_ids),
        "heldout_groups": len(held_ids),
        "nonmatch_sample": len(non_pairs),
        "thresholds": {"highest_nonmatch": round(link_at, 4), "possible": round(possible_at, 4)},
        "weights": {
            field: {key: round(value, 6) if isinstance(value, float) else value for key, value in column.items()}
            for field, column in weights.items()
        },
        "heldout": recall(held_pairs),
        "heldout_without_district": recall(held_pairs, hide_fields=("district",)),
        "records_with_district": sum(1 for record in records if record.district),
        "records_without_district": sum(1 for record in records if not record.district),
        "precision": PRECISION,
        "recall_scope": RECALL_SCOPE,
        "failure_proxy": proxy,
    }


def _failure_proxy(index: Index, weights, link_at: float, possible_at: float) -> dict:
    """Possible-links, and pairs the conflict rule dropped out of that band.

    Not a precision. ``probabilistic_same_proceeding`` stays zero: the score
    never asserts identity.
    """
    possible = vetoed = 0
    for left_id, right_id in iter_block_pairs(index):
        left, right = _pair_records(index, (left_id, right_id))
        if deterministic(left, right) or (left.operations & right.operations):
            continue
        total = score_pair(left, right, weights, hide_docket=False)[0]
        if total < possible_at:
            continue
        if _conflict(left, right):
            vetoed += 1
        else:
            possible += 1
    return {
        "probabilistic_same_proceeding": 0,
        "possible_links": possible,
        "dropped_for_stage_or_sentence_conflict": vetoed,
        "note": "not a precision estimate",
    }


def load_records_with_text(db_path: Path) -> List[Record]:
    """Read-only load. Docket and district are taken from the text, which is then dropped."""
    import sqlite3
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT c.id, c.source, c.source_url, c.date_start, c.extracted_features,
                   json_extract(c.raw_data, '$.case_text') AS case_text,
                   p.status, p.charges, p.sentences
            FROM cases c
            LEFT JOIN prosecution_outcomes p ON p.case_id = c.id
            ORDER BY c.id
            """
        ).fetchall()
    finally:
        conn.close()
    records = []
    for row in rows:
        try:
            features = json.loads(row["extracted_features"] or "{}")
        except json.JSONDecodeError:
            features = {}
        legal = features.get("legal_context") if isinstance(features.get("legal_context"), dict) else {}
        records.append(record_from_parts(
            case_id=row["id"] or "",
            source=row["source"] or "",
            source_url=row["source_url"] or "",
            date_start=row["date_start"],
            status=row["status"] or "",
            locations=features.get("locations") or (),
            agencies=features.get("agencies_involved") or (),
            charges=row["charges"],
            sentences=row["sentences"],
            federal_districts=(legal or {}).get("federal_districts") or (),
            operations=(legal or {}).get("operations") or (),
            text=row["case_text"] or "",
        ))
    return records


def default_db() -> Path:
    env = __import__("os").environ.get("CASELINKER_DB")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[2]
    local = repo / "caselinker.db"
    if local.is_file():
        return local
    sibling = repo.parent / "CaseLinker" / "caselinker.db"
    return sibling if sibling.is_file() else local


def load_parameters(path: Optional[Path] = None) -> dict:
    raw = json.loads((path or PARAMETERS_PATH).read_text(encoding="utf-8"))
    weights = raw["weights"]
    return {
        "weights": weights,
        "link_at": raw["thresholds"]["highest_nonmatch"],
        "possible_at": raw["thresholds"]["possible"],
        "precision": raw.get("precision", PRECISION),
        "recall_scope": raw.get("recall_scope", RECALL_SCOPE),
        "heldout": raw.get("heldout"),
    }


_CACHE: dict = {}


def links_for_case(case_id: str, *, db_path: Optional[Path] = None, limit: int = 20) -> dict:
    """Score one case against its block. Does not fit weights and does not scan every pair."""
    db = Path(db_path) if db_path else default_db()
    if not db.is_file():
        return {"error": f"sqlite database not found: {db}", "write": False, "tool_kind": "READ"}
    if not PARAMETERS_PATH.is_file():
        return {
            "error": "parameters.json is missing; run python -m caselinker.linkage.report --write",
            "write": False,
            "tool_kind": "READ",
        }
    stamp = (db.stat().st_mtime_ns, PARAMETERS_PATH.stat().st_mtime_ns, str(db))
    if _CACHE.get("stamp") != stamp:
        _CACHE.clear()
        _CACHE["stamp"] = stamp
        _CACHE["records"] = load_records_with_text(db)
        _CACHE["index"] = Index(_CACHE["records"])
        _CACHE["parameters"] = load_parameters()
    index: Index = _CACHE["index"]
    if case_id not in index.by_id:
        return {
            "error": "case not in the local database",
            "case_id": case_id,
            "write": False,
            "tool_kind": "READ",
            "precision": PRECISION,
        }
    params = _CACHE["parameters"]
    record = index.by_id[case_id]
    candidates = index.candidates(case_id)
    ranked = []
    for other in candidates:
        result = decide(record, other, params["weights"], params["link_at"], params["possible_at"])
        if result["decision"] == "non_link":
            continue
        ranked.append(result)
    ranked.sort(key=lambda item: (item["decision"] != "same_proceeding", not item["shared_number_without_office"], -item["score"], item["other_case_id"]))
    shown = ranked[: max(0, limit)]
    return {
        "write": False,
        "tool_kind": "READ",
        "mutated": False,
        "db": "sqlite-ro",
        "case_id": case_id,
        "names": "off",
        "same_person_other_proceeding": "not computed",
        "identity": "same_proceeding is a shared district and office-prefixed docket. The score never asserts it.",
        "precision": PRECISION,
        **({
            "possible_link": NO_DISTRICT,
            "records_without_district": sum(1 for item in index.by_id.values() if not item.district),
        } if not record.district else {}),
        "recall_scope": RECALL_SCOPE,
        "recall": "not computed on this call; run python -m caselinker.linkage.report",
        "failure_proxy": "not computed on this call",
        "candidates_scored": len(candidates),
        "candidates_without_district": {
            "count": sum(1 for other in candidates if not other.district),
            "note": (
                "These candidates have no resolved district, so they can only "
                "come out as non_link. Their absence from links is not evidence "
                "that no state or NCMEC record exists."
            ),
        },
        "links_returned": len(shown),
        "links_above_nonlink": len(ranked),
        "truncated": len(ranked) > len(shown),
        "links": shown,
    }


def name_resolution_count(pairs: Iterable[Tuple[Set[str], Set[str], bool]]) -> int:
    """How many pairs a local name comparison would mark as another proceeding.

    Each item is (surnames of the first record, surnames of the second, whether
    the proceeding evidence already disagrees). The sets are the caller's.
    The count is the only thing returned.
    """
    changed = 0
    for left_names, right_names, proceeding_disagrees in pairs:
        if proceeding_disagrees and left_names and right_names and (left_names & right_names):
            changed += 1
    return changed
