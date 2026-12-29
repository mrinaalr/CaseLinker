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
release in the corpus is about child exploitation, so a shared name is then a coincidence. A name or a file
name is also not enough when the case was opened long after the release: a release cannot be about it, so it
is another person, or a later case against the same one.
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
# A capital "V." inside a line is a middle initial unless the government stands before it. Scans often read "v." as "Vv.".
# New York's federal courts write "- against -".
_VERSUS = re.compile(
    r"(?m)(?:^|(?<=[\s)]))(?:v|vs|V[vs])\s?\.(?=\s)|(?:^\s*|(?<=AMERICA\s)|(?<=America\s)|(?<=STATES\s)|(?<=States\s))(?:V|VS)\s?\.(?=\s)|"
    r"^[ \t]*-+\s?(?:against|AGAINST|vs?\.?|VS?\.?)\s?-+[ \t]*$")
# Where the parties end. Lawyers, judges and agents are named after these.
_PARTIES_END = re.compile(
    r"\bdefendants?\b|\battorneys?\b|\bjudge\W*$|\bgrand\s+jury\b|\bassigned\b|\breferred\b|\bcounsel\b|\bagent\b|\bUSM\b|\bcomes?\s+now\b|"
    r"\bthe\s+(?:united|parties)\b|^\W*(?-i:I)\s?,", re.I)
# On pleading paper the first name after the "v." can be the prosecutor's: a bar number beside it, the office below it.
_COUNSEL = re.compile(r"^[^\n]*\([^)\n]*\d{5,6}\)|^[^\n]*\n\s*(?:acting\s+)?(?:assistant\s+)?(?:united\s+states|u\.?\s?s\.?)\s+attorney\b", re.I)
_APPEARS = re.compile(r"\bby\s*:\s*$", re.I)  # "UNITED STATES OF AMERICA by:" lists who came to court
# A title ends the parties too, but some forms print it between the "v." and the name.
_TITLE = re.compile(r"\bjudge\b|\b(?:judgment|indictment|information|complaint|memorandum|agreement|plea|order)\b|\bdate\s+filed\b", re.I)
_NUMBER_OR_STAMP = re.compile(
    r"\bcriminal\s+(?:no|case|action|number|docket)\b|\b(?:case|cause|docket|magistrate|mag|cr|crim|mj)\.?\s*(?:no|number|n[°º])\b|\bcase\s?:|"
    r"^\W*no\s?[.:]|\bfiled\b|\bunder\s+seal\b|\d[-:]\s?(?:cr|mj)\b", re.I)
_CASE_YEAR = re.compile(r"\b(\d{2})\s?-\s?(?:cr|mj)\s?-\s?\d", re.I)
_DOCKET_PARTY = re.compile(r"\bDefendant\s*\(\d+\)\s*\n\s*([^\n]+)")
_ALIAS = re.compile(r"\b(?:a/?k/?a|also\s+known\s+as|aka|d/?b/?a|f/?k/?a)\b[^\n]*(?:\n\s*[\"“][^\n]*)*", re.I)
_NAME = re.compile(r"^[A-Z][A-Za-z'’.-]*(?:\s+[A-Z][A-Za-z'’.-]*){1,4}$")
# A release thanks its prosecutor and names its judge. An "attorney" or an "officer" can be the defendant.
_OFFICIAL = re.compile(r"\b(?:(?:united\s+states|u\.?\s?s\.?|district|state['’]?s)\s+attorney|attorney\s+general|judge|special\s+agent(?:\s+in\s+charge)?)\s+$", re.I)
_NOT_A_NAME = frozenset(
    """case cr crim criminal no number filed under seal court district division united states of america indictment information complaint
    doe judge magistrate count counts violations violation the and in for section title usc grand jury charges sealed document page judgment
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
    listed = [found[1] for found in _DOCKET_PARTY.finditer(text)]
    if listed:
        return {key for line in listed for key in _names_in(line)}
    versus = _VERSUS.search(text[:3000])
    keys: Set[str] = set()
    lines = _ALIAS.sub("\n", text[versus.end() : versus.end() + 600]).split("\n") if versus else []
    for at, line in enumerate(lines):
        if _COUNSEL.match("\n".join(lines[at : at + 2])) or _APPEARS.search(line):
            break
        end, title, number = (pattern.search(line) for pattern in (_PARTIES_END, _TITLE, _NUMBER_OR_STAMP))
        keys |= _names_in(line[: min((found.start() for found in (end, title, number) if found), default=len(line))])
        if end or (title and keys):
            break
    return keys


def _names_in(line: str) -> Set[str]:
    keys = set()
    for piece in re.split(r"[,;)(\]\[|:_]+|\band\b", line):
        piece = re.sub(r"^\W*D-?\d+\b", "", piece)  # Michigan's captions number the defendants
        piece = re.sub(r"\s+", " ", re.sub(r"^\W+|\W+$|\b\d+\b", " ", piece)).strip()
        if _NAME.match(piece) and not {w.strip(".").lower() for w in piece.split()} & _NOT_A_NAME:
            key = name_key(piece)
            if key:
                keys.add(key)
    return keys


def opened(record: Dict[str, Any]) -> Optional[int]:
    """The year in the case number a filing prints first, the earliest when the filings print several."""
    return min(filter(None, (case_year(filing["pages"][0]["text"]) for filing in record["filings"])), default=None)


def case_year(text: str) -> Optional[int]:
    """The year in the first case number of a text."""
    found = _CASE_YEAR.search(text)
    return 2000 + int(found[1]) if found else None


def too_old(released: Any, year: Optional[int]) -> bool:
    """Whether a release came out before the year in front of the case. An arrest can be news a year before the
    federal case number."""
    written = str(released or "")[:4]
    return bool(year and written.isdigit() and int(written) < year - 1)


def _state(district: str) -> str:
    return "state " + district.split("District of ", 1)[-1]


def defendant_keys(filings: Iterable[Dict[str, Any]], district: Optional[str]) -> List[str]:
    """A match key for each defendant on the captions, tied to the place."""
    names = {name for filing in filings for name in caption_defendants(filing["pages"][0]["text"])} if district else ()
    return sorted(_key("defendant", name, place) for name in names for place in (district, _state(str(district))))


def court_keys(record: Dict[str, Any], district: Optional[str]) -> List[str]:
    """Match keys of a court case, read from its captions: each defendant and the case number, tied to the place."""
    if not district:
        return []
    keys = set(defendant_keys(record["filings"], district))
    for filing in record["filings"]:
        for docket in extract_dockets(filing["pages"][0]["text"])[:1]:  # the filing's own number comes first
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
        if _OFFICIAL.search(text[max(0, int(start) - 60) : int(start)]):
            continue
        name = name_key(re.sub(r"['’]s$", "", text[int(start) : int(end)]))
        if name:
            keys.update({_key("defendant", name, place): "defendant" for place in places})
    if district:
        for docket in extract_dockets(text):
            keys[_key("docket", ".".join(map(str, docket)), district)] = "docket"
    return keys


def links_for(cases: Sequence[Dict[str, Any]], releases: Iterable[Tuple[str, str, Dict[str, Any], str]]) -> List[Tuple[str, str, str]]:
    """(court case id, press case id, method) for every pair. ``releases`` yields (id, url, features, text).

    The method is ``codefendant`` when the release names a defendant of the case and not one its judgment names.
    The sentence is then someone else's.
    """
    named = {name: case["id"] for case in cases for name in (str(case["id"]).removeprefix(ID_PREFIX), *(case.get("file_keys") or ()))}
    wanted: Dict[str, Set[str]] = {}
    by_number_only: Set[str] = set()
    place: Dict[str, str] = {}
    year = {case["id"]: case.get("opened") for case in cases}
    judged = {case["id"]: set(case.get("judged_keys") or ()) for case in cases}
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
        released = (features.get("date_range") or {}).get("start")
        states = () if district else sorted(set(_STATE.findall(" ".join(map(str, features.get("locations") or ())))))
        if press_id in named and named[press_id] not in by_number_only and not too_old(released, year[named[press_id]]):
            court = place[named[press_id]]
            known = bool(court and (district or states))
            by_file[(named[press_id], press_id)] = (district == court if district else _state(court)[6:] in states) if known else None
        keys = press_keys(text, features.get("person_spans") or (), district, states)
        for key, method in keys.items():
            for case_id in wanted.get(key, ()):
                if method == "defendant" and (case_id in by_number_only or too_old(released, year[case_id])):
                    continue
                found[(case_id, press_id)] = method  # a docket number comes after the names, so it wins
        for case_id in {case_id for key, method in keys.items() if method == "defendant" for case_id in wanted.get(key, ())}:
            if (case_id, press_id) in found and judged[case_id] and not judged[case_id] & set(keys):
                found[(case_id, press_id)] = "codefendant"
    pointed = {case_id for case_id, _ in found}
    for pair, agrees in by_file.items():
        if agrees or (agrees is None and pair[0] not in pointed):
            found.setdefault(pair, "file_name")
    return sorted((case_id, press_id, method) for (case_id, press_id), method in found.items())
