"""The short piece of a court filing that is stored and shown beside a value.

The text of a filing never leaves the machine that read it. A snippet is a few words around one value,
and a word that could be a name, a handle, an address or a graphic detail is replaced by ``[withheld]``.
So is what people wrote or said to each other: a quotation, or the lines of a chat.
The rule is to clear words, not to look for names: a word is kept only when it is on a short list or is
an ordinary word, one that many press releases use (``ordinary_words.txt``). A name nobody foresaw is
withheld too, and so is a handle typed in small letters.
"""

from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List, Set, Tuple

from caselinker.linkage.districts import FEDERAL_DISTRICTS

WITHHELD = "[withheld]"
AROUND = 90

_LEGAL = """
act affidavit agent agents agreement alleged allegation allegations america amendment april assistant attachment attorney
august bureau case chapter child children circuit city code complaint complaints conspiracy constitution count counts county court
criminal customs cybercrime cybertip cybertipline data date december defendant defendants department depicts detective division district
document enforcement enticement evidence exhibit exploitation factual facts fbi february federal filed forfeiture friday government grand
guideline guidelines guilty hsi homeland immigration indictment information internet internal investigation investigations investigator
investigators january judge judgment july june jury justice law magistrate march may mhz minor minors missing monday mv national
ncmec nature november october offense offenses officer officers paragraph part penalties penalty plaintiff plea pornography probation
production released revenue rule saturday secret section sections security sentencing september service sex sexual sheriff special state
statement states statute sunday supervised task term thursday title tuesday unit united usc us u.s u.s.c victim victims violation
adjudged affiant amend amends applicant attachment contendere depose deposes duly excerpt foregoing hereafter hereby herein hereinafter imposes
inclusive incorporated inserted intends laying nolo notional observations paragraph paragraphs proffered re-alleged realleged recommends
respectfully reserves screenname seq submits summarized telephonically undersigned versus vs waives
twenty thirty forty fifty sixty seventy eighty ninety hundred
wednesday iphone android samsung ipad macbook windows apple google microsoft
""".split()
# Ordinary words that filings capitalize in titles and headings. No word that is also a common surname.
_TITLE_WORDS = """
abuse access according account accounts acting action activities activity additional address adult advertise advertisement against agency
already although amended among anticipated appeal applicable appointment arrest assessment assigned assistance attempt attempted attempting
attorneys authorized background based basis beginning between birth calculation category cell changes charge charges citations clerk co-
conspirator coercion commerce commission commit committed communicate communications community computer concluded concurrent conduct
consecutive constituting continued controlled convicted counsel courtroom crime crimes custody dated declaration defense depiction
depictions description despite detention direct directly dismissed disposition distribute distributing distribution docket drug effective
eight either email employee engage engaged engaging entered enterprise entice estimated eventually explicit exploit exploited facilitate
facilitating facility false father felony female fifteen filing finally finding firearm followed foreign forensic form four fraud further
furtherance general generally help history however identity ii iii illegal illicit images immediate imprisonment incarceration individual
informant initially instructions intent interstate investigating investigative involving jurisdiction laundering level location male
mandatory material message messages money months mother motion moving murder number object obstruction obtain obtaining offender office only
opening original out paragraphs pending person persons phone plus police possess possession premises presentence previous printed prison
process produce producing promises public receipt receive receiving redacted referred register registration relation release remote report
reports representative requested required residence resident respectfully revocation schedule sealed search second sent sentence serial
server seven sexually sheet shortly similarly six standard statements status statutes subject subsequent substance superseding sworn system
telephone ten terminated third thirty threats three throughout times total trafficking transport transportation transporting travel trial
twelve two ultimately user username verdict violations violence visual website year years
""".split()
_LABEL = re.compile(r"(?:COUNT|[Cc]ount)-?\d{1,2}|\d+(?:st|nd|rd|th|am|pm|GB|TB|MB)|\d+-year-old|\d{3,4}[A-Z]")  # not an account name
_GRAPHIC = re.compile(
    r"^(?:genital\w*|vagin\w*|penis\w*|penile|anal(?:ly)?|anus|oral|masturbat\w*|ejaculat\w*|penetrat\w*|erect\w*|breasts?|buttocks|nipples?|"
    r"intercourse|sodom\w*|rap(?:e|ed|ing)|bestiality|sadis\w*|masochis\w*|bondage|clitor\w*|pubic|semen|digitally|fondl\w*|fuck\w*|"
    r"nud(?:e|es|ity)|naked|topless|shirtless|hardcore|testic\w*|scrotum|crotch|groin|thighs?|panties|underwear|bikini|puberty|orgasm\w*|dildo\w*|vibrator|"
    r"dick|cock|puss(?:y|ies)|cum(?:ming)?|suck\w*|lick\w*|blowjobs?|handjobs?|horny|shit\w*|bitch\w*|"
    r"jerk(?:ing|s)?|finger(?:ing|s|ed)?|wet|boobs?|tits?|ass|butt|sluts?|whores?|sexy|preteens?|pthc|jailbait|moan\w*|spread(?:ing)?|squirt\w*|threesome|incest\w*)$",
    re.I,
)
_DESCRIBES = 3
# E-mail, handle, link, case number, phone, social security number, long number, street address, initials, IP address.
_IDENTIFIER = re.compile(
    r"\S+@\S+|@\w+|\b(?:https?://|www\.)\S+|\b\S+\.(?:com|net|org|onion|gov)\b\S*|"
    r"\b\d{1,2}:\d{2}-[A-Za-z]{2}-\S+|\b(?:\d{1,4}[-:])?(?i:cr|cv|mj|sw|mag|crim|po)\.?[-–]\d[\w–-]*|(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b|\b\d{3}-\d{2}-\d{4}\b|\b\d{7,}\b|"
    r"\b\d{1,5}\s+(?:[NSEW]\.?\s+)?[A-Z]\w+\s+(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Ln|Lane|Blvd|Way|Ct|Court|Pl|Place)\b\.?|"
    r"(?<![A-Za-z.])(?!U\.\s?S\.)(?:[A-Z]\.\s?){2,4}|\b(?:\d+\.){3}\d+\b"
)
# An initial beside a withheld name, or one that stands for a name: "A., the child". Not "B. Background" nor the "V." of a caption.
_INITIAL = re.compile(
    rf"{re.escape(WITHHELD)} (?![UV]\.)[A-Z]\.(?![\w.])|(?<![\w.])(?![UV]\.)[A-Z]\.\s?{re.escape(WITHHELD)}|(?<![\w.)§])(?![UV]\.)[A-Z]\.(?=,| [a-z])")
# What a filing calls a child: "Minor Victim 1", "Victim A", "Jane Doe 2", "MV3". Not "a minor 14 years old".
_CHILDS_LABEL = re.compile(
    r"\b(?:(?i:(?:minor|child)\s+victims?|victims?|(?:jane|john)\s+does?)[\s-]*(?i:no\.\s*|\#)?(?:\d{1,2}|[A-Z])\b(?![\d%])\.?|"
    r"(?i:minor|child|girl|boy|juvenile|female|male)[\s-]+(?:[A-Z]\b\.?|\#?\s?\d{1,2}\b(?!\s?(?:%|-|:|U\.?\s?S|to\b|or\b|and\b|years?|yrs?|months?|days?)))|"
    r"(?:Minor|Child|Girl|Boy|Juvenile)\s\d{1,2}\b(?=\s(?:to|or|and)\b(?!\s\d))|(?i:MV|CV|JD)[\s-]?\d{1,2}\b|V\d{1,2}\b)")
_ACCOUNT_CUE = re.compile(
    r"\b(?:user\s?names?|user\s?ids?|screen\s?names?|handles?|accounts?|display\s+names?|monikers?|alias(?:es)?|a/?k/?a|passwords?|named|called|nicknames?)\b"
    r"[\s:,]*(?:(?:is|was|of|as)\s+)?",
    re.I,
)
_QUOTE = re.compile(r"[“”\"]")
# "SUBJECT: how old are you": a chat line is a speaker, a colon and words to or about oneself.
_CHAT = re.compile(r"(?:^|(?<=\s))[\[(]?[A-Za-z][\w.'’-]*[\])]?(?:\s\d{1,2})?\s?:\s")
_SPEAKER = re.compile(r"[\[(]?(?:child|minor|victim|mv\d*|suspect|subject|target|unsub|user\w*|uc|uco|oce)\b", re.I)
_SPEECH_ENDS = re.compile(r"\n\s*\n|\n\s*\d{1,3}\.\s")  # a new paragraph: a missing closing mark does not swallow the page
_LONGEST_SPEECH = 900
_TO_EACH_OTHER = re.compile(r"\b(?:I|I['’]\w+|you|your|ur|u|me|my|we|lol|yes|yeah|hey|hi)\b", re.I)
_MIXED = re.compile(r"\b(?=\w*\d)(?=\w*[A-Za-z_])\w{4,}\b|\b\w+_\w*\b")  # letters with digits, as in an account name
_WORD = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_AFTER_TITLE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|SA|TFO|Det|Sgt|Lt|Ofc|Hon)\.?\s+|\b(?:Agent|Detective|Officer|Judge|Attorney|Investigator|Sergeant|Deputy|Analyst|Trooper)\s+",
    re.I,
)
_PARTY = re.compile(r"(?:^|\s)(?:v\.|vs\.|V\.)\s([\s\S]{0,400}?)(?:Defendants?\b|DEFENDANTS?\b|$)")
_FUNCTION_WORDS = frozenset(
    """a after all also am an and any are as at be been before but by called did do does during each for from had has have he her him his
    if in into is it its known known no nor not of off on or other our over own same she so such than that the their them then there these
    they this those through to under until up upon was were what when where which while who whom will with within without you your""".split()
)


@lru_cache(maxsize=1)
def _ordinary() -> FrozenSet[str]:
    return frozenset(Path(__file__).with_name("ordinary_words.txt").read_text(encoding="utf-8").split())


def _allowed() -> Set[str]:
    from caselinker.processing.pattern import pattern_processing as press

    platforms = {w.lower() for label, _ in press._PLATFORM_SPECS for w in _WORD.findall(label)}
    states = {w.lower() for state in FEDERAL_DISTRICTS for w in state.split()}
    return set(_LEGAL) | set(_TITLE_WORDS) | platforms | states | {"northern", "southern", "eastern", "western", "middle", "central"}


class Snippets:
    """Cuts and masks snippets for one court case."""

    def __init__(self, record: Dict[str, Any]) -> None:
        self._pages = {(f["filing_id"], p["page"]): p["text"] for f in record["filings"] for p in f["pages"]}
        self._speech: Dict[Tuple[str, int], List[Tuple[int, int]]] = {}
        self._allowed = _allowed()
        self._lower: Counter = Counter()
        self._upper: Counter = Counter()  # capitalized where a sentence does not begin
        self._people: Set[str] = set()
        for text in self._pages.values():
            for word in _WORD.finditer(text):
                if word[0].islower():
                    self._lower[word[0]] += 1
                elif not _starts_sentence(text[: word.start()][-6:], opens=word.start() == 0):
                    self._upper[_bare(word[0])] += 1
        for text in self._pages.values():
            for party in _PARTY.finditer(text):
                self._people |= {_bare(w) for w in _WORD.findall(party[1]) if w[0].isupper() and len(w) > 1} - self._known()
            for title in _AFTER_TITLE.finditer(text):
                run = re.match(r"(?:[A-Z][\w'’-]*\.?\s*){1,3}", text[title.end() : title.end() + 60])
                if run:
                    self._people |= {b for b in map(_bare, _WORD.findall(run[0])) if len(b) > 1 and self._upper[b] > self._lower[b]} - self._known()

    def _known(self) -> Set[str]:
        return self._allowed | _FUNCTION_WORDS

    def around(self, filing_id: str, page: int, start: int, end: int, *, quoted: bool = True) -> str:
        """The words around a span, masked. A value inside a quotation stays readable unless ``quoted`` is false:
        a platform or an age tells nothing of what was said, the wording of an act does."""
        text = self._pages[(filing_id, page)]
        left, right = max(0, start - AROUND), min(len(text), end + AROUND)
        while left > 0 and not text[left - 1].isspace():
            left -= 1
        while right < len(text) and not text[right].isspace():
            right += 1
        speech = [(max(a, left) - left, min(b, right) - left) for a, b in self._speech_on(filing_id, page) if a < right and b > left]
        value = (start - left, end - left) if quoted else (0, 0)
        return self.mask(text[left:right], opens=_starts_sentence(text[max(0, left - 6) : left], opens=left == 0), value=value, speech=speech)

    def _speech_on(self, filing_id: str, page: int) -> List[Tuple[int, int]]:
        """Where people speak on a whole page. A snippet can be cut from the middle of a long message."""
        if (filing_id, page) not in self._speech:
            text = self._pages[(filing_id, page)]
            found = []
            for start, end in (*self._quotations(text), *_conversation(text)):
                stop = _SPEECH_ENDS.search(text, start, end)
                found.append((start, min(end, stop.start() if stop else end, start + _LONGEST_SPEECH)))
            self._speech[(filing_id, page)] = found
        return self._speech[(filing_id, page)]

    def mask(self, text: str, *, opens: bool = True, value: Tuple[int, int] = (0, 0), speech: Iterable[Tuple[int, int]] = ()) -> str:
        if sum(bool(_GRAPHIC.match(_bare(word))) for word in _WORD.findall(text)) >= _DESCRIBES:
            speech = [(0, len(text))]  # it describes the abuse, or names the files: nothing but the value is kept
        text = self._withhold_speech(text, value, speech)
        text = _IDENTIFIER.sub(lambda m: WITHHELD + (" " if m[0][-1].isspace() else ""), text)
        text = _CHILDS_LABEL.sub(WITHHELD, text)
        text = self._mask_accounts(text)
        text = _MIXED.sub(lambda m: m[0] if _LABEL.fullmatch(m[0]) else WITHHELD, text)
        out: List[str] = []
        last = 0
        for word in _WORD.finditer(text):
            out.append(text[last : word.start()])
            masked = text[max(0, word.start() - 1) : word.end() + 1] == WITHHELD
            first = _starts_sentence(text[max(0, word.start() - 6) : word.start()], opens=opens and word.start() == 0)
            out.append(word[0] if masked or self._clear(word[0], first) else WITHHELD)
            last = word.end()
        out.append(text[last:])
        joined = re.sub(r"\s+", " ", "".join(out)).strip()
        joined = _INITIAL.sub(WITHHELD, joined)
        return re.sub(rf"{re.escape(WITHHELD)}(?:[\s,.'’&-]*{re.escape(WITHHELD)})+", WITHHELD, joined)

    def _withhold_speech(self, text: str, value: Tuple[int, int], speech: Iterable[Tuple[int, int]]) -> str:
        """Withhold quotations and chat lines, except the value the snippet is about."""
        spoken = _joined([*speech, *self._quotations(text), *_chat_lines(text)])
        out, at = [], 0
        for start, end in spoken:
            out.append(text[at:start] + WITHHELD)
            if start <= value[0] < value[1] <= end:
                out.append(f" {text[slice(*value)]} {WITHHELD}")
            at = end
        return "".join(out) + text[at:]

    def _quotations(self, text: str) -> Iterator[Tuple[int, int]]:
        """Quotations, also one that begins before the snippet or ends after it. A quoted legal phrase or
        abbreviation of up to three words stays."""
        opened = None
        for mark in _QUOTE.finditer(text):
            before, after = text[: mark.start()][-1:], text[mark.end() :][:1]
            opens = mark[0] == "“" or (mark[0] == '"' and opened is None and (not before or before in " \n([-") and after.strip() != "")
            if opens:
                opened = mark.start() if opened is None else opened
            else:
                start, opened = opened or 0, None
                words = _WORD.findall(text[start : mark.start()])
                plain = len(words) <= 3 and all(_bare(w) in self._known() or (len(words) > 1 and w.islower()) for w in words)
                if not plain or re.search(r"\d|@", text[start : mark.start()]):
                    yield start, mark.end()
        if opened is not None:
            yield opened, len(text)

    @staticmethod
    def _mask_accounts(text: str) -> str:
        """Withhold the word after "username", "account" and the like, unless it carries the sentence on."""
        out, at = [], 0
        for cue in _ACCOUNT_CUE.finditer(text):
            token = re.match(r"[^\s,;.()]+", text[cue.end() :])
            if cue.start() < at or not token or _bare(token[0]) in _FUNCTION_WORDS:
                continue
            if token[0].isalpha() and token[0].islower() and not re.search(r"name|handle|moniker|alias|a/?k/?a|password|id", cue[0], re.I):
                continue  # "accounts used by": an ordinary word
            out.append(text[at : cue.end()] + WITHHELD)
            at = cue.end() + token.end()
        return "".join(out) + text[at:]

    def _clear(self, word: str, first: bool) -> bool:
        bare = _bare(word)
        if _GRAPHIC.match(bare) or bare in self._people:
            return False
        if bare in self._allowed or len(bare) == 1 or bare in _FUNCTION_WORDS:
            return True
        if not all(part in _ordinary() or part in self._allowed for part in bare.split("-")):
            return False
        # Capitalized: ordinary only where a sentence or an all-capitals heading explains the capital.
        return word[0].islower() or ((first or word.isupper()) and self._lower[bare] > self._upper[bare])


def _bare(word: str) -> str:
    return re.sub(r"['’]s?$", "", word).lower()


def _starts_sentence(before: str, *, opens: bool) -> bool:
    before = before.rstrip()
    return opens if not before else bool(re.search(r"[.!?:]$|\d\.$|[\])]$", before))


def _turns(text: str) -> Iterator[Tuple[int, int]]:
    turns = [turn.start() for turn in _CHAT.finditer(text)] + [len(text)]
    yield from zip(turns, turns[1:])


def _chat_lines(text: str) -> Iterator[Tuple[int, int]]:
    """Lines like "SUBJECT: did you see it", told by a word people use to each other or by a speaker who starts in small letters."""
    for start, end in _turns(text):
        said = text[start:end].split(":", 1)[1].lstrip()
        if _TO_EACH_OTHER.search(said) or (_SPEAKER.match(text, start) and said[:1].islower()):
            yield start, end


def _conversation(text: str) -> Iterator[Tuple[int, int]]:
    """Speakers who take turns on a page. One label with a colon is usually a line of a form."""
    spoken = [(start, end) for start, end in _turns(text) if _SPEAKER.match(text, start)]
    for at, (start, end) in enumerate(spoken):
        if any(abs(start - other) < _LONGEST_SPEECH for other, _ in spoken[max(0, at - 1) : at] + spoken[at + 1 : at + 2]):
            yield start, end


def _joined(spans: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Overlapping spans as one."""
    out: List[Tuple[int, int]] = []
    for start, end in sorted(spans):
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]))
        else:
            out.append((start, end))
    return out
