"""Which press releases are about the same prosecution as a court case.

Both are public. The name in the filing's caption and the names in the release are compared in memory.
Only the pair of case ids and the reason are kept, never a name or a docket number.

A release is linked when one of these holds:

* ``docket``: the release prints the case number, in the same district;
* ``defendant``: the release names a defendant from the caption, in the same district. Where the release
  names no federal district, the state has to match;
* ``file_name``: the file was named after the press case, as in ``pacer_azicac_case_003_indictment.pdf``. A
  press id can have changed since the file was named, so this is dropped when the release is about another
  place, or says nothing of its place while the caption points to other releases.

A name is never enough when the charges are plainly about something else, such as export control: every
release in the corpus is about child exploitation, so a shared name is then a coincidence.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from caselinker.linkage.districts import resolve_district
from caselinker.linkage.engine import _STATE, extract_dockets
from caselinker.processing.court.facts import is_child_offense
from caselinker.processing.field_assertions.people_mask import NAME_SUFFIXES

ID_PREFIX = "pacer_"

_SALT = secrets.token_bytes(16)  # new in every process, so a key means nothing outside it
# A capital "V." inside a line is a middle initial unless the government stands before it.
_VERSUS = re.compile(r"(?m)(?:^|(?<=[\s)]))(?:v|vs)\s?\.(?=\s)|(?:^\s*|(?<=AMERICA\s)|(?<=America\s)|(?<=STATES\s)|(?<=States\s))(?:V|VS)\s?\.(?=\s)")
# What follows the parties in a caption. Lawyers, judges and agents are named after these.
_CAPTION_ENDS = re.compile(
    r"\bdefendants?\b|\battorneys?\b|\bjudge\b|\bjudgment\b|\bindictment\b|\binformation\b|\bcomplaint\b|\bgrand\s+jury\b|\bassigned\b|"
    r"\breferred\b|\bdate\s+filed\b|\bmemorandum\b|\bagreement\b|\bplea\b|\border\b|\bcounsel\b|\bUSM\b|\bcomes?\s+now\b|\bthe\s+(?:united|parties)\b", re.I)
_DOCKET_PARTY = re.compile(r"\bDefendant\s*\(\d+\)\s*\n\s*([^\n]+)")
_ALIAS = re.compile(r"\b(?:a/?k/?a|also\s+known\s+as|aka|d/?b/?a|f/?k/?a)\b[^\n]*(?:\n\s*[\"“][^\n]*)*", re.I)
_NAME = re.compile(r"^[A-Z][A-Za-z'’.-]*(?:\s+[A-Z][A-Za-z'’.-]*){1,4}$")
_NOT_A_NAME = frozenset(
    """case cr crim criminal no number filed under seal court district division united states of america indictment information complaint
    judge magistrate count counts violations violation the and in for section title usc grand jury charges sealed document page judgment
    docket honorable hon southern northern eastern western middle central superseding offense plaintiff""".split()
)


def _key(*parts: str) -> str:
    return hashlib.blake2b("|".join(parts).encode(), key=_SALT, digest_size=12).hexdigest()


def name_key(name: str) -> Optional[str]:
    """One key for "JOHN Q. PUBLIC, Jr." and "John Public"."""
    words = [w.strip(".,'’").lower() for w in name.split()]
    words = [w for w in words if len(w) > 1 and w not in NAME_SUFFIXES]
    return _key("name", words[0], words[-1]) if len(words) >= 2 else None


def caption_defendants(text: str) -> Set[str]:
    """Name keys of the defendants on the first page of a filing or a docket sheet."""
    pieces = [found[1] for found in _DOCKET_PARTY.finditer(text)]
    versus = _VERSUS.search(text[:3000]) if not pieces else None
    if versus:
        party = text[versus.end() : versus.end() + 600]
        ends = _CAPTION_ENDS.search(party)
        party = _ALIAS.sub("\n", party[: ends.start()] if ends else party)
        pieces = re.split(r"[\n,;)(\]\[|:_]+|\band\b", party)
    keys = set()
    for piece in pieces:
        piece = re.sub(r"\s+", " ", re.sub(r"^\W+|\W+$|\b\d+\b", " ", piece)).strip()
        if _NAME.match(piece) and not {w.strip(".").lower() for w in piece.split()} & _NOT_A_NAME:
            key = name_key(piece)
            if key:
                keys.add(key)
    return keys


def _state(district: str) -> str:
    return "state " + district.split("District of ", 1)[-1]


def court_keys(record: Dict[str, Any], district: Optional[str]) -> List[str]:
    """Match keys of a court case, read from its captions: each defendant and the case number, tied to the place."""
    if not district:
        return []
    keys = set()
    for filing in record["filings"]:
        text = filing["pages"][0]["text"]
        for name in caption_defendants(text):
            keys |= {_key("defendant", name, district), _key("defendant", name, _state(district))}
        for docket in extract_dockets(text)[:1]:  # the filing's own number comes first
            keys.add(_key("docket", ".".join(map(str, docket)), district))
    return sorted(keys)


def docket_keys(parties: Iterable[str], docket_number: str, district: Optional[str]) -> List[str]:
    """The same keys for a docket that is only listed, such as a RECAP search result."""
    if not district:
        return []
    keys = [_key("defendant", name, district) for name in map(name_key, parties) if name]
    return keys + [_key("docket", ".".join(map(str, number)), district) for number in extract_dockets(docket_number)[:1]]


def press_keys(text: str, spans: Iterable[Sequence[int]], district: Optional[str], states: Iterable[str] = ()) -> Dict[str, str]:
    """Match key -> method for one release."""
    places = [district] if district else ["state " + state for state in states]
    keys = {}
    for start, end in spans if places else ():
        name = name_key(re.sub(r"['’]s$", "", text[int(start) : int(end)]))
        if name:
            keys.update({_key("defendant", name, place): "defendant" for place in places})
    if district:
        for docket in extract_dockets(text):
            keys[_key("docket", ".".join(map(str, docket)), district)] = "docket"
    return keys


def links_for(cases: Sequence[Dict[str, Any]], releases: Iterable[Tuple[str, str, Dict[str, Any], str]]) -> List[Tuple[str, str, str]]:
    """(court case id, press case id, method) for every pair. ``releases`` yields (id, url, features, text)."""
    named = {str(case["id"]).removeprefix(ID_PREFIX): case["id"] for case in cases}
    wanted: Dict[str, Set[str]] = {}
    by_number_only: Set[str] = set()
    place: Dict[str, str] = {}
    for case in cases:
        for key in case.get("link_keys") or ():
            wanted.setdefault(key, set()).add(case["id"])
        legal = (case.get("extracted_features") or {}).get("legal_context") or {}
        place[case["id"]] = (legal.get("federal_districts") or [""])[0]
        if legal.get("statutes") and not any(map(is_child_offense, legal["statutes"])):
            by_number_only.add(case["id"])
    found: Dict[Tuple[str, str], str] = {}
    by_file: Dict[Tuple[str, str], Optional[bool]] = {}  # does the place agree? None when either is unknown
    for press_id, url, features, text in releases:
        if not wanted and press_id not in named:
            continue
        stored = tuple((features.get("legal_context") or {}).get("federal_districts") or ())
        district = resolve_district(url or "", stored, text)
        states = () if district else sorted(set(_STATE.findall(" ".join(map(str, features.get("locations") or ())))))
        if press_id in named:
            court = place[named[press_id]]
            known = bool(court and (district or states))
            by_file[(named[press_id], press_id)] = (district == court if district else _state(court)[6:] in states) if known else None
        for key, method in press_keys(text, features.get("person_spans") or (), district, states).items():
            for case_id in wanted.get(key, ()):
                if method == "defendant" and case_id in by_number_only:
                    continue
                found[(case_id, press_id)] = method  # a docket number comes after the names, so it wins
    pointed = {case_id for case_id, _ in found}
    for pair, agrees in by_file.items():
        if agrees or (agrees is None and pair[0] not in pointed):
            found.setdefault(pair, "file_name")
    return sorted((case_id, press_id, method) for (case_id, press_id), method in found.items())
