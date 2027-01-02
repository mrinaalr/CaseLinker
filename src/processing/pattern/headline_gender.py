"""Gender of the accused from the headline and opening lines of a release (#108).

Reads "Salem Man Sentenced to 9 Years" or "deputies arrested a Salem woman". Only the
words the release uses for the accused count, never a name or a pronoun. A man and a
woman accused together give nothing, and so does a pair where one of the two is unclear.
"""

from __future__ import annotations

import re
from typing import Optional, Set

_OPENING_CHARS = 400
_FEMALE_RELATIVE = r"wife|girlfriend|mother|sister|daughter|grandmother|stepmother|female\s+(?:accomplice|co-?defendant)"
_MALE_RELATIVE = r"husband|boyfriend|father|brother|son|grandfather|stepfather|male\s+(?:accomplice|co-?defendant)"
_FEMALE_NOUN, _MALE_NOUN = rf"(?:wom[ae]n|{_FEMALE_RELATIVE})", rf"(?:m[ae]n|{_MALE_RELATIVE})"
_OUTCOME = (
    r"(?:sentenced|arrested|re-?arrested|jailed|imprisoned|pleads?|pled|pleaded|charged|indicted|convicted|faces|facing|found\s+guilty|"
    r"guilty|admits|admitted|accused|extradited|detained|arraigned|apprehended|wanted|behind\s+bars|sent\s+to\s+prison|will\s+spend|"
    r"in\s+custody|taken\s+into\s+custody|gets|receives?|heads?\s+to\s+prison|going\s+to\s+prison)"
)
_ACCUSED_THEN_OUTCOME_RE = re.compile(
    rf"\b(?P<who>man|woman|men|women)\b(?!['’])(?P<between>[^.;!?]{{0,90}}?)\b{_OUTCOME}\b", re.IGNORECASE
)
_RELATIVE_THEN_OUTCOME_RE = re.compile(   # "His Ex-Wife Pleads Guilty", "Mother Sentenced"
    rf"\b(?P<who>{_FEMALE_RELATIVE}|{_MALE_RELATIVE})\s+(?:(?:is|was|were|has\s+been|have\s+been|also)\s+){{0,2}}"
    r"(?:sentenced|arrested|charged|indicted|convicted|plead(?:s|ed)?\s+guilty|pled\s+guilty|found\s+guilty)\b",
    re.IGNORECASE,
)
_OUTCOME_THEN_ACCUSED_RE = re.compile(
    r"\b(?i:arrest(?:ed|s|ing)?|charg(?:ed|es|ing)|indict(?:ed|s|ment)|convict(?:ed|s|ion)|sentenc(?:ed|es|ing)|extradit(?:ed|es|ion))\s+"
    r"(?:(?i:of|against|for|an?|the|one|two|three|four|five|six|local|area|county|former)\s+|[A-Z][\w.'’-]*,?\s+|\d{1,2}[- ]year[- ]old\s+){1,7}?"
    r"(?P<who>(?i:man|woman|men|women))\b(?!['’])"
)
_NOT_THE_ACCUSED_BEFORE_RE = re.compile(   # "produced child pornography with a Colorado woman"
    r"\b(?:with|by|from|(?:rap|assault|abus|kill|murder|stalk|extort|film|record|threaten|harass)(?:ed|ing))\s+"
    r"(?:(?:an?|the|his|her|one|two|three)\s+)?(?:(?!(?:an?|the)\b)[\w.-]+\s+){0,3}$",
    re.IGNORECASE,
)
_SECOND_PERSON_RE = re.compile(   # "man, girlfriend plead guilty", "woman and son", "a woman from Salem and a man from Troy"
    rf"^(?:\s+(?:from|of)\s+[A-Z][\w.,-]*(?:\s+[A-Z][\w.,-]*){{0,3}})?(?:\s*,|\s+(?i:and)|\s*&(?:amp;)?)\s+(?:[\w.'’-]+,?\s+){{0,4}}?(?P<who>(?i:{_FEMALE_NOUN}|{_MALE_NOUN}))\b(?!['’])"
)
_FIRST_PERSON_RE = re.compile(   # who stands before a relative: "Father and Son", "Officer, Wife"
    rf"(?:\b(?P<who>{_FEMALE_NOUN}|{_MALE_NOUN}))?"
    r"(?:\s*,\s+(?:(?:his|her)\s+)?|(?:\s+and|\s*&(?:amp;)?)\s+(?:(?:an?|the|his|her)\s+)?(?:[\w.'’-]+\s+)?)$",
    re.IGNORECASE,
)
_AFTER_PREPOSITION_RE = re.compile(
    r"\b(?:with|by|from|on|of|to|for|against|after|when)\s+(?:(?:an?|the|his|her|their)\s+)?(?:[\w.'’-]+\s+)?$", re.IGNORECASE
)
_TWO_ACCUSED_RE = re.compile(r"\b(?:couple|husband\s+and\s+wife|wife\s+and\s+husband)\b[^.;!?]{0,40}?\b" + _OUTCOME + r"\b", re.IGNORECASE)
_OTHER_PERSON_RE = re.compile(rf"\b(?:{_FEMALE_NOUN}|{_MALE_NOUN})\b(?!['’])", re.IGNORECASE)
_FEMALE_NOUN_RE = re.compile(rf"{_FEMALE_NOUN}$", re.IGNORECASE)


def gender_in_opening(text: str) -> Optional[str]:
    """Gender of the accused from the headline and opening lines. None when it is unclear or the accused are a man and a woman."""
    opening = " ".join(text[:_OPENING_CHARS].split())
    if _TWO_ACCUSED_RE.search(opening):
        return None
    found: Set[str] = set()

    def add(noun: str) -> None:
        found.add("female" if _FEMALE_NOUN_RE.match(noun) else "male")

    for m in _ACCUSED_THEN_OUTCOME_RE.finditer(opening):
        between = m.group("between")
        if _NOT_THE_ACCUSED_BEFORE_RE.search(opening[: m.start()]):
            continue
        second = _SECOND_PERSON_RE.match(between)
        if second:
            add(second.group("who"))
        elif not re.match(r"[^,]{0,30},?\s*who\b", between, re.IGNORECASE):
            others = {bool(_FEMALE_NOUN_RE.match(o.group(0))) for o in _OTHER_PERSON_RE.finditer(between)}
            if others - {bool(_FEMALE_NOUN_RE.match(m.group("who")))}:
                return None   # "woman assaulted, man arrested"
        add(m.group("who"))
    for m in _RELATIVE_THEN_OUTCOME_RE.finditer(opening):
        before = opening[: m.start()]
        first = _FIRST_PERSON_RE.search(before)
        if first and not first.group("who"):
            return None   # "Officer, Wife Sentenced": the officer can be either
        if first:
            add(first.group("who"))
        elif _AFTER_PREPOSITION_RE.search(before):
            continue
        add(m.group("who"))
    for m in _OUTCOME_THEN_ACCUSED_RE.finditer(opening):
        add(m.group("who"))
        second = _SECOND_PERSON_RE.match(opening[m.end():])
        if second:
            add(second.group("who"))
    return found.pop() if len(found) == 1 else None
