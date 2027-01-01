"""What a court case's filings state, each value with the filing and page it came from.

No model reads anything here. A rule fires on fixed wording or it does not, and a value nobody states
stays unknown.

What a filing may say depends on what it is. Only a judgment states a sentence or a conviction. An
indictment states charges, which are allegations. A plea agreement states what the defendant admits.
A docket sheet records court business and states no conduct. ``STANDING`` carries that onto every fact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

CHARGING = ("complaint", "indictment", "superseding_indictment", "information", "superseding_information")
JUDGMENTS = ("judgment", "amended_judgment")
# Filings that tell the story of the offense. Legal argument is kept apart from what a party swore to or admitted.
NARRATIVE = (
    "complaint", "plea_agreement", "statement_of_facts", "statement_of_offense", "stipulation_of_facts",
    "factual_basis", "factual_proffer", "findings_of_fact", "plea_transcript",
)
ARGUMENT = ("sentencing_memorandum", "trial_brief", "brief")

STANDING = {
    "complaint": "SWORN_AFFIDAVIT",
    "indictment": "ALLEGATION",
    "superseding_indictment": "ALLEGATION",
    "information": "ALLEGATION",
    "superseding_information": "ALLEGATION",
    "plea_agreement": "ADMITTED",
    "statement_of_facts": "ADMITTED",
    "statement_of_offense": "ADMITTED",
    "stipulation_of_facts": "ADMITTED",
    "factual_basis": "ADMITTED",
    "factual_proffer": "ADMITTED",
    "plea_transcript": "ADMITTED_UNDER_OATH",
    "findings_of_fact": "JUDICIAL_FINDING",
    "judgment": "JUDICIAL_FINDING",
    "amended_judgment": "JUDICIAL_FINDING",
    "opinion": "JUDICIAL_FINDING",
    "sentencing_memorandum": "ADVOCACY",
    "trial_brief": "ADVOCACY",
    "brief": "ADVOCACY",
    "docket": "PROCEDURAL",
}


@dataclass(frozen=True)
class Fact:
    field: str
    value: Any
    filing_id: str
    page: int
    start: int  # offsets into the page's text
    end: int
    standing: str
    count: Optional[int] = None  # the count of the charging document it belongs to


# --- offenses ---------------------------------------------------------------------------------

# (title, section, first subsections it must start with) -> (charge as the press readers word it, topics).
# The first row that fits wins, so a subsection row comes before its section.
OFFENSES: Tuple[Tuple[str, str, Tuple[str, ...], str, Tuple[str, ...]], ...] = (
    ("18", "2251", ("(d)",), "advertising child pornography", ("csam", "distribution")),
    ("18", "2251", (), "production of child pornography", ("csam", "production")),
    ("18", "2251A", (), "selling or buying of children", ("trafficking",)),
    ("18", "2252", ("(a)(4)", "(a)(5)"), "possession of child pornography", ("csam", "possession")),
    ("18", "2252", ("(a)(1)",), "transportation of child pornography", ("csam", "distribution")),
    ("18", "2252", ("(a)(2)", "(a)(3)"), "receipt or distribution of child pornography", ("csam", "distribution")),
    ("18", "2252", (), "child pornography", ("csam",)),
    ("18", "2252A", ("(a)(5)",), "possession of child pornography", ("csam", "possession")),
    ("18", "2252A", ("(a)(1)",), "transportation of child pornography", ("csam", "distribution")),
    ("18", "2252A", ("(a)(2)", "(a)(3)", "(a)(4)"), "receipt or distribution of child pornography", ("csam", "distribution")),
    ("18", "2252A", ("(g)",), "child exploitation enterprise", ("csam",)),
    ("18", "2252A", (), "child pornography", ("csam",)),
    ("18", "2260", (), "production of child pornography for importation", ("csam", "production")),
    ("18", "2260A", (), "offense by a registered sex offender", ()),
    ("18", "1466A", (), "obscene visual representations of child sexual abuse", ("csam",)),
    ("18", "1470", (), "transfer of obscene material to a minor", ()),
    ("18", "1591", (), "sex trafficking", ("trafficking",)),  # of a minor, or of an adult by force
    ("18", "1594", (), "conspiracy to commit sex trafficking", ("trafficking",)),
    ("18", "2421", (), "transportation for illegal sexual activity", ()),
    ("18", "2422", (), "coercion and enticement of a minor", ()),
    ("18", "2423", ("(a)",), "transportation of a minor", ()),
    ("18", "2423", (), "travel with intent to engage in illicit sexual conduct", ()),
    ("18", "2425", (), "use of interstate facilities to transmit information about a minor", ()),
    ("18", "2241", (), "aggravated sexual abuse", ("hands_on",)),
    ("18", "2242", (), "sexual abuse", ("hands_on",)),
    ("18", "2243", (), "sexual abuse of a minor", ("hands_on",)),
    ("18", "2244", (), "abusive sexual contact", ("hands_on",)),
    ("18", "2250", (), "failure to register as a sex offender", ()),
    ("18", "2261A", (), "cyberstalking", ()),
    ("18", "1201", (), "kidnapping", ()),
    ("18", "875", (), "interstate threats or extortion", ("sextortion",)),
    ("18", "873", (), "blackmail", ("sextortion",)),
    ("18", "880", (), "receiving the proceeds of extortion", ()),
    ("18", "1030", (), "computer fraud and abuse", ()),
    ("18", "1028A", (), "aggravated identity theft", ()),
    ("18", "1343", (), "wire fraud", ()),
    ("18", "1349", (), "conspiracy to commit wire fraud", ()),
    ("18", "1956", (), "money laundering", ()),
    ("18", "1957", (), "money laundering", ()),
    ("18", "1958", (), "murder for hire", ()),
    ("18", "1959", (), "violent crime in aid of racketeering", ()),
    ("18", "1962", (), "racketeering conspiracy", ()),
    ("18", "1952", (), "interstate travel in aid of racketeering", ()),
    ("18", "1512", (), "witness or evidence tampering", ()),
    ("18", "1519", (), "destruction of records", ()),
    ("18", "1001", (), "false statements", ()),
    ("18", "371", (), "conspiracy", ()),
    ("18", "922", (), "unlawful possession of a firearm", ()),
    ("18", "924", ("(c)",), "use of a firearm in a crime of violence", ()),
    ("21", "841", (), "distribution of a controlled substance", ()),
    ("21", "846", (), "conspiracy to distribute a controlled substance", ()),
)

_SECTION = r"\d{3,5}[A-Z]?(?:\s?\([A-Za-z0-9]{1,4}\))*"
_ITEM = rf"(?:{_SECTION}|\([A-Za-z0-9]{{1,4}}\)(?:\([A-Za-z0-9]{{1,4}}\))*)"
_CITATION = re.compile(
    rf"(?:\b(?P<a>\d{{1,2}})\s*(?:U\.?\s?S\.?\s?C\.?(?:\s*A\.)?|:(?=\d{{3,4}}))|\bTitle\s+(?P<b>\d{{1,2}}),?\s+(?:of\s+the\s+)?United\s+States\s+Code,?)"
    rf"\s*(?:§+|\$+|SS|Sections?|Secs?\.?)*\s*(?P<list>{_SECTION}(?:\s*(?:,|;|&|and|,\s*and|or)\s*(?:§+\s*|Sections?\s+)?{_ITEM})*)",
    re.I,
)


def statutes_in(text: str) -> Iterator[Tuple[str, str, str, int, int]]:
    """(title, section, subsections, start, end) for every citation, "§§ 2251(a) and (e)" as two."""
    for cited in _CITATION.finditer(text):
        title, section = cited["a"] or cited["b"], ""
        for item in re.finditer(_ITEM, cited["list"]):
            piece = re.sub(r"\s", "", item[0])
            number = re.match(r"\d{3,5}[A-Za-z]?(?![a-z])", piece)
            if number:
                section = number[0].upper()
                piece = piece[number.end() :]
            piece = re.sub(r"(?<=\))\([lI]\)", "(1)", piece)  # how a scan reads "(a)(1)"
            yield title, section, piece, cited.start(), cited.end()


# Subsections that set the punishment, or reach attempts, for the section's own offenses.
_PENALTY = {"2251": "(e)", "2252": "(b)", "2252A": "(b)", "1591": "(b)", "2423": "(e)", "2260": "(c)"}


def offense(title: str, section: str, subsections: str) -> Optional[Tuple[str, Tuple[str, ...]]]:
    """(charge, topics) of a statute that defines an offense. Penalty and forfeiture sections have none."""
    if title == "18" and subsections.lower().startswith(_PENALTY.get(section, "\n")):
        return None
    for row_title, row_section, starts, label, topics in OFFENSES:
        if (row_title, row_section) == (title, section) and (not starts or subsections.startswith(starts)):
            return label, topics
    return None


# Sections whose victim is a child, or is in the cases this corpus is about.
_CHILD_SECTIONS = frozenset("1466A 1470 1591 1594 2241 2243 2250 2251 2251A 2252 2252A 2260 2260A 2422 2423 2425".split())


def is_child_offense(statute: str) -> bool:
    """True for "18 U.S.C. 2252A(a)(2)", False for wire fraud."""
    found = re.match(r"18 U\.S\.C\. (\d+[A-Z]?)", statute)
    return bool(found) and found[1] in _CHILD_SECTIONS


_COUNT_WORDS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen twenty".split(),
        1,
    )
}
_COUNT = "|".join(_COUNT_WORDS) + r"|\d{1,2}"
_COUNT_HEADING = re.compile(rf"(?m)^\W*COUNTS?\s+({_COUNT})(?:\s*(?:,|and|through|-|–|to)+\s*({_COUNT}))?\b(?![^\n]*[a-z]{{4}}[^\n]*[a-z]{{4}}[^\n]*\bof\b)", re.I)
_FORFEITURE = re.compile(r"(?m)^\W*(?:NOTICE\s+OF\s+|CRIMINAL\s+|SPECIAL\s+)?(?:INTENT\s+TO\s+SEEK\s+)?FORFEITURE\b(?:\s+(?:ALLEGATIONS?|NOTICE|COUNTS?))?", re.I)
# "an officer empowered to enforce sections 2251 and 2252": what the affiant does for a living.
_AUTHORITY = re.compile(r"\b(?:empowered|authorized)\s+(?:by\s+law\s+)?to\b|\benforc(?:e|ing)\b[^.]{0,60}\blaws?\b|\bI\s+(?:have\s+)?(?:investigat|receiv|participat)\w+\b", re.I)
_VIOLATION = re.compile(r"\bviolat(?:ion|ing|ed|es?)\b", re.I)
_FULL_STOP = re.compile(r"(?<=[a-z\d)])\.\s+(?=[A-Z\d])")  # not the ones in "U.S.C."
# "Upon conviction of an offense in violation of", "he was convicted in New Jersey of": a forfeiture, or an earlier case. A count
# that opens with the earlier conviction goes on to say what the defendant did.
_CONVICTION_OF = re.compile(r"\bconvict(?:ed|ions?)\b(?:(?!\b(?:did|knowingly|attempted|conspired)\b)[^;])*$", re.I)
# In a plea agreement: the counts that go away, and what the grand jury had charged.
_NOT_PLEADED = re.compile(r"\bdismiss\w*\b|\bnot\s+(?:be\s+)?(?:prosecute|charge|file|bring)\w*\b|\bgrand\s+jury\b[^.]{0,80}\breturned\b", re.I)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _COUNT_WORDS[word.lower()]


def _pages(filing: Dict[str, Any]) -> List[Tuple[int, str]]:
    return [(page["page"], page["text"]) for page in filing["pages"]]


def _fact(filing: Dict[str, Any], field: str, value: Any, page: int, start: int, end: int, count: Optional[int] = None) -> Fact:
    return Fact(field, value, filing["filing_id"], page, start, end, filing.get("standing") or STANDING.get(filing["doc_type"], "UNKNOWN"), count)


_OFFICER_SWEARS = re.compile(r"\b(?:your|the|this)\s+affiant\b|\bprobable\s+cause\b|\bbeing\s+(?:first\s+)?duly\s+sworn\b", re.I)
_DEFENDANT_AGREES = re.compile(
    r"\bplea\b|\bplead\w*\b|\bstipulat\w+\b|\bparties\s+agree\b|\bdefendant\s+(?:\w+\s+)?(?:admits|agrees|acknowledges)\b|\b(?:gone|proceeded?|went)\s+to\s+trial\b", re.I)


def standing_of(filing: Dict[str, Any]) -> str:
    """Who stands behind the filing. An agent's affidavit is often titled "Statement of Facts" too: what it says is sworn, not admitted."""
    standing = STANDING.get(filing["doc_type"], "UNKNOWN")
    if standing == "ADMITTED" and filing["doc_type"] == "statement_of_facts":
        text = "\n".join(page["text"] for page in filing["pages"])
        if _OFFICER_SWEARS.search(text) and not _DEFENDANT_AGREES.search(text):
            return "SWORN_AFFIDAVIT"
    return standing


def read_charges(filing: Dict[str, Any]) -> List[Fact]:
    """The offense statutes a filing charges, or on a judgment the ones the defendant is guilty of."""
    kind = filing["doc_type"]
    if kind in JUDGMENTS:
        return _judgment_offenses(filing)
    if kind in _PLEAS:
        return _plea_offenses(filing)
    if kind not in CHARGING:
        return []
    facts: List[Fact] = []
    counts: Tuple[int, ...] = ()
    for page, text in _pages(filing):
        stop = _FORFEITURE.search(text)
        body = text[: stop.start()] if stop else text
        headings = list(_COUNT_HEADING.finditer(body))
        for title, section, subs, start, end in statutes_in(body):
            known = offense(title, section, subs)
            if not known:
                continue
            here = [h for h in headings if h.start() < start]
            if here:
                first, last = _number(here[-1][1]), _number(here[-1][2] or here[-1][1])
                now = tuple(range(first, last + 1)) if 0 < last - first < 30 else (first,)
            else:
                now = counts
            near = body[max(0, start - 160) : start]
            if _CONVICTION_OF.search(_FULL_STOP.split(body[max(0, start - 300) : start])[-1]):
                continue
            if _AUTHORITY.search(_FULL_STOP.split(body[max(0, start - 260) : start])[-1]):
                continue
            if page > filing["pages"][0]["page"] and not (_VIOLATION.search(near) or here):
                continue
            facts += [
                _fact(filing, "charge", {"statute": f"{title} U.S.C. {section}{subs}", "offense": known[0]}, page, start, end, n)
                for n in (now or (None,))
            ]
        if headings:
            last = headings[-1]
            counts = (_number(last[2] or last[1]),)
        if stop:
            counts = ()
            if page > filing["pages"][0]["page"]:
                break
    return facts


_PLEAS = ("plea_agreement", "plea_transcript")
_PLEADS = re.compile(
    r"\bplead(?:s|ed|ing)?\s+guilty\s+to\b|\benter(?:s|ing)?\s+(?:an?\s+)?(?:voluntary\s+)?(?:guilty\s+pleas?|pleas?\s+of\s+guilty)\s+to\b|\bpleas?\s+of\s+guilty\s+to\b", re.I
)


def _plea_offenses(filing: Dict[str, Any]) -> List[Fact]:
    """The offense statutes named right after "plead guilty to", on the first page that names any."""
    for page, text in _pages(filing)[:6]:
        facts = {}
        for plea in _PLEADS.finditer(text):
            for title, section, subs, start, end in statutes_in(text[plea.end() : plea.end() + 900]):
                known = offense(title, section, subs)
                before, after = _FULL_STOP.split(text[: plea.end() + start])[-1], _FULL_STOP.split(text[plea.end() + end - 1 :][:300])[0]
                if known and not _NOT_PLEADED.search(before + after):
                    value = {"statute": f"{title} U.S.C. {section}{subs}", "offense": known[0]}
                    facts.setdefault(value["statute"], _fact(filing, "plea", value, page, plea.end() + start, plea.end() + end))
        if facts:
            return list(facts.values())
    return []


# --- the judgment form --------------------------------------------------------------------------

_TABLE_HEAD = re.compile(r"Title\s*(?:&|and)\s*Section|Nature\s+of\s+Offense|ADDITIONAL\s+COUNTS\s+OF\s+CONVICTION", re.I)
_PLEADED = re.compile(r"\bple(?:a)?ded\s+(?P<how>guilty|nolo\s+contendere)\s+to\s+(?:the\s+)?counts?(?:\s*\(s\))?\s*(?P<rest>[^\n]*\n?[^\n]{0,60})", re.I)
_FOUND = re.compile(r"\b(?:was|were)\s+found\s+guilty\s+(?:on|of|as\s+to)\s+counts?(?:\s*\(s\))?\s*(?P<rest>[^\n]*\n?[^\n]{0,60})", re.I)
_A_COUNT = re.compile(rf"^\W*(?:{_COUNT})\b", re.I)
_CUSTODY = re.compile(r"committed\s+to\s+the\s+custody[\s\S]{0,900}", re.I)
_AFTER_TERM = re.compile(r"\n\W*(?:(?:☐|☒|[xX]\s)?\s*The\s+court\s+(?:makes|recommends)|(?:☐|☒|[xX]\s)?\s*The\s+defendant\s+(?:is\s+remanded|shall\s+surrender))", re.I)
_TERM = re.compile(r"(?<![\d.,/])\(?\b(\d[\d,]{0,4}(?:\.5|\s*\u00bd|\s+1/2)?)\)?\s*[-–]?\s*(months?|years?|days?)\b|\b(LIFE)\b", re.I)
_SUPERVISED = re.compile(r"\bsupervised\s+release\s+for\s+a\s+(?:total\s+)?term\s+of\s*:?(?P<rest>[\s\S]{0,260})", re.I)
_PROBATION = re.compile(r"\bsentenced\s+to\s+probation\s+for\s+a\s+(?:total\s+)?term\s+of\s*:?(?P<rest>[\s\S]{0,200})", re.I)


def _judgment_offenses(filing: Dict[str, Any]) -> List[Fact]:
    """The offenses in the table on the form's first page, and on the sheet that continues it.

    A filled form often puts the typed values before or after the printed headings, so the page is read
    as a whole. The form's own citations are penalty sections, which ``offense`` leaves out.
    """
    facts: List[Fact] = []
    for at, (page, text) in enumerate(_pages(filing)[:3]):
        if at and not _TABLE_HEAD.search(text):
            continue
        for title, section, subs, start, end in statutes_in(text):
            known = offense(title, section, subs)
            if known:
                facts.append(_fact(filing, "conviction", {"statute": f"{title} U.S.C. {section}{subs}", "offense": known[0]}, page, start, end))
    return facts


def _months(found: "re.Match[str]") -> Dict[str, Any]:
    if found[3]:
        return {"life": True}
    raw = found[1].replace(",", "").strip()
    half = re.fullmatch(r"(\d+)(?:\.5|\s*\u00bd|\s+1/2)", raw)
    amount = int(half.group(1)) + 0.5 if half else int(raw)
    unit = found[2].lower()
    if unit.startswith("day"):
        return {"days": amount}
    total = amount * 12 if unit.startswith("year") else amount
    if isinstance(total, float) and total.is_integer():
        total = int(total)
    return {"months": total}


def _length(value: Dict[str, Any]) -> float:
    return float("inf") if value.get("life") else value.get("months", 0) + value.get("days", 0) / 31


_TOTAL = re.compile(r"\btotal\s+(?:(?:prison\s+)?(?:term|sentence)\s+)?of\b\s*:?", re.I)
_MADE_OF = re.compile(r"\b(?:term|sentence)\s+consists\s+of\b", re.I)
# The form prints "for a total term of:" before whatever is typed in, also when that is a term for each count.
_ON_A_COUNT = re.compile(r"\s*(?:\([^)]{0,20}\)\s*)?,?\s*(?:on|as\s+to|for|per)\s+(?:each\b|(?:the\s+)?counts?\b)", re.I)
_ON_COUNTS = re.compile(r"\s*(?:\([^)]{0,20}\)\s*)?,?\s*(?:on|as\s+to|for|per)\s+(?:each\b|(?:the\s+)?counts\b)", re.I)


def _prison(text: str) -> Optional[Tuple[Dict[str, Any], int, int]]:
    """(term, start, end) of a custody passage.

    Several counts can each carry a term. A stated total wins, and concurrent terms last as long as the
    longest. Consecutive terms with no stated total are given as ``{"unknown_total": True}``: adding them
    up would be a guess at what the court meant.
    """
    terms = list(_TERM.finditer(text))
    if not terms:
        return None
    totals = [t for total in _TOTAL.finditer(text) for t in terms if 0 <= t.start() - total.end() < 40 and not _ON_A_COUNT.match(text, t.end())]
    several = len(terms) > 1 or _ON_COUNTS.match(text, terms[0].end())
    parts = _MADE_OF.search(text)
    longest = lambda some: max(some, key=lambda term: _length(_months(term)))
    if parts and terms[0].start() < parts.start():
        pick = terms[0]
    elif totals:
        pick = longest(totals)
    elif several and re.search(r"\bconsecutive", text, re.I):
        return {"unknown_total": True}, terms[0].start(), terms[-1].end()
    else:
        pick = longest(terms)
    return _months(pick), pick.start(), pick.end()


def read_judgment(filing: Dict[str, Any]) -> List[Fact]:
    """Prison, supervised release and probation terms, and how guilt was established."""
    if filing["doc_type"] not in JUDGMENTS:
        return []
    facts: List[Fact] = []
    done = set()
    for page, text in _pages(filing):
        if "guilt" not in done:
            for pattern, value in ((_PLEADED, None), (_FOUND, "verdict")):
                for found in pattern.finditer(text):
                    # Every option is printed on the form. The one that applies has a count after it.
                    if _A_COUNT.match(found["rest"]):
                        how = value or ("nolo_contendere" if "nolo" in found["how"].lower() else "guilty_plea")
                        facts.append(_fact(filing, "guilt", {"by": how}, page, found.start(), found.end("rest")))
                        done.add("guilt")
        custody = _CUSTODY.search(text) if "prison" not in done else None
        term = _prison(_AFTER_TERM.split(custody[0])[0]) if custody else None
        if term:
            value, start, end = term
            facts.append(_fact(filing, "prison_term", value, page, custody.start() + start, custody.start() + end))
            done.add("prison")
        for field, pattern in (("supervised_release", _SUPERVISED), ("probation", _PROBATION)):
            found = pattern.search(text) if field not in done else None
            term = _TERM.search(found["rest"]) if found else None
            value = _months(term) if term else {"days": 0}
            if "days" not in value:
                at = found.start("rest")
                facts.append(_fact(filing, field, value, page, at + term.start(), at + term.end()))
                done.add(field)
    return facts


# --- the docket sheet ------------------------------------------------------------------------------------

_COUNTS_BLOCK = re.compile(r"\b(?:Pending|Terminated)\s+Counts\b\s*Disposition\b([\s\S]*?)(?=\bHighest\s+Offense\s+Level\b|\bComplaints\s+Disposition\b|\Z)", re.I)
_DEFENDANT = re.compile(r"\bDefendant\s*\((\d{1,3})\)")
_COUNT_CELL = re.compile(r"\((\d{1,3})(?:s{1,4})?(?:\s*-\s*(\d{1,3})(?:s{1,4})?)?\)\s*(?=\n|$)")
_DISMISSED = re.compile(r"\bdismiss|\bnot\s+guilty\b|\bacquit|\bvacated\b", re.I)
_DISPOSED = re.compile(r"\b(?:months?|years?|life|imprison\w*|custody|probation|time\s+served)\b", re.I)
_SUPERVISED_CELL = re.compile(
    r"\(?(\d{1,3})\)?\s*[-–]?\s*(years?|months?)\)?\s+(?:term\s+)?(?:of\s+)?supervised\s+release|"
    r"supervised\s+release\s*(?:for|of|:|term\s+of)*\s*(?:(?:a\s+term\s+of\s+)?\(?(\d{1,3})\)?\s*(years?|months?)|(life))|\b(life)\s+(?:term\s+of\s+)?supervised\s+release", re.I)


def read_docket(filing: Dict[str, Any]) -> List[Fact]:
    """The clerk's table of counts: each count with its statute and how it ended, per defendant."""
    if filing["doc_type"] != "docket":
        return []
    pages = _pages(filing)
    starts, text = [], ""
    for _, page_text in pages:
        starts.append(len(text))
        text += page_text + "\n"

    def fact(field: str, value: Dict[str, Any], start: int, end: int, count: Optional[int] = None) -> Fact:
        at = max(i for i, begin in enumerate(starts) if begin <= start)
        page, page_text = pages[at]
        return _fact(filing, field, value, page, start - starts[at], min(end - starts[at], len(page_text)), count)

    facts: List[Fact] = []
    custody: Dict[int, List[Tuple[int, str]]] = {}  # defendant -> the dispositions that sentence that defendant
    for block in _COUNTS_BLOCK.finditer(text):
        named = [int(d[1]) for d in _DEFENDANT.finditer(text, 0, block.start())]
        defendant = named[-1] if named else 1
        cells = list(_COUNT_CELL.finditer(block[1]))
        begin = 0
        for i, cell in enumerate(cells):
            cited = [(t, s, sub, a, b) for t, s, sub, a, b in statutes_in(block[1][begin : cell.start()]) if offense(t, s, sub)]
            # The disposition runs to the next count's own statute.
            following = cells[i + 1].start() if i + 1 < len(cells) else len(block[1])
            after = block[1][cell.end() : following]
            next_count = next((a for t, s, sub, a, b in statutes_in(after)), len(after))
            disposition = after[:next_count]
            origin = block.start(1) + begin
            begin = cell.end() + next_count
            if _DISMISSED.search(disposition):
                continue
            sentenced = bool(_DISPOSED.search(disposition))
            if cited:
                title, section, subs, start, end = cited[0]
                value = {"statute": f"{title} U.S.C. {section}{subs}", "offense": offense(title, section, subs)[0], "defendant": defendant}
                first, last = int(cell[1]), int(cell[2] or cell[1])
                for number in range(first, last + 1) if 0 <= last - first < 60 else (first,):
                    facts.append(fact("conviction" if sentenced else "charge", value, origin + start, origin + end, number))
            if sentenced:
                custody.setdefault(defendant, []).append((block.start(1) + cell.end(), disposition))
    for defendant, dispositions in custody.items():
        if len({" ".join(d.split()) for _, d in dispositions}) == 1:
            dispositions = dispositions[:1]  # one sentence written beside every count
        plain = [" ".join(d.split()) for _, d in dispositions]
        term = _prison("\n".join(re.split(r"(?i)(?:[^;.:]{0,40})\bsupervised\s+release", d)[0] for d in plain))
        if term:
            at, disposition = dispositions[0]
            on_probation = re.search(r"\bprobation\b", plain[0], re.I) and not re.search(r"\b(?:imprison\w*|custody|BOP|incarcerat\w*)\b", plain[0], re.I)
            field = "probation" if on_probation else "prison_term"
            facts.append(fact(field, {**term[0], "defendant": defendant}, at, at + min(len(disposition), 60)))
        releases = []  # one term beside each count; the law runs them together, so the longest is the term served
        for at, disposition in dispositions:
            for release in _SUPERVISED_CELL.finditer(disposition):
                amount, unit = release[1] or release[3], (release[2] or release[4] or "").lower()
                value = {"months": int(amount) * (12 if unit.startswith("year") else 1)} if amount else {"life": True}
                releases.append((_length(value), -at, value, at + release.start(), at + release.end()))
        if releases:
            _, _, value, start, end = max(releases, key=lambda r: r[:2])
            facts.append(fact("supervised_release", {**value, "defendant": defendant}, start, end))
    return facts


# --- dates ------------------------------------------------------------------------------------------

_MONTHS = "January February March April May June July August September October November December".split()
_MONTH = "|".join(_MONTHS)
# "May 11, 2024", "May of 2024" and the older "11th day of May, 2024".
_DATE = rf"(?:(?:(?P<o>\d{{1,2}})(?:st|nd|rd|th)?\s+day\s+of\s+)?(?P<m>{_MONTH}),?\s+(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+)?(?:of\s+)?(?P<y>(?:19|20)\d\d))"
_ANY_DATE = re.compile(_DATE, re.I)
_WHEN = re.compile(r"\b(?:on\s+or\s+about|in\s+or\s+about|in\s+or\s+around|on\s+or\s+between|between|beginning|from)\b", re.I)


def _day(month: str, day: str, year: str) -> Optional[str]:
    number = int(year) + (2000 if len(year) == 2 else 0)
    try:
        return date(number, int(month), int(day)).isoformat()
    except ValueError:
        return None


def _iso(found: "re.Match[str]") -> str:
    month = [m.lower() for m in _MONTHS].index(found["m"].lower()) + 1
    year = found["y"]
    if found["d"] or found["o"]:
        return _day(str(month), found["d"] or found["o"], year) or f"{year}-{month:02d}"
    return f"{year}-{month:02d}"


def read_offense_dates(filing: Dict[str, Any]) -> List[Fact]:
    """When a charging document says the offense happened, one range per count."""
    if filing["doc_type"] not in CHARGING:
        return []
    facts: List[Fact] = []
    count: Optional[int] = None
    for page, text in _pages(filing):
        stop = _FORFEITURE.search(text)
        body = text[: stop.start()] if stop else text
        headings = list(_COUNT_HEADING.finditer(body))
        read_to = 0
        for when in _WHEN.finditer(body):
            if when.start() < read_to:
                continue  # the second half of a range already read
            window = body[when.end() : when.end() + 170]
            first = _ANY_DATE.search(window)
            if not first or first.start() > 45:
                continue
            dates = [_iso(first)]
            rest = window[first.end() :]
            second = re.match(rf"[\s,]*(?:and|to|through|until|up\s+to|and\s+continuing)\b[^.;]{{0,60}}?{_DATE}", rest, re.I)
            end = first.end()
            if second:
                dates.append(_iso(second))
                end += second.end()
            read_to = when.end() + end
            if any(int(d[:4]) > date.today().year for d in dates) or dates[-1][:7] < dates[0][:7]:
                continue
            clause = re.split(r"(?<=[a-z\d)])\.\s+(?=[A-Z])", body[when.end() + end : when.end() + end + 330])[0]
            # The charge names the court's district and the defendant. A dated event in the story names neither.
            if not (re.search(r"\bdistrict\b", clause, re.I) and re.search(r"\bdefendants?\b|\bdid\b|\bknowingly\b", clause, re.I)):
                continue
            here = [h for h in headings if h.start() < when.start()]
            facts.append(
                _fact(filing, "offense_date", {"start": dates[0], "end": dates[-1]}, page, when.start(), when.end() + end,
                      _number(here[-1][1]) if here else count)
            )
        if headings:
            count = _number(headings[-1][2] or headings[-1][1])
        if stop and page > filing["pages"][0]["page"]:
            break
    return facts


# --- victims ------------------------------------------------------------------------------------------

_AGE_WORDS = {w: n for w, n in _COUNT_WORDS.items() if n < 18}
_AGE = re.compile(rf"\b(\d{{1,2}}|{'|'.join(_AGE_WORDS)})(?:\s*[-–]\s*|\s+)years?(?:\s*[-–]\s*|\s+)old\b|\bage\s+(\d{{1,2}})\b|\b(\d{{1,2}}|{'|'.join(_AGE_WORDS)})\s+years\s+of\s+age\b", re.I)
_CHILD = re.compile(r"\b(?:minor|child|girl|boy|victims?|MV|daughter|son|juvenile|female|male|student|teen\w*|Jane\s+Doe|John\s+Doe)\b", re.I)
# "under 18 years of age", "had not attained the age of 12": the law's line, not a child's age.
_LEGAL_AGE = re.compile(r"\b(?:under|below|over|than|least|attained?|attain|reached|between|until|the)\s+(?:the\s+)?(?:age\s+of\s+)?$", re.I)
_LEGAL_AFTER = re.compile(r"^\s*(?:or\s+(?:older|younger|over|under)|and\s+(?:under|over|older)|years?\s+or)", re.I)
# A child who does not exist (an undercover officer's persona), and a child described in a seized file.
_PERSONA = re.compile(r"\bundercover\b|\bUC\b|\bpersona\b|\bpurport\w*\b|\bposing\s+as\b|\bfictiti\w+\b|\bbelieved\s+(?:to\s+be|was)\b|\bdecoy\b", re.I)
_IN_MATERIAL = re.compile(r"\bdepict\w*\b|\bappear\w*\s+to\s+be\b|\b(?:video|image|photo\w*|picture|file)s?\s+(?:of|show\w*|is|was)\b|\bapproximately\s+\w+\s+years?\b|"
    r"\b(?:seen|shown|visible|appears?)\s+in\s+(?:the|this|that|an?)\s+(?:video|image|photo\w*|picture|file)\b|\bbased\s+on\s+(?:the\s+|his\s+|her\s+)?(?:size|appearance|development)\b", re.I)
# "sends a video of a five- to eight-year-old boy": the words before the age say the child is in a file.
_FILE_OF = re.compile(r"\b(?:video|image|photo\w*|picture|file)s?\b[^.;]{0,60}\bof\s+(?:an?|the|one|two|three|\w+-?\s+to|approximately|\s)*$", re.I)
# Not "a minor 2. To engage in ...", an item of a list, nor "Minor Victim 75%", nor "the minor victim a video".
_LABEL = re.compile(
    r"(?<!\ba\s)(?<!\bany\s)\b(?P<kind>Minor\s+Victim|Child\s+Victim|Victim|Minor|MV|Jane\s+Doe|John\s+Doe|Child)[\s-]*(?:No\.\s*|#)?"
    r"(?P<n>\d{1,2}(?![\d%])|(?-i:[A-H])(?![\w.]))", re.I)


def read_victims(filing: Dict[str, Any]) -> List[Fact]:
    """Ages the filing gives for a child, and the labels it uses for each victim."""
    if filing["doc_type"] not in (*NARRATIVE, *CHARGING, *ARGUMENT):
        return []
    facts: List[Fact] = []
    for page, text in _pages(filing):
        for found in _AGE.finditer(text):
            word = next(g for g in found.groups() if g)
            age = int(word) if word.isdigit() else _AGE_WORDS[word.lower()]
            before, after = text[max(0, found.start() - 60) : found.start()], text[found.end() : found.end() + 30]
            if not 0 < age < 18 or _LEGAL_AGE.search(before) or _LEGAL_AFTER.match(after):
                continue
            sentence = sentence_at(text, found.start(), found.end())[2]
            if not _CHILD.search(sentence):
                continue
            named = _LABEL.search(before) or _LABEL.match(after.lstrip(" ,-"))  # "Minor Victim 1, a 13-year-old": a child the filing knows
            if _PERSONA.search(sentence):
                who = "persona"
            else:
                who = "in_material" if not named and (_IN_MATERIAL.search(sentence) or _FILE_OF.search(before)) else "child"
            facts.append(_fact(filing, "victim_age", {"age": age, "who": who}, page, found.start(), found.end()))
        for found in _LABEL.finditer(text):
            kind = "minor victim" if found["kind"].lower().startswith(("minor", "mv", "child", "victim")) else found["kind"].lower()
            facts.append(_fact(filing, "victim", {"label": f"{re.sub(chr(92) + 's+', ' ', kind)} {found['n'].upper()}"}, page, found.start(), found.end()))
    return facts


# --- sentences, and the parts of a filing that are not about the case -------------------------------------

_BREAK = re.compile(r"(?<=[.;?!])\s+(?=[A-Z0-9(\"“])|\n\s*\n")
_MAX_SENTENCE = 420
# Affidavits explain technology and the affiant's career in stock paragraphs. They say nothing about the case.
_STOCK = re.compile(
    r"\btraining\s+(?:and|,)\s+experience\b|\bI\s+(?:am|have\s+been)\s+(?:a|an|employed|assigned)\b|\bprobable\s+cause\b|"
    r"\b(?:individuals?|persons?|people|offenders?|collectors?|traffickers|users?|subscribers?|customers)\s+(?:who|often|may|can|commonly|typically|frequently|use)\b|"
    r"\b(?:is|are)\s+(?:an?|the)\s+(?:\w+[\s-]){0,4}(?:application|app|service|network|website|platform|program|company|provider|protocol|software|forum|messenger)\b|"
    r"\b(?:refers?\s+to|is\s+defined|as\s+used\s+herein|means\s+any|includes\s+any)\b|\b(?:shall|must|may(?!\s+(?:\d|of\b))|agrees?\s+(?:to|not|that))\b|"
    r"\b(?:sworn|attested|subscribed)\b[^.]{0,80}\bby\b|\bP\.\s*4\.1\b|"  # an affidavit signed over FaceTime
    r"\binduc\w+,\s+(?:and\s+)?(?:entic|coerc)\w+|\bfor\s+the\s+purpose\s+of\s+producing\b|"
    r"\bU\.?S\.?S\.?G\.?|\bguidelines?\b|\bF\.\s?(?:2d|3d|4th|Supp)|\bcustomers?\b",
    re.I,
)


def sentence_at(text: str, start: int, end: int) -> Tuple[int, int, str]:
    """The sentence around a span: (start, end, text), cut to a readable length."""
    left = max([0] + [m.end() for m in _BREAK.finditer(text, max(0, start - _MAX_SENTENCE), start)] + [start - _MAX_SENTENCE // 2])
    after = _BREAK.search(text, end, min(len(text), end + _MAX_SENTENCE))
    right = min(after.start() if after else len(text), end + _MAX_SENTENCE // 2)
    return left, right, text[left:right]


def is_stock(sentence: str) -> bool:
    """True for a definition, a legal standard or the affiant's background."""
    return bool(_STOCK.search(sentence))


# --- platforms and conduct ----------------------------------------------------------------------------

# Closed wording for what the offender did. Each needs its own words in one sentence.
CONDUCT: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("threat_to_expose", re.compile(
        r"\bthreat\w*\b[^.;]{0,120}\b(?:post|send|share|distribut\w*|publish|release|expos\w*|disseminat\w*|show|leak)\b|"
        r"\b(?:post|send|share|distribut\w*|publish|release|expose|leak)\b[^.;]{0,90}\b(?:unless|if\s+(?:she|he|they|the\s+victim|minor\s+victim)\s+(?:did\s+not|didn[’']t|refused|stopped|failed))", re.I)),
    ("demanded_money", re.compile(
        r"\b(?:demand\w*|extort\w*|threat\w*)\b[^.;]{0,100}(?:\bmoney\b|\$\s?\d|\bgift\s+cards?\b|\bpay(?:ment|ments|\s)\b)", re.I)),
    ("paid_or_gave_gifts", re.compile(
        r"\b(?:paid|sent|gave|offered|promised|provided)\b[^.;]{0,80}(?:\bmoney\b|\bcash\b|\$\s?\d|\bgift\s+cards?\b|\bgifts?\b)[^.;]{0,100}\b(?:exchange|return|for\s+(?:nude|sex|images?|photos?|videos?|pictures?))\b", re.I)),
    ("asked_for_images", re.compile(
        r"(?<!when )(?<!was )(?<!were )\b(?:ask\w*|request\w*|direct\w*|instruct\w*|told|solicit\w*|persuad\w*|convinc\w*|coerc\w*|entic\w*)\b[^.;]{0,110}\b(?:nude|naked|explicit|lascivious|masturbat\w*|genitals?|breasts?|vagina)\b", re.I)),
    ("traveled_to_meet", re.compile(
        r"(?<!victim )(?<!minor )(?<!minor, )(?<!child )\b(?:travel(?:ed|led)|drove|flew)\b[^.;]{0,120}\b(?:to\s+meet|to\s+engage|sexual\w*|minor|victim)\b|"
        r"\barriv\w+\b[^.;]{0,60}\b(?:to\s+meet|meeting\s+location)\b", re.I)),
    ("pretended_to_be_someone_else", re.compile(
        r"\b(?:pos(?:ed|ing)|pretend(?:ed|ing)|purport(?:ed|ing)|claim(?:ed|ing)|represent(?:ed|ing)\s+(?:himself|herself|themselves))\b[^.;]{0,40}\b(?:as|to\s+be)\b[^.;]{0,50}\b(?:teen\w*|girl|boy|female|male|minor|year[\s-]*old|student|celebrity)\b", re.I)),
)
_INVESTIGATOR = re.compile(r"\bundercover\b|\bUC\b|\bonline\s+covert\b|\blaw\s+enforcement\b", re.I)


def _stories(filing: Dict[str, Any]) -> bool:
    return filing["doc_type"] in (*NARRATIVE, *ARGUMENT, "indictment", "superseding_indictment", "information", "superseding_information")


def read_platforms(filing: Dict[str, Any]) -> List[Fact]:
    """Services the filing names outside its definitions. A name is a mention, not a finding of use."""
    from caselinker.processing.pattern import pattern_processing as press

    if not _stories(filing):
        return []
    facts: List[Fact] = []
    for page, text in _pages(filing):
        for label, pattern in press._PLATFORM_SPECS:
            if label in _GENERIC_PLATFORMS:
                continue
            flags = 0 if label in _CASED_PLATFORMS else re.I
            for found in re.finditer(pattern, text, flags):
                if is_stock(sentence_at(text, found.start(), found.end())[2]):
                    continue
                if label not in press.extract_platforms({"case_text": text[max(0, found.start() - 200) : found.end() + 200]}):
                    continue
                facts.append(_fact(filing, "platform", {"name": label}, page, found.start(), found.end()))
                break
    return facts


_GENERIC_PLATFORMS = {"online", "internet", "chat", "social media"}
_CASED_PLATFORMS = {"Steam", "Whisper", "Tor", "Signal"}


def read_conduct(filing: Dict[str, Any]) -> List[Fact]:
    if not _stories(filing):
        return []
    facts: List[Fact] = []
    for page, text in _pages(filing):
        for name, pattern in CONDUCT:
            for found in pattern.finditer(text):
                start, end, sentence = sentence_at(text, found.start(), found.end())
                if is_stock(sentence):
                    continue
                if name == "pretended_to_be_someone_else" and _INVESTIGATOR.search(sentence):
                    continue  # the officer's persona, not the offender's
                facts.append(_fact(filing, "conduct", {"what": name}, page, found.start(), found.end()))
                break
        found = re.search(r"\bundercover\b|\bUC\b|\bonline\s+covert\b", text, re.I)
        if found and not is_stock(sentence_at(text, found.start(), found.end())[2]):
            facts.append(_fact(filing, "investigation", {"what": "undercover"}, page, found.start(), found.end()))
        found = re.search(r"\bCyber\s?Tip(?:line)?\b", text, re.I)
        if found and filing["doc_type"] != "docket":
            facts.append(_fact(filing, "investigation", {"what": "cybertip"}, page, found.start(), found.end()))
    return facts


# A warrant that was got or carried out. An affidavit also asks for one, and lists those of the officer's career.
_WARRANT_USED = re.compile(
    r"\b(?:obtain|execut|serv|issu|authoriz|secur|sign|grant|conduct|seiz|search|recover|return|review|respon)(?:e|es|ed|ing|s|d)?\b|\b(?:pursuant\s+to|got|under|sought\s+and)\b", re.I)
_EXAM_DONE = re.compile(r"\b(?:reveal|found|find|show|conduct|perform|complet|discover|contain|identif|locat|recover|confirm|yield|uncover|determin|detect|disclos|indicat|corroborat|extract)\w*\b", re.I)
_NOT_THIS_CASE = re.compile(
    r"\bin\s+support\s+of\b|\bpurpose\s+of\b|\bwithout\s+(?:a\s+|any\s+)?(?:search\s+)?warrants?\b|\bapplication\s+for\b|\b(?:request|seek)(?:s|ing)?\b|\bI\s+have\s+(?:also\s+)?(?:\w+\s+)?(?:participat|execut|conduct|investigat|assist|received|been|written|prepared|obtained|served)|"
    r"\b(?:my|his|her)\s+(?:duties|career|training|experience)\b|\bnumerous\b|\bhundreds\b|\bdozens\b|\bexperience\s+(?:in|with)\b|\b(?:would|could|might|will)\b", re.I)


def read_steps(filing: Dict[str, Any]) -> List[Fact]:
    """Search warrants, seized devices, forensic examinations, and the service that sent a CyberTip, by the
    wording a press release is read with."""
    from caselinker.processing.pattern.assertion_patterns import cybertip_reporter_assertions, investigative_step_assertions

    if not _stories(filing):
        return []
    facts: List[Fact] = []
    for page, text in _pages(filing):
        seen = set()
        for step in investigative_step_assertions(text):
            start, end, what = step["span_start"], step["span_end"], step["value"]
            sentence = sentence_at(text, start, end)[2]
            if what in seen or is_stock(sentence) or _NOT_THIS_CASE.search(sentence):
                continue
            done = {"search_warrant": _WARRANT_USED, "forensic_exam": _EXAM_DONE}.get(what)
            if done and not done.search(sentence.replace(text[start:end], "")):
                continue
            seen.add(what)
            value = {"what": "device_seizure", "device": what} if step["role"] == "device" else {"what": what}
            facts.append(_fact(filing, "investigation", value, page, start, end))
        for sent in cybertip_reporter_assertions(text):
            start, end, name = sent["span_start"], sent["span_end"], sent["value"]
            if sent["role"] != "named_esp" or name in seen or is_stock(sentence_at(text, start, end)[2]):
                continue
            seen.add(name)
            facts.append(_fact(filing, "investigation", {"what": "cybertip_reporter", "name": name}, page, start, end))
    return facts


def read_agencies(filing: Dict[str, Any]) -> List[Fact]:
    """Federal agencies and national bodies the filing names, once each.

    The U.S. Attorney's Office signs every federal filing, so it says nothing about the case and is left out.
    """
    from caselinker.processing.pattern import pattern_processing as press

    if filing["doc_type"] == "docket" or filing["doc_type"] in JUDGMENTS:
        return []
    facts: List[Fact] = []
    seen = set()
    for page, text in _pages(filing):
        for agency in _AGENCIES:
            if agency in seen:
                continue
            for pattern, flags in press._agency_aliases(agency):
                found = re.search(pattern, text, flags)
                if found:
                    seen.add(agency)
                    facts.append(_fact(filing, "agency", {"name": _AGENCY_NAMES.get(agency, agency)}, page, found.start(), found.end()))
                    break
    return facts


# As the press side spells them after its own clean-up.
_AGENCY_NAMES = {"HSI": "Homeland Security Investigations", "USMS": "U.S. Marshals Service", "USSS": "U.S. Secret Service"}
_AGENCIES = ("FBI", "HSI", "NCMEC", "ICAC", "CEOS", "USMS", "USSS")


def read_district(filing: Dict[str, Any]) -> List[Fact]:
    """The federal district in the caption of the filing's first page."""
    from caselinker.linkage.districts import districts_in_text

    page, text = _pages(filing)[0]
    head = text[:1500]
    joined = re.sub(r"\s+", " ", head)
    named = districts_in_text(joined.title().replace(" Of ", " of ").replace(" The ", " the "))
    if not named:
        return []
    found = re.search(r"district\s+of", head, re.I)
    start = found.start() if found else 0
    return [_fact(filing, "district", {"name": named[0]}, page, start, start + len(found[0]) if found else start)]


READERS = (read_district, read_charges, read_judgment, read_docket, read_offense_dates, read_victims, read_platforms, read_conduct, read_steps, read_agencies)


def _tied_to_counts(filing: Dict[str, Any], facts: List[Fact]) -> List[Fact]:
    """The platform a numbered count of a charging document names, with the number of that count."""
    if filing["doc_type"] not in CHARGING:
        return facts
    numbers: Dict[int, List[Tuple[int, Tuple[int, ...]]]] = {}  # page -> where each count begins on it, and its numbers
    carried: Tuple[int, ...] = ()
    for page, text in _pages(filing):
        starts = [(0, carried)]
        for heading in _COUNT_HEADING.finditer(text):
            first, last = _number(heading[1]), _number(heading[2] or heading[1])
            starts.append((heading.start(), tuple(range(first, last + 1)) if 0 < last - first < 30 else (first,)))
        stop = _FORFEITURE.search(text)
        if stop:
            starts = [start for start in starts if start[0] < stop.start()] + [(stop.start(), ())]
        numbers[page], carried = starts, starts[-1][1]
    tied: List[Fact] = []
    for fact in facts:
        here = [found for at, found in numbers.get(fact.page, ()) if at <= fact.start]
        if fact.field == "platform" and here and here[-1]:
            tied += [replace(fact, count=number) for number in here[-1]]
        else:
            tied.append(fact)
    return tied


def read_facts(record: Dict[str, Any]) -> List[Fact]:
    """Everything the readers find in one court case, in filing and page order.

    The conduct wordings were written for child exploitation cases, so they are read only there.
    """
    filings = [{**filing, "standing": standing_of(filing)} for filing in record["filings"]]
    facts = [fact for filing in filings for reader in READERS for fact in _tied_to_counts(filing, reader(filing))]
    if any(is_child_offense(fact.value["statute"]) for fact in facts if fact.field in ("charge", "plea", "conviction")):
        return facts
    return [fact for fact in facts if fact.field != "conduct"]
