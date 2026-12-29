"""Federal court records from PACER or RECAP.

One court case is one record, whether it arrives as one PDF holding every filing or as one PDF per
filing. The record lists its filings, each with its type, its number on the docket and its pages, so a
value read later can always name the filing and page it came from.

File names that are understood (``pacer`` and ``recap`` mean the same):

    pacer_azicac_case_003.pdf                       every filing of the case in one PDF
    pacer_azicac_case_003_indictment.pdf            one filing of that case
    pacer -- azicac_case_003 -- plea agreement.pdf  what the collector writes
    gov.uscourts.cand.123456.22.0.pdf               what RECAP calls its files

Any other name works when the first page is a federal court filing. Those files are put together by
the case number printed on them. Name the case to choose its id; without a name the id is a hash.

A PDF is cut into filings where the court's page stamp starts a new document. Pages without a stamp
are cut only at a page that opens like a filing. When the pages do not say, the PDF stays whole.
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from caselinker.parallel import default_workers, map_in_order
from caselinker.processing.court.case import read_case
from caselinker.processing.document_kinds import register_kind

SOURCE = "PACER"
# Fewer characters than this on a page, the court's stamp aside, means a scan.
MIN_PAGE_CHARS = 100
_ocr_threads = 0  # 0 takes what the machine has. Set to 1 where files are already read side by side.

# --- file names -------------------------------------------------------------------------

# "recap" is also a word, so it needs a case after it: "recap_of_2024_arrests.pdf" is not a court file.
_NAME = re.compile(r"^(?:pacer(?=[\W_])|recap(?=\s*--|.*[\W_]case[\W_]*\d))[\W_]*", re.I)
_RECAP_NAME = re.compile(r"^gov\.uscourts\.([a-z]+)\.(\d+)\.(\d+)\.(\d+)", re.I)
_CASE_KEY = re.compile(r"^(.*?_case_\d+)(?:_(.*))?$")

# First match wins, so the longer name comes first.
_TYPE_WORDS: Tuple[Tuple[str, str], ...] = (
    ("superseding indictment", "superseding_indictment"),
    ("superseding information", "superseding_information"),
    ("statement of offense", "statement_of_offense"),
    ("statement of the offense", "statement_of_offense"),
    ("statement of facts", "statement_of_facts"),
    ("stipulation of facts", "stipulation_of_facts"),
    ("factual basis", "factual_basis"),
    ("factual proffer", "factual_proffer"),
    ("factual resume", "factual_basis"),
    ("findings of fact", "findings_of_fact"),
    ("plea transcript", "plea_transcript"),
    ("transcript", "transcript"),
    ("statement in advance of plea", "plea_agreement"),
    ("plea agreement", "plea_agreement"),
    ("plea", "plea_agreement"),
    ("amended judgment", "amended_judgment"),
    ("statement of reasons", "statement_of_reasons"),
    ("judgment", "judgment"),
    ("sentencing", "sentencing_memorandum"),
    ("trial brief", "trial_brief"),
    ("opinion", "opinion"),
    ("complaint", "complaint"),
    ("indictment", "indictment"),
    ("information", "information"),
    ("docket", "docket"),
    ("response", "brief"),
    ("brief", "brief"),
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


# "Order dismissing indictment" is about an indictment and is none. What parties argue stays an argument.
_ABOUT = re.compile(
    r"\b(?:motions?|orders?|notices?|respon[sd]\w*|repl(?:y|ies)|oppos\w*|resist\w*|objections?|requests?|petitions?|proposed|minutes?|"
    r"hearings?|reports?|recommendations?|appeals?|dismiss\w*|withdraw\w*|vacat\w*|quash\w*)\b", re.I)
_ENDS_ABOUT = re.compile(r"\b(?:hearing|detention|acquittal)\b", re.I)
_MAY_BE_ABOUT = ("sentencing_memorandum", "trial_brief", "brief", "opinion", "transcript", "plea_transcript")


# A docket often calls a superseding indictment an indictment. The title of the filing knows better.
_MORE_EXACT = {
    "indictment": "superseding_indictment", "information": "superseding_information", "judgment": "amended_judgment", "brief": "sentencing_memorandum",
}


def _about_a_filing(before: str, whole: str, kind: str) -> bool:
    return kind not in _MAY_BE_ABOUT and bool(_ABOUT.search(before) or _ENDS_ABOUT.search(whole))


def _type_in(label: str) -> Optional[str]:
    """The type a docket description names: the first one it names, unless it only speaks about that filing."""
    words = f" {_slug(label).replace('_', ' ')} "
    named = [(words.index(f" {phrase} "), -len(phrase), phrase, kind) for phrase, kind in _TYPE_WORDS if f" {phrase} " in words]
    if not named:
        return None
    at, _, _, kind = min(named)
    if _MORE_EXACT.get(kind) in {other for *_, other in named}:
        kind = _MORE_EXACT[kind]
    return None if _about_a_filing(words[:at], words, kind) else kind


def read_name(name: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """(case key, filing type, docket entry) that a file name states. Each may be None."""
    stem = re.sub(r"\.pdf$", "", Path(name).name, flags=re.I)
    recap = _RECAP_NAME.match(stem)
    if recap:
        court, case, document, attachment = recap.groups()
        return f"{court.lower()}_{int(case)}", None, document if attachment == "0" else f"{document}-{attachment}"
    if not _NAME.match(stem):
        return None, None, None
    rest = _NAME.sub("", stem, count=1)
    if "--" in rest:
        key, _, label = rest.partition("--")
        return _slug(key) or None, _type_in(label), None
    slug = _slug(rest)
    case = _CASE_KEY.match(slug)
    if case:
        return case.group(1), _type_in(case.group(2) or ""), None
    words = slug.replace("_", " ")
    for phrase, kind in _TYPE_WORDS:
        ending = re.search(rf"^(.+?) {phrase}(?: \d+)?$", words)
        if ending:
            return _slug(ending.group(1)), kind, None
    return slug or None, None, None


# --- the court's page stamp -------------------------------------------------------------

_STAMP_CASE = re.compile(r"\bCase\s*(?:No\.?)?\s*:?\s*(\d{1,2}):(\d{2})-([a-z]{2,4})-0*(\d+)", re.I)
_STAMP_DOCUMENT = re.compile(r"\b(?:Document|Doc\.?(?:ument)?\s*#?|ECF\s+No\.?|Dkt\.?)\s*:?\s*(\d+(?:-\d+)?)\b", re.I)
_STAMP_PAGE = re.compile(r"\bPage\s*:?\s*(\d+)\s+of\s+(\d+)\b", re.I)

_STAMP_FILED = re.compile(r"\bFiled\s*:?\s*(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", re.I)

# Office, year, type, number. A district may give the same number out in each of its offices, so the
# office counts. Captions often leave it out. The judge's initials change over a case and are ignored.
Docket = Tuple[Optional[int], int, str, int]


@dataclass(frozen=True)
class Stamp:
    docket: Docket
    entry: str
    page: int
    pages: int
    filed: Optional[str] = None


def _filed(text: str) -> Optional[str]:
    """The date after "Filed", as 2024-05-23."""
    found = _STAMP_FILED.search(text)
    if not found:
        return None
    month, day, year = map(int, found.groups())
    try:
        return date(year + 2000 if year < 100 else year, month, day).isoformat()
    except ValueError:
        return None


def stamps_on(text: str) -> List[Stamp]:
    """The CM/ECF stamps printed on one page. A filing used as an exhibit elsewhere carries two."""
    found = []
    lines = (text or "").splitlines()
    for at, line in enumerate(lines):
        case = _STAMP_CASE.search(line)
        if not case:
            continue
        for text_ in (line, " ".join(lines[at : at + 3])):  # some courts' stamps wrap
            document, page = _STAMP_DOCUMENT.search(text_), _STAMP_PAGE.search(text_)
            if document and page:
                docket = (int(case.group(1)), int(case.group(2)), case.group(3).lower(), int(case.group(4)))
                found.append(Stamp(docket, document.group(1), int(page.group(1)), int(page.group(2)), _filed(text_)))
                break
    return found


# --- pages that open a filing -----------------------------------------------------------

_COURT = re.compile(
    r"UNITED\s+STATES\s+DISTRICT\s+COURT|IN\s+THE\s+(?:UNITED\s+STATES\s+)?DISTRICT\s+COURT|"
    r"DISTRICT\s+COURT\s+(?:OF|FOR)\s+THE\s+UNITED\s+STATES|UNITED\s+STATES\s+COURT\s+OF\s+APPEALS|"
    r"UNITED\s+STATES\s+JUDICIAL\s+PANEL",
    re.I,
)
# E.D.N.Y. captions read "- against -" where others read "v.". A "V." inside a line is a middle initial.
_PARTIES = re.compile(
    r"\b(?-i:vs?)\s*\.|(?m:^\W*vs?\W*$)|\bPlaintiffs?\b|\bUNITED\s+STATES\s+OF\s+AMERICA\b|"
    r"\bagainst\s*[-–—]|\bIn\s+re\b|\bIn\s+the\s+Matter\s+of\b",
    re.I,
)
_DOCKET_SHEET = re.compile(r"\b(?:CRIMINAL|CIVIL)\s+DOCKET\s+FOR\s+CASE\b", re.I)
_JUDGMENT_FORM = re.compile(r"\bJUDGMENT\s+IN\s+A\s+CRIMINAL\s+CASE\b", re.I)
_PRESS = re.compile(r"\bSource\s*:\s*https?://|\bFOR\s+IMMEDIATE\s+RELEASE\b", re.I)
_CAPTION_CHARS = 1800
TITLE_PAGES = 3
_TITLE_LINES = 90


def _court_line_end(head: str) -> Optional[int]:
    """Where the caption's court line ends. A court named inside a sentence is not a caption: a caption
    is in capitals or stands alone on its line."""
    for court in _COURT.finditer(head[:900]):
        capitals = sum(c.isupper() for c in court[0]) > 0.7 * sum(c.isalpha() for c in court[0])
        before = head[head.rfind("\n", 0, court.start()) + 1 : court.start()]
        after = head[court.end() :].split("\n", 1)[0]
        if capitals or not re.search(r"\w", before + after):
            return court.end()
    return None


def opens_filing(text: str) -> bool:
    """True when a page carries a court caption or the head of a docket sheet."""
    head = (text or "")[:_CAPTION_CHARS]
    court = _court_line_end(head)
    return bool(_DOCKET_SHEET.search(head) or (court is not None and _PARTIES.search(head, court)))


def is_court_filing(first_page: str) -> bool:
    head = (first_page or "")[:4000]
    return not _PRESS.search(head) and (bool(stamps_on(head)) or opens_filing(head))


_TITLES: Tuple[Tuple[str, str], ...] = (
    (r"(?:(?:first|second|third|fourth|fifth)\s+)?superseding\s+indictment", "superseding_indictment"),
    (r"(?:(?:first|second|third|fourth|fifth)\s+)?superseding\s+information", "superseding_information"),
    (r"statement\s+of\s+(?:the\s+)?offense", "statement_of_offense"),
    (r"(?:agreed\s+)?statement\s+of\s+facts", "statement_of_facts"),
    (r"stipulat(?:ion|ed)\s+(?:of\s+)?facts?", "stipulation_of_facts"),
    (r"factual\s+(?:basis|resume)", "factual_basis"),
    (r"factual\s+proffer", "factual_proffer"),
    (r"findings?\s+of\s+fact", "findings_of_fact"),
    (r"transcript\s+of", "transcript"),
    (r"plea\s+agreement|statement\s+(?:by\s+defendant\s+)?in\s+advance\s+of\s+plea|memorandum\s+of\s+plea", "plea_agreement"),
    (r"amended\s+judgment", "amended_judgment"),
    (r"statement\s+of\s+reasons", "statement_of_reasons"),
    (r"judgment\s+in\s+a\s+criminal\s+case", "judgment"),
    (r"sentencing\s+(?:memorandum|memo|position|brief)|(?:memorandum|position)\s+(?:in\s+aid\s+of|on|regarding)\s+sentencing", "sentencing_memorandum"),
    (r"trial\s+(?:brief|memorandum)", "trial_brief"),
    (r"memorandum\s+opinion|opinion\s+and\s+order", "opinion"),
    (r"criminal\s+complaint", "complaint"),
    (r"indictment", "indictment"),
    (r"information(?!\s+(?:sheet|relative|form))", "information"),
)
_TITLE_RES = [(re.compile(rf"^\W*(?:[\w.'’]+\s+){{0,5}}(?P<title>{words})\b", re.I), kind) for words, kind in _TITLES]
_BODY = (
    (re.compile(r"\bgrand\s+jury\b[^.]{0,80}\b(?:charges?|presents?)\b", re.I), "indictment"),
    (re.compile(r"\bUnited\s+States\s+Attorney\b[^.]{0,60}\bcharges\b", re.I), "information"),
    (re.compile(r"\bbeing\s+(?:first\s+)?duly\s+sworn\b", re.I), "complaint"),
    (re.compile(r"\bplea\s+agreement\b[\s\S]{0,1500}\b11\s*\(c\)\s*\(1\)|\b11\s*\(c\)\s*\(1\)[\s\S]{0,1500}\bplea\b", re.I), "plea_agreement"),
)
# N.D. Cal. puts a form on top that names every charging document next to a check box.
_COVER_SHEET = re.compile(r"\bDEFENDANT\s+INFORMATION\s+RELATIVE\s+TO\b", re.I)
_SUPERSEDING_LINE = re.compile(r"(?m)^\W*S\s?U\s?P\s?E\s?R\s?S\s?E\s?D\s?I\s?N\s?G\W*$")


def _spaced(line: str) -> str:
    """"I N D I C T M E N T" and "INDICTMENT" are the same title."""
    return re.sub(r"\b(?:[A-Z] ){3,}[A-Z]\b", lambda m: m[0].replace(" ", ""), line)


def filing_type(*first_pages: str) -> Optional[str]:
    """The type a filing's own title states, or None. A mention in the text is not a title.

    Some courts put a cover sheet on top, so the next pages are asked when the first does not say.
    """
    return next((kind for kind in map(_type_on, first_pages) if kind), None)


def _type_on(text: str) -> Optional[str]:
    if _COVER_SHEET.search(text):
        return None
    kind = _titled(text)
    if kind in ("indictment", "information") and _SUPERSEDING_LINE.search(text[:4000]):
        return f"superseding_{kind}"
    return kind


def _titled(text: str) -> Optional[str]:
    if _DOCKET_SHEET.search(text[:_CAPTION_CHARS]):
        return "docket"
    if _JUDGMENT_FORM.search(text[:_CAPTION_CHARS]):
        return "amended_judgment" if re.search(r"\bAMENDED\s+JUDGMENT", text[:_CAPTION_CHARS], re.I) else "judgment"
    lines = [_spaced(re.sub(r"\s+", " ", line).strip(" :|)(")) for line in text.splitlines()]
    lines = [line for line in lines if line and not _STAMP_CASE.search(line)][:_TITLE_LINES]
    for at, line in enumerate(lines):
        for candidate in (line, f"{line} {lines[at + 1]}" if at + 1 < len(lines) else line):
            letters = [c for c in candidate if c.isalpha()]
            if not letters or len(candidate) > 110 or sum(c.isupper() for c in letters) < 0.6 * len(letters):
                continue
            for title, kind in _TITLE_RES:
                found = title.search(candidate)
                if found and not _about_a_filing(candidate[: found.start("title")], candidate, kind):
                    # An order of detention has a part called "Findings of Fact". They are about bail, not guilt.
                    return None if kind == "findings_of_fact" and re.search(r"\bdetention\b", text[:_CAPTION_CHARS], re.I) else kind
    return next((kind for phrase, kind in _BODY if phrase.search(text[:4000])), None)


# --- one PDF to its filings ---------------------------------------------------------------

@dataclass
class Page:
    number: int
    text: str
    method: str  # text_layer, ocr, none


@dataclass
class Filing:
    path: Path
    pages: List[Page]
    entry: Optional[str] = None
    doc_type: Optional[str] = None
    type_from: Optional[str] = None


@dataclass
class CourtFile:
    path: Path
    key: Optional[str]
    docket: Optional[Tuple[str, Docket]]
    filings: List[Filing] = field(default_factory=list)
    stamped: bool = False  # the number is in the court's own page stamp, not only printed on the page


def _ocr(image: bytes) -> str:
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "page.png"
        file.write_bytes(image)
        # One core each. Tesseract's own threads slow each other down when several pages are read at once.
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
        done = subprocess.run(["tesseract", str(file), "stdout", "--psm", "6"], capture_output=True, text=True, env=env)
    return done.stdout if done.returncode == 0 else ""


def _is_scan(text: str) -> bool:
    """A scanned filing still carries the stamp the court printed over it, so the stamp does not count."""
    body = "".join(line for line in text.splitlines() if not _STAMP_CASE.search(line))
    return len(body.strip()) < MIN_PAGE_CHARS


def read_pages(path: Path) -> List[Page]:
    """Every page, numbered from 1. A scanned page is read by tesseract when it is installed."""
    import pymupdf

    can_ocr = shutil.which("tesseract") is not None
    pages, scans = [], {}
    with pymupdf.open(str(path)) as pdf, ThreadPoolExecutor(_ocr_threads or default_workers(0.25)) as pool:
        for number, page in enumerate(pdf, 1):
            text = page.get_text()
            pages.append(Page(number, text, "text_layer" if text.strip() else "none"))
            if _is_scan(text) and (page.get_images() or page.get_drawings()):
                pages[-1].method = "none"
                if can_ocr:
                    scans[number] = pool.submit(_ocr, page.get_pixmap(dpi=300).tobytes("png"))
        for number, scan in scans.items():
            read = scan.result()
            if read.strip():
                page = pages[number - 1]
                page.text, page.method = f"{page.text}\n{read}".strip(), "ocr"
    return pages


def _own_docket(pages: Sequence[Page]) -> Optional[Docket]:
    counts = Counter(s.docket for page in pages for s in stamps_on(page.text))
    return counts.most_common(1)[0][0] if counts else None


def _filed_on(pages: Sequence[Page], doc_type: Optional[str]) -> Optional[str]:
    """When the filing was filed, from the court's stamp. A docket sheet states when the case was opened."""
    if doc_type == "docket":
        return _filed(pages[0].text)
    own = _own_docket(pages)
    return next((s.filed for page in pages for s in stamps_on(page.text) if s.docket == own and s.filed), None)


def split_filings(pages: Sequence[Page]) -> List[Tuple[int, int, Optional[str]]]:
    """(first index, end index, docket entry) for each filing in a PDF."""
    own = _own_docket(pages)
    marks = [next((s for s in stamps_on(p.text) if s.docket == own), None) for p in pages]
    starts = [0]
    for at in range(1, len(pages)):
        before, here = marks[at - 1], marks[at]
        if here and before:
            new = here.entry != before.entry or here.page <= before.page
        elif here:
            new = here.page == 1
        elif before and before.page >= before.pages:
            new = True
        else:
            new = opens_filing(pages[at].text)
        if new:
            starts.append(at)
    ends = [*starts[1:], len(pages)]
    return [(a, b, next((m.entry for m in marks[a:b] if m), None)) for a, b in zip(starts, ends)]


_DISTRICT = re.compile(
    r"\b(?:(NORTHERN|SOUTHERN|EASTERN|WESTERN|MIDDLE|CENTRAL)\s+)?DISTRICT\s+OF\s+(?:THE\s+)?([A-Z]+(?:[ \t]+[A-Z]+)?)", re.I
)
_PRINTED_NUMBER = re.compile(r"\b(?:(\d{1,2})\s*:\s*)?(\d{2,4})\s*-\s*(cr|cv|mj|mc)\s*-\s*0*(\d{1,6})\b", re.I)


def _docket_of(pages: Sequence[Page]) -> Optional[Tuple[str, Docket]]:
    """(district, number) the filing prints. Used to put files together, never written out."""
    head = "\n".join(p.text[:3000] for p in pages[:2])
    district = _DISTRICT.search(head)
    number = _own_docket(pages)
    if number is None:
        printed = _PRINTED_NUMBER.search(head)
        if printed:
            office = int(printed[1]) if printed[1] else None
            number = (office, int(printed[2]) % 100, printed[3].lower(), int(printed[4]))
    if number is None or district is None:
        return None
    return _slug(f"{district[1] or ''} {district[2]}"), number


def read_file(path: Path) -> CourtFile:
    pages = read_pages(path)
    key, named_type, named_entry = read_name(path.name)
    court_file = CourtFile(path, key, _docket_of(pages), stamped=_own_docket(pages) is not None)
    for first, end, entry in split_filings(pages):
        court_file.filings.append(Filing(path, list(pages[first:end]), entry))
    for filing in court_file.filings:
        filing.doc_type = filing_type(*(p.text for p in filing.pages[:TITLE_PAGES]))
        filing.type_from = "title" if filing.doc_type else None
    if len(court_file.filings) == 1:  # a name that states one type describes a one-filing PDF
        only = court_file.filings[0]
        only.entry = only.entry or named_entry
        if named_type and (only.doc_type is None or only.doc_type != _MORE_EXACT.get(named_type)):
            only.doc_type, only.type_from = named_type, "file_name"
    return court_file


# --- files to court cases -----------------------------------------------------------------

# A file named after its docket number or its parties. An id is public, so it takes neither.
_TELLS = re.compile(r"(?:^|_)\d{2,4}_?(?:cr|mj|cv|mc)_?\d+|(?:^|_)vs?_")


def _case_ids(groups: Sequence[Sequence[CourtFile]]) -> List[str]:
    """The case named in the file names. Otherwise a hash of the first PDF, because the court's own
    number leads straight to the docket and has no place in an id, not even hashed.

    A name given to several prosecutions goes to the first of them. The others take the next name on their
    files, or that name with a number."""
    ids: List[str] = []
    for files in groups:
        names = list(dict.fromkeys(f.key for f in files if f.key and not _RECAP_NAME.match(f.path.name) and not _TELLS.search(f.key)))
        if not names:
            names = [hashlib.sha256(files[0].path.read_bytes()).hexdigest()[:12]]
        more = (f"{names[0]}_{n}" for n in itertools.count(2))
        ids.append(next(f"pacer_{name}" for name in itertools.chain(names, more) if f"pacer_{name}" not in ids))
    return ids


def _with_office(files: Sequence[CourtFile]) -> Dict[int, Any]:
    """Each file's court and case number. One that leaves its office out takes it from the others when
    they all name the same office."""
    offices: Dict[Any, set] = {}
    for f in files:
        if f.docket and f.docket[1][0] is not None:
            offices.setdefault((f.docket[0], f.docket[1][1:]), set()).add(f.docket[1][0])
    dockets: Dict[int, Any] = {}
    for at, f in enumerate(files):
        if f.docket:
            court, (office, *number) = f.docket
            known = offices.get((court, tuple(number)), set())
            if office is None and len(known) == 1:
                office = next(iter(known))
            dockets[at] = (court, (office, *number))
    return dockets


def group_files(files: Sequence[CourtFile]) -> List[List[CourtFile]]:
    """Files of one court case together. Two files belong together when they carry the same name key or print
    the same case number. One prosecution is one case, so two names for one number are one case under the
    first name, and a name given to several prosecutions is one case for each of them."""
    dockets = _with_office(files)
    # The criminal numbers the court stamped on files of one name. A file without one stays with the first.
    parts: Dict[str, List[Any]] = {}
    for at, f in enumerate(files):
        if f.key and f.stamped and at in dockets and dockets[at][1][2] == "cr" and dockets[at][1][1:] not in parts.setdefault(f.key, []):
            parts[f.key].append(dockets[at][1][1:])
    keys_of: Dict[Any, List[str]] = {}
    for at, f in enumerate(files):
        if f.key and at in dockets and f.key not in keys_of.setdefault(dockets[at], []):
            keys_of[dockets[at]].append(f.key)
    leader = list(range(len(files)))

    def lead(at: int) -> int:
        while leader[at] != at:
            at = leader[at]
        return at

    first: Dict[Any, int] = {}
    for at, f in enumerate(files):
        docket = dockets.get(at)
        # A number with no courthouse can belong to two cases, so it does not join files with different names.
        sure = docket is not None and (docket[1][0] is not None or len(keys_of.get(docket, [])) < 2)
        numbers = parts.get(f.key or "", [])
        part = numbers.index(docket[1][1:]) if docket and docket[1][1:] in numbers else 0
        for mark in (f.key and ("name", f.key, part), docket if sure else None):
            if mark:
                a, b = sorted((lead(at), lead(first.setdefault(mark, at))))
                leader[b] = a
    groups: Dict[int, List[CourtFile]] = {}
    for at, f in enumerate(files):
        groups.setdefault(lead(at), []).append(f)
    for name, numbers in parts.items():
        if len(numbers) > 1:
            print(f"✓ files named {name} are from {len(numbers)} prosecutions, so they are {len(numbers)} court cases", file=sys.stderr)
    for group in groups.values():
        names = list(dict.fromkeys(f.key for f in group if f.key))
        if len(names) > 1:
            print(f"✓ {', '.join(names)} print the same case number, so they are one court case", file=sys.stderr)
    return list(groups.values())


def _record(case_id: str, files: Sequence[CourtFile]) -> Dict[str, Any]:
    filings, seen, used = [], set(), Counter()
    for f in files:
        file_sha256 = hashlib.sha256(f.path.read_bytes()).hexdigest()
        for filing in f.filings:
            text = hashlib.sha256("\f".join(p.text for p in filing.pages).encode()).hexdigest()
            has_text = any(p.text.strip() for p in filing.pages)
            if has_text and text in seen:  # the same filing sent alone and inside the big PDF
                continue
            seen.add(text)
            kind = filing.doc_type or "other"
            used[kind] += 1
            filings.append(
                {
                    "filing_id": kind if used[kind] == 1 else f"{kind}_{used[kind]}",
                    "doc_type": kind,
                    "type_from": filing.type_from,
                    "docket_entry": filing.entry,
                    "filed": _filed_on(filing.pages, filing.doc_type),
                    "source_file": filing.path.name,
                    "file_sha256": file_sha256,
                    "first_page": filing.pages[0].number,
                    "last_page": filing.pages[-1].number,
                    "pages": [{"page": p.number, "method": p.method, "text": p.text} for p in filing.pages],
                }
            )
    return {
        "id": case_id,
        "source": SOURCE,
        "source_files": [f.path.name for f in files],
        "file_keys": list(dict.fromkeys(f.key for f in files if f.key and not _RECAP_NAME.match(f.path.name))),
        "filings": filings,
    }


def _one_page_at_a_time() -> None:
    global _ocr_threads
    _ocr_threads = 1


def batch(paths: Sequence[Path], workers: int = 1) -> List[Dict[str, Any]]:
    """One record per court case. The files are read in ``workers`` processes."""
    records = []
    files = []
    if workers > 1 and len(paths) > 1:
        read = map_in_order(read_file, paths, min(workers, len(paths)), setup=_one_page_at_a_time)
    else:
        read = map(read_file, paths)
    for path, court_file in zip(paths, read):
        if court_file.filings:
            files.append(court_file)
        else:
            print(f"⚠️  {path.name}: no pages", file=sys.stderr)
    groups = group_files(files)
    for case_id, group in zip(_case_ids(groups), groups):
        record = _record(case_id, group)
        unread = sum(p["method"] == "none" for f in record["filings"] for p in f["pages"])
        if unread:
            print(f"⚠️  {record['id']}: {unread} page(s) have no text. Install tesseract to read scans.", file=sys.stderr)
        records.append(record)
    return records


register_kind(
    "pacer",
    file_name=lambda name: bool(_NAME.match(name) or _RECAP_NAME.match(name)),
    first_page=is_court_filing,
    batch=batch,
    read=read_case,
    needs_release=True,
)
