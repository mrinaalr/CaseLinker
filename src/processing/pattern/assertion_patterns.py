"""
Regex assertion producers (evidence family ``surface_pattern``) for CaseLinker 3.0.

Each producer returns raw assertions (field, method, value, role, span) over the
original case_text. Roles come from lexical evidence attached to the mention,
never from the numeric value: a 17 can be a defendant, an 18 a statutory threshold.
All assertions are gated in assertions.gate_assertion before use.

Existing 2.x gates are reused as validators here (comma-age false-positive
filters, URL-junk and sentencing-anchor checks, the victim-age gate v2).
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

_PATTERN_LAYER = Path(__file__).resolve().parent
_PROCESSING_LAYER = _PATTERN_LAYER.parent

import caselinker.processing.field_assertions.span_gate as sg  # noqa: E402

import caselinker.processing.pattern.pattern_processing as _pp
REGEX_VERSION = "regex_3.0.4"
GATE_VERSION = "victim_age_gate_v2"

# ---------------------------------------------------------------------------
# Shared lexicons
# ---------------------------------------------------------------------------

VICTIM_NOUNS = (
    r"victims?|girls?|boys?|child(?:ren)?|minors?|juveniles?|daughters?|sons?|step-?daughters?|step-?sons?|"
    r"nieces?|nephews?|granddaughters?|grandsons?|students?|teens?|teenagers?|toddlers?|infants?|bab(?:y|ies)|"
    r"(?:fe)?male\s+(?:victims?|child(?:ren)?|juveniles?|minors?|students?)|youths?|kids?|preteens?|sisters?|brothers?"
)
ADULT_NOUNS = (
    r"man|men|woman|women|adults?|residents?|defendants?|suspects?|offenders?|teachers?|coach(?:es)?|"
    r"priests?|pastors?|officers?|deputy|deputies|employees?|nurses?|doctors?|stepfathers?|fathers?|"
    r"grandfathers?|uncles?|boyfriends?|husbands?|soldiers?|sailors?|airm[ae]n|marines?|inmates?|"
    r"registered\s+sex\s+offenders?|sex\s+offenders?|predators?|truck\s+drivers?|bus\s+drivers?|youth\s+pastors?"
)
_DEFENDANT_VERBS = (
    r"arrested|charged|sentenced|pleaded|pled|convicted|indicted|admitted|confessed|booked|faces|"
    r"accused|found\s+guilty|received\s+the\s+(?:prison\s+)?(?:term|sentence)|surrendered|extradited|arraigned"
)
_LE_CUES = re.compile(
    r"\b(?:undercover|officers?|agents?|deput(?:y|ies)|detectives?|police|investigators?|sting|task\s+force|"
    r"law\s+enforcement|sheriff'?s?|troopers?|FBI|HSI|ICAC|KCSO|decoys?|special\s+agent|Net\s+Nanny)\b",
    re.IGNORECASE,
)
_NOT_PERSON_FIRST = frozenset(
    t.lower() for t in (
        "The", "A", "An", "He", "She", "They", "His", "Her", "Police", "Officers", "Authorities", "Judge",
        "Attorney", "Court", "County", "State", "District", "Department", "Office", "Sheriff", "Count",
        "Case", "Source", "Publication", "January", "February", "March", "April", "May", "June", "July",
        "August", "September", "October", "November", "December", "Monday", "Tuesday", "Wednesday",
        "Thursday", "Friday", "Saturday", "Sunday", "In", "On", "At", "By", "For", "From", "Of", "And",
        "U.S", "United", "Federal", "This", "That", "These", "Those", "Investigators", "Detectives",
    )
) | _pp._COMMA_AGE_BLOCKLIST_FIRST_TOKEN
_VICTIM_ALIASES = re.compile(r"\b(?:Doe|Victim|Minor|Child|Juvenile)\b")

_NAME_RE = r"[A-Z][\w'’\-]*\.?(?:\s+[A-Z][\w'’\-]*\.?){0,4}"
_DEFENDANT_SUBJECT_RE = re.compile(
    rf"\b([A-Z][a-z'’\-]{{2,}})(?:\s+(?:Jr|Sr|II|III)\.?)?(?:\s*\(\d{{1,3}}\))?,?\s+(?:(?:[a-z]\w*|\d{{1,3}}),?\s+){{0,3}}?"
    rf"(?:was|were|is|has\s+been|had\s+been|has|had|will\s+be|also|later|then|previously)?\s*"
    rf"(?:{_DEFENDANT_VERBS})\b"
)


def defendant_surnames(text: str) -> Set[str]:
    """Capitalized tokens that appear as the subject of a defendant verb."""
    out: Set[str] = set()
    for m in _DEFENDANT_SUBJECT_RE.finditer(text):
        tok = m.group(1)
        if tok.lower() in _NOT_PERSON_FIRST or tok.isupper():
            continue
        out.add(tok.casefold())
    return out


def _name_tokens(name: str) -> List[str]:
    return [t.strip(".,;:\"'()[]") for t in name.split() if t.strip(".,;:\"'()[]")]


def _entity_is_defendant(name: str, defendants: Set[str]) -> bool:
    toks = [t for t in _name_tokens(name) if t.lower() not in ("jr", "sr", "ii", "iii")]
    return bool(toks) and toks[-1].casefold() in defendants


def _is_person_name(name: str) -> bool:
    toks = _name_tokens(name)
    if not toks:
        return False
    if toks[0].lower().rstrip(".") in _NOT_PERSON_FIRST:
        return False
    if all(t.isupper() and len(t) > 1 for t in toks):
        return False  # ALL-CAPS dateline ("LEXINGTON, Ky.")
    if len(toks) == 1 and len(toks[0]) <= 2:
        return False
    return not _pp._ROMAN_NUMERAL_TOKEN_RE.match(toks[-1])


def _raw(field: str, value, role: str, start: int, end: int, confidence: float,
         method: str = "regex", version: str = REGEX_VERSION, **extras) -> Dict:
    return {
        "field": field,
        "method": method,
        "method_version": version,
        "value": value,
        "role": role,
        "span_start": start,
        "span_end": end,
        "confidence": confidence,
        "extras": {k: v for k, v in extras.items() if v is not None},
    }


# ---------------------------------------------------------------------------
# Ages
# ---------------------------------------------------------------------------

_NUMBER_TOKEN_RE = re.compile(rf"(?<![\w$])({sg.NUMBER_RE})(?![\w])", re.IGNORECASE)


def age_mentions(text: str) -> List[Tuple[int, int, int, str]]:
    """Every age-shaped token: (start, end, age, shape). The candidate set for all families."""
    out = []
    for m in _NUMBER_TOKEN_RE.finditer(text):
        s, e = m.start(1), m.end(1)
        ok, shape = sg.age_support(text, s, e, None)
        if ok:
            out.append((s, e, sg.parse_number(m.group(1)), shape))
    return out


_STATUTORY_LEFT = re.compile(
    r"\b(?:under|younger\s+than|below|less\s+than|over|older\s+than)\s+(?:the\s+)?(?:age\s+of\s+|ages?\s+)?$", re.I
)
_STATUTORY_RIGHT = re.compile(r"^\s*(?:years?\s+(?:of\s+age\s+)?)?or\s+(?:younger|older|under)\b", re.I)
_AGE_OF_CONSENT_LEFT = re.compile(r"\bage\s+of\s+consent\s+(?:is|of)\s+$", re.I)
_PERSONA_LEFT = re.compile(
    r"\b(?P<verb>pos(?:e|es|ed|ing)|pretend(?:s|ed|ing)?\s+to\s+be|portray(?:s|ed|ing)?|purport(?:s|ed|ing)?\s+to\s+be"
    r"|claim(?:s|ed|ing)?\s+to\s+be|profile\s+of|persona\s+of|identif(?:y|ies|ied|ying)\s+(?:him|her|them)sel(?:f|ves)\s+as"
    r"|represent(?:s|ed|ing)?\s+(?:him|her|them)sel(?:f|ves)\s+as|(?:said|told\s+\w+|claimed|claiming|stated|lied\s+that)\s+(?:that\s+)?(?:he|she|they)\s+(?:was|were|is)"
    r"|believ(?:ed|ing)\s+(?:to\s+be|(?:he|she|they)\s+was|was)|thought\s+(?:was|to\s+be|(?:he|she|they)\s+was)"
    r"|fictitious|fictious|fictional|fake|purported|notional|non-?existent|imaginary)"
    r"\s+(?:as\s+)?(?:an?\s+|the\s+)?(?:(?!\d)[\w'’\-]+\s+){0,2}$",
    re.I,
)
_PERSONA_RIGHT = re.compile(r"^\W*(?:years?\W*olds?\W+)?(?:\w+\s+){0,2}?(?:decoys?|personas?|undercover|online\s+profile|fictitious)\b", re.I)
# "in which he believed he was communicating over the Internet with a thirteen-year-old girl":
# a belief verb earlier in the clause plus a sting/undercover cue in the sentence = decoy persona.
_BELIEVED_CLAUSE_LEFT = re.compile(r"\b(?:believ(?:ed|es|ing)|thought|thinking)\b[^.;:]{0,90}$", re.I)
# "whom he believed was the father of a nine-year-old boy" — the age is the persona's child,
# and the two-word persona window stops before "father of a".
_BELIEVED_PARENT_LEFT = re.compile(
    r"\bbeliev(?:ed|es|ing)\s+was\s+the\s+(?:father|mother|parent|dad|mom|guardian)\s+of\s+(?:a|an|the)\s+$",
    re.I,
)
_STING_CUES = re.compile(r"\b(?:undercover|sting|decoys?|posing|posed|pretend\w*|fictitious)\b", re.I)
_VICTIM_NOUN_EXACT = re.compile(r"\bvictims?\b", re.I)
_VICTIM_RIGHT = re.compile(
    rf"^\W*(?:years?\W*olds?\W*|months?\W*olds?\W*)?"
    rf"(?:(?!(?:on|in|of|for|with|at|by|from|to|and|or)\b)[A-Za-z'’\-]+\s+){{0,2}}?(?:{VICTIM_NOUNS})\b",
    re.I,
)
_ADULT_RIGHT = re.compile(rf"^\W*(?:years?\W*olds?\W*)?(?:[\w'’\-,]+\s+){{0,3}}?(?:{ADULT_NOUNS})\b", re.I)
_FEMALE_MALE_RIGHT = re.compile(r"^\W*(?:years?\W*olds?\W*)(?:fe)?male\b(?!\s+(?:suspect|defendant|offender|adult))", re.I)
_VICTIM_LEFT = re.compile(
    rf"\b(?:{VICTIM_NOUNS})(?:\s*,\s*|\s+)(?:an?\s+)?(?:who\s+)?(?:(?:was|is|were)\s+)?(?:then\s+)?(?:only\s+)?"
    r"(?:approximately\s+|about\s+|around\s+|just\s+)?(?:(?:between\s+the\s+)?ages?d?\s+(?:of\s+)?)?"
    rf"(?:{sg.NUMBER_RE}\s*(?:and|to|-|through|thru)\s*)?$",
    re.I,
)
_JUVENILE_DEFENDANT_RIGHT = re.compile(
    rf"^\W*(?:years?\W*olds?\W*)?(?:\w+\s+){{0,2}}?(?:boy|girl|teen|teenager|juvenile|male|female|youth)\s+"
    rf"(?:was|were|has\s+been|is|had\s+been)\s+(?:also\s+)?(?:{_DEFENDANT_VERBS})\b",
    re.I,
)
# "A 17-year-old student from Bergen County, whose name is not being released, was arrested
# on Aug. 17 and charged": the subject of the charge, with a place or an aside in between (#58).
_JUVENILE_DEFENDANT_SENTENCE = re.compile(
    rf"^\W*(?:years?\W*olds?\W*)?(?:\w+\s+){{0,2}}?(?:boy|girl|teen|teenager|juvenile|male|female|youth|student)"
    r"(?:\s+(?:from|of)\s+[A-Z][\w'’\- ]{1,40}?)?\s*(?:,[^.;]{0,120}?,)?\s+"
    rf"(?:was|were|has\s+been|is|had\s+been)\s+(?:also\s+)?(?:{_DEFENDANT_VERBS})\b",
    re.I,
)
_CONTACT_WITH_CHILD_LEFT = re.compile(
    rf"\b(?:with|met|contacted|messaged|threatened|assaulted|abused|lured|enticed)\s+(?:an?|the)\s+(?:[\w-]+\s+)?(?:{VICTIM_NOUNS})\s*,\s*$",
    re.I,
)
_NAME_BEFORE_COMMA = re.compile(
    rf"({_NAME_RE})(?:,?\s+(?:Jr|Sr|II|III|IV)\.?)?\s*(?:,|\()\s*(?:(?:then|now|age|aged)\s+)?$"
)
# "charged Cesar Garcia (age 45)" / "arrested Cesar Garcia (45)" — the verb is before the name,
# not after the number.
_CHARGED_PAREN_AGE = re.compile(
    rf"\b(?:charged|arrested|indicted|arraigned|booked)\s+{_NAME_RE}\s*\(\s*(?:age[d]?\s*)?$",
    re.I,
)
_VICTIM_PAREN_AGE = re.compile(
    rf"\b(?:victim|minor|child)\b[^.]{{0,40}}\(\s*age[d]?\s*$",
    re.I,
)
# Adult or child victims named by the crime they suffered: "sexual assault of a 76-year-old woman"
_CRIME_OBJECT_LEFT = re.compile(
    r"\b(?:assault(?:ing)?|abus(?:e|ing)|rap(?:e|ing)|murder(?:ing)?|kill(?:ing)?|kidnapp?(?:ing)?|attack(?:ing)?"
    r"|robb(?:ery|ing)|exploit(?:ation|ing)|molest(?:ation|ing)|homicide|shooting|death|battery|stalking|trafficking)"
    r"\s+(?:of|on|against)\s+(?:a|an|the|his|her)\s+$",
    re.I,
)
# Headlines and ledes naming the arrestee by age: "ARREST OF 18-YEAR-OLD ON 40 COUNTS"
_ARREST_OF_LEFT = re.compile(
    r"\b(?:arrest(?:ed|s)?|charg(?:ed|es)|indict(?:ed|s)?|apprehend(?:ed)?|booked)\s+(?:of\s+)?(?:a|an|the)?\s*$", re.I
)
# "they discovered that the 40 year old dog groomer" / "the suspect was ... a 26 year old"
_DISCOVERED_THE_LEFT = re.compile(
    r"\b(?:discovered|learned|found|identified)\s+that\s+the\s+$", re.I
)
_SUSPECT_WAS_A_LEFT = re.compile(r"\bsuspect\s+was\b[^.]{0,60}\ba\s+$", re.I)
# "arrested two men ages 34 and 35"
_ARRESTED_AGES_LEFT = re.compile(
    r"\b(?:arrested|charged|indicted)\s+(?:(?:two|three|four|\d+)\s+)?"
    r"(?:men|women|males?|females?|suspects|individuals|people|defendants)\s+ages?\s+$",
    re.I,
)
_ARRESTED_AGES_HIGH_LEFT = re.compile(
    r"\b(?:arrested|charged|indicted)\b[^.]{0,50}\bages?\s+\d{1,2}\s+(?:and|to)\s+$",
    re.I,
)
_HAD_CHILD_RIGHT = re.compile(
    r"^\W*(?:years?\W*olds?\W*)(?:and\s+an?\s+\d{1,2}\s+years?\W*olds?\s+)?(?:daughter|son|child|stepdaughter|stepson)\b",
    re.I,
)
_VICTIM_RANGE_HIGH_LEFT = re.compile(
    r"\bvictims?,?\s+ages?\s+\d{1,2}\s+(?:thru|through|to|-)\s+$",
    re.I,
)
# "children and youth between the ages of 13 and 18" is a span, not two victims.
_BETWEEN_AGES_LEFT = re.compile(
    rf"\bbetween\s+the\s+ages?\s+of\s+(?:{sg.NUMBER_RE}\s+(?:and|to|through|thru|-)\s+)?$",
    re.I,
)
_COURT_NATIONAL_RIGHT = re.compile(
    r"years?\W*olds?\s+(?:\w+\s+){0,4}national\b[^.]{0,50}\b(?:court|appear|charged|arrest)",
    re.I,
)
_POTENTIAL_LEFT = re.compile(r"\b(?:access\s+to|potential(?:ly)?|possible|might\s+have|may\s+have)\b[^.;]{0,40}$", re.I)
# A single-letter initial ("Ronnie J. Alexander") is a name token.
_NAME_AFTER_YEAR_OLD = re.compile(r"^\W*years?\W*olds?\s+((?:[A-Z][\w'’\-]*\.?\s+){1,3}[A-Z][\w'’\-]+)")
_ANAPHOR_LEFT = re.compile(r"\b(?:the|this)\s+$", re.I)
_ANAPHOR_RIGHT = re.compile(r"^\W*years?\W*olds?\b(?!\s+(?:[a-z]+\s+){0,2}(?:" + VICTIM_NOUNS + r"|" + ADULT_NOUNS + r")\b)", re.I)
_DEFENDANT_CUE = re.compile(rf"\b(?:allegedly|admitted|confessed|told\s+(?:police|investigators|detectives|officers)|{_DEFENDANT_VERBS})\b", re.I)
_TIME_QUALIFIER_LEFT = re.compile(r"\b(?:then|at\s+the\s+time|when\s+(?:he|she|they)\s+was|was\s+then)\s+(?:\w+\s+)?$", re.I)
# "advised that the “child” was 13" after an undercover pose. The age is the persona, not a child in the case.
_DESCRIBED_CHILD_AGE = re.compile(
    r"\b(?:advised|told|informed)\s+that\s+(?:the\s+)?[\"'“”]?(?:child|minor|girl|boy)[\"'“”]?\s+(?:was|is|were)\s+$",
    re.I,
)


# A stated span of victim ages ("girls between the ages of 8 and 13", "victims ages 6 to 16",
# "an 8- to 10-year-old girl") is kept as a span (#19). The ends are not two victims.
_VICTIM_ESTIMATED_LEFT = re.compile(
    rf"\b(?:{VICTIM_NOUNS})\s+(?:who\s+)?(?:(?:was|were|is|are|appear(?:ed|s)?)\s+)?"
    rf"(?:estimated\s+to\s+be|approximately|about|around|roughly)\s+(?:between\s+)?"
    rf"(?:{sg.NUMBER_RE}\s*(?:and|to|-|through|thru)\s*)?$",
    re.I,
)
VICTIM_RANGE_MAX_AGE = 17
# "slideshows of CSAM focused on girls roughly 7 to 12 years old": ages of children shown in
# material, wherever the material word sits in the sentence.
_MATERIAL_IN_SENTENCE = re.compile(
    r"\b(?:images?|videos?|photos?|photographs?|pictures?|files?|porn\w*|csam|materials?|depict\w*|collections?"
    r"|slideshows?|footage|movies?|posing|objectionable|publications?|shows?|showing)\b",
    re.I,
)
# Spans that describe a group, not children in this case: a study ("one in seven children, ages
# 10 to 17"), or the children someone works with ("a tennis coach for children between …").
_GROUP_SPAN_LEFT = re.compile(
    r"\b(?:\d+|one)\s+in\s+(?:\d+|\w+)\b|\bpercent\b|%|\bstud(?:y|ies)\b|\bstatistics?\b|\bsurvey\b"
    r"|\b(?:coach|teacher|tutor|instructor|counselor|mentor|program|camp|league|class(?:es)?|lessons?|serv(?:es|ed|ing))\b[^.;]{0,40}$"
    r"|\b(?:attract\w*|preferences?|interest(?:ed)?\s+in|fantas\w*)\b[^.;]{0,70}$",
    re.I,
)
# "to entice a 13-year-old female", "sexual relations with a 15-year old female": the child the
# act was done to. Not "identified as a 13-year-old female" or "a 16-year-old male had recorded".
_ACTED_ON_LEFT = re.compile(
    r"\b(?:with|entic\w+|coerc\w+|contact\w*|solicit\w+|abus\w+|assault\w+|molest\w+|rap(?:e|ed|ing)|lur(?:e|ed|ing)"
    r"|direct(?:ed|ing)?|messag\w+|text(?:ed|ing)|groom\w+|exploit\w+|extort\w+|depicting|front\s+of|account\s+of"
    r"|recovery\s+of|rescue\s+of|(?:messages?|images?|photos?|pictures?|videos?|material)\s+to)"
    r"\s+(?:an?|the)\s+(?:approximately\s+)?$",
    re.I,
)


def _victim_range_role(text: str, s: int, e: int, left: str, extras: Dict) -> Optional[Tuple[str, float, Dict]]:
    """``victim_range`` when the span at this token is tied to victims, with both ends under 18."""
    found = sg.age_range_at(text, s, e)
    if not found:
        return None
    low, high, span_end = found
    extras["range"] = [low, high]
    if high > VICTIM_RANGE_MAX_AGE:
        return None  # "ages 12 thru 19" reaches adults: not a span of child victims, and never cut to 17
    ss, se = sg.sentence_at(text, s, e)
    tail = sg.normalize_surface(text[span_end : min(se, span_end + 80)])
    lead = sg.normalize_surface(text[max(ss, s - 120) : s])
    noun = _VICTIM_LEFT.search(lead[-90:]) or _VICTIM_ESTIMATED_LEFT.search(lead[-110:]) or _VICTIM_RIGHT.match(tail)
    if not noun:
        return None
    named_victims = bool(_VICTIM_NOUN_EXACT.search(noun.group(0)))
    if not named_victims and not sg.has_victimization_cue(text, s, e):
        return None  # "serves youth between the ages of 13 and 18" is a program, not this case
    if not named_victims and _MATERIAL_IN_SENTENCE.search(text[ss:s]) and not sg.shows_case_abuse(text, s, e):
        return None
    if _GROUP_SPAN_LEFT.search(sg.normalize_surface(text[ss:s])):
        return None
    return "victim_range", 0.8, extras


def _sting_within(text: str, s: int, e: int, chars: int = 800) -> bool:
    """A posing / undercover cue in the preceding stretch of this case, not a later one."""
    return bool(_STING_CUES.search(text[max(0, s - chars) : e]))


def _persona_role(text: str, s: int, e: int, verb: str) -> str:
    v = verb.lower()
    if v.startswith(("said", "told", "claim", "stated", "lied", "identif", "represent")):
        return "claimed"
    if v.startswith(("believ", "thought", "fict", "fake", "purport", "notional", "non", "imagin")):
        return "decoy"
    ss, se = sg.sentence_at(text, s, e)
    return "decoy" if _LE_CUES.search(text[ss:se]) else "claimed"


def age_role_lexical(text: str, s: int, e: int, shape: str, defendants: Set[str]) -> Tuple[str, float, Dict]:
    """Role for one age-shaped mention from lexical evidence attached to it."""
    cs, ce = sg.clause_at(text, s, e)
    left = sg.normalize_surface(text[max(cs, s - 120) : s])
    right = sg.normalize_surface(text[e : min(ce, e + 80)])
    extras: Dict = {"shape": shape}
    if _TIME_QUALIFIER_LEFT.search(left[-40:]):
        extras["time_qualifier"] = "then"

    if _STATUTORY_LEFT.search(left[-40:]) or _STATUTORY_RIGHT.match(right) or _AGE_OF_CONSENT_LEFT.search(left[-40:]):
        return "statutory_threshold", 0.9, extras
    persona = _PERSONA_LEFT.search(left[-80:])
    if persona:
        extras["persona_cue"] = persona.group("verb")
        return _persona_role(text, s, e, persona.group("verb")), 0.9, extras
    if _PERSONA_RIGHT.match(right):
        return "decoy", 0.85, extras
    if _BELIEVED_PARENT_LEFT.search(left[-90:]):
        extras["persona_cue"] = "believed_parent_of"
        return "decoy", 0.85, extras
    if _BELIEVED_CLAUSE_LEFT.search(left) and _STING_CUES.search(text[slice(*sg.sentence_at(text, s, e))]):
        extras["persona_cue"] = "believed+sting"
        return "decoy", 0.8, extras
    # "ages 4 thru 10" / "aged 6-9" / "4-6 years old" is one span, not one person per end.
    # Depicted material still excludes; it does not become a victim list.
    if sg.is_closed_age_range(text, s, e):
        if sg.is_depicted_material(text, s, e):
            return "depicted_in_material", 0.8, extras
        ranged = _victim_range_role(text, s, e, left, extras)
        if ranged:
            return ranged
        extras["weak"] = "age_range"
        return "unknown", 0.5, extras

    # Names: "Bryce Bock, 32," / "Shepherd, then 27 years-old" / "34-year-old Alvaro Rosas of Los Angeles"
    name = None
    after_name = right
    nm = _NAME_BEFORE_COMMA.search(left[-80:])
    if nm and shape in ("name_comma", "name_paren", "year_old", "age_word"):
        name = nm.group(1)
    else:
        am = _NAME_AFTER_YEAR_OLD.match(right)
        if am:
            name = am.group(1)
            after_name = right[am.end():]
    if name and _is_person_name(name):
        extras["entity"] = name.strip()
        if _VICTIM_ALIASES.search(name) or re.match(rf"^\s*,\s*(?:an?|the)\s+(?:{VICTIM_NOUNS})\b", right, re.I):
            return "victim", 0.8, extras
        if _VICTIM_PAREN_AGE.search(left[-90:]):
            return "victim", 0.8, extras
        if _CHARGED_PAREN_AGE.search(left[-120:]):
            return "perpetrator", 0.9, extras
        placed = rf"^\s*,?\s*(?:of|from)\s+[A-Z0-9]|^\s*,?\s*(?:was|were|is|has|had)\s+(?:\w+\s+)?(?:{_DEFENDANT_VERBS})\b"
        # "Smith, 32, of Phoenix" is on `right`. "34-year-old Alvaro Rosas of Los Angeles"
        # has the place after the name, not after the digits.
        if re.match(placed, right, re.I) or re.match(placed, after_name, re.I):
            return "perpetrator", 0.9, extras
        if _entity_is_defendant(name, defendants):
            return "perpetrator", 0.85, extras
        # "Police arrested 21-year-old [name] on …": the name is the object of the arrest (#17).
        if nm is None and _ARREST_OF_LEFT.search(left[-40:]):
            return "perpetrator", 0.85, extras
        return "unknown", 0.5, extras

    # "exchanged sexual photos and texts with a girl, 14, including a photo": the child he was
    # in contact with, not a child shown in the photos.
    if shape == "noun_comma" and _CONTACT_WITH_CHILD_LEFT.search(left[-60:]):
        return "victim", 0.8, extras
    if sg.is_depicted_material(text, s, e):
        return "depicted_in_material", 0.8, extras
    if sg.is_stated_preference(text, s, e):
        extras["weak"] = "stated_preference"
        return "unknown", 0.5, extras
    if _CRIME_OBJECT_LEFT.search(left[-60:]):
        # "assault of a 76-year-old woman" is an adult crime victim, not a CSEA child victim.
        if _ADULT_RIGHT.match(right):
            return "adult_crime_victim", 0.85, extras
        return "victim", 0.8, extras
    if _POTENTIAL_LEFT.search(left[-60:]):
        return "unknown", 0.5, extras  # children the defendant could reach are not established victims
    if _DISCOVERED_THE_LEFT.search(left[-60:]) or _SUSPECT_WAS_A_LEFT.search(left[-80:]):
        return "perpetrator", 0.85, extras
    if _ARRESTED_AGES_LEFT.search(left[-90:]) or (
        shape == "age_range_high" and _ARRESTED_AGES_HIGH_LEFT.search(left[-70:])
    ):
        return "perpetrator", 0.9, extras
    if _COURT_NATIONAL_RIGHT.search(right):
        return "perpetrator", 0.85, extras
    if re.search(r"\b(?:had|has)\s+an?\s+$", left[-24:], re.I) and _HAD_CHILD_RIGHT.match(right):
        return "victim", 0.8, extras
    if _VICTIM_RANGE_HIGH_LEFT.search(left[-40:]):
        return "victim", 0.85, extras
    if _ARREST_OF_LEFT.search(left[-40:]):
        return "perpetrator", 0.8, extras
    if _JUVENILE_DEFENDANT_RIGHT.match(right) or _JUVENILE_DEFENDANT_SENTENCE.match(
        sg.normalize_surface(text[e : sg.sentence_at(text, s, e)[1]])[:260]
    ):
        return "perpetrator", 0.85, extras
    if _ADULT_RIGHT.match(right):
        extras["entity"] = _ADULT_RIGHT.match(right).group(0).strip(" -,")
        return "perpetrator", 0.8, extras
    if _VICTIM_RIGHT.match(right):
        noun = _VICTIM_RIGHT.match(right).group(0).strip(" -,")
        extras["entity"] = noun
        # "his ex-girlfriend's 11-year-old sisters": a child noun alone is identity, not a role.
        if not _VICTIM_NOUN_EXACT.search(noun) and not sg.has_victimization_cue(text, s, e):
            extras["weak"] = "noun_without_victimization_cue"
            return "victim", 0.6, extras
        return "victim", 0.8, extras
    if _VICTIM_LEFT.search(left[-80:]):
        if _BETWEEN_AGES_LEFT.search(left[-60:]):
            ranged = None if sg.is_depicted_material(text, s, e) else _victim_range_role(text, s, e, left, extras)
            if ranged:
                return ranged
            extras["weak"] = "age_range"
            return "unknown", 0.5, extras
        if not _VICTIM_NOUN_EXACT.search(left[-80:]) and not sg.has_victimization_cue(text, s, e):
            extras["weak"] = "noun_without_victimization_cue"
            return "victim", 0.6, extras
        return "victim", 0.8, extras
    if _FEMALE_MALE_RIGHT.match(right):
        # "tried to engage with a 13-year-old female": a child in this case when the sentence shows
        # victimization (#17). A bare "N-year-old female" stays weak and needs a second family.
        if (
            (sg.parse_number(text[s:e]) or 99) <= VICTIM_RANGE_MAX_AGE
            and sg.has_victimization_cue(text, s, e)
            and (_ACTED_ON_LEFT.search(left[-45:]) or sg.shows_case_abuse(text, s, e))
        ):
            return "victim", 0.8, extras
        extras["weak"] = "bare_female_male"
        return "victim", 0.6, extras
    if _ANAPHOR_LEFT.search(left[-12:]) and _ANAPHOR_RIGHT.match(right):
        ss, se = sg.sentence_at(text, s, e)
        if _DEFENDANT_CUE.search(text[ss:se]):
            extras["entity"] = "anaphor"
            return "perpetrator", 0.75, extras
    if _DESCRIBED_CHILD_AGE.search(left[-100:]) and _sting_within(text, s, e):
        extras["persona_cue"] = "described_child"
        return "decoy", 0.85, extras
    return "unknown", 0.5, extras


def age_assertions(text: str) -> List[Dict]:
    defendants = defendant_surnames(text)
    out = []
    for s, e, age, shape in age_mentions(text):
        role, conf, extras = age_role_lexical(text, s, e, shape, defendants)
        out.append(_raw("age", age, role, s, e, conf, pattern="age_lexical", **extras))
    return out


# Victim-age gate v2 reasons → roles. Gate runs as a validator on age-shaped mentions only.
_GATE_ROLE = {
    "statutory_threshold": "statutory_threshold",
    "statute_subsection": "statutory_threshold",
    "decoy_he_was_N": "decoy",
    "year_old_man_woman": "perpetrator",
    "defendant_comma_was_arrested": "perpetrator",
    "defendant_comma_charge_context": "perpetrator",
    "defendant_comma_headline_teen": "perpetrator",
    "perp_comma_verb_pattern": "perpetrator",
    "files_images_quantity": "not_age",
    "digit_of_larger_number": "not_age",
    "N_counts": "not_age",
    "count_prefix": "not_age",
    "ip_address_block": "not_age",
    "sentencing_years_to_life": "not_age",
}


def victim_gate_assertions(text: str, mentions: Iterable[Tuple[int, int, int, str]], gate_mod) -> List[Dict]:
    """
    Per-mention rejections from victim_age_gate.evaluate_age_slot_v2 (no value thresholds).

    The gate is a validator: its hard rejects (statutory, decoy, defendant patterns,
    quantities) become role assertions. Its KEEP signal ("victim word nearby") was
    built to filter threshold-bucketed victims and also fires on decoy personas
    ("posing as a 13-year-old girl"), so it never creates a victim role here.
    """
    out = []
    by_value: Dict[int, Dict] = {}
    for s, e, age, _shape in mentions:
        if not text[s:e].isdigit():
            continue  # gate v2 only reads digit spans
        if age not in by_value:
            by_value[age] = gate_mod.evaluate_age_slot_v2(text, age)
        detail = next((d for d in by_value[age]["spans"] if d["start"] == s), None)
        if detail is None:
            continue
        hard = [r for r in detail["reject"] if r in gate_mod._HARD_REJECT]
        role = next((_GATE_ROLE[r] for r in hard if r in _GATE_ROLE), None)
        if role == "perpetrator" and sg.is_closed_age_range(text, s, e):
            continue  # "aged 25-30" is a span; the gate's defendant patterns must not finalize an end
        if role:
            out.append(_raw("age", age, role, s, e, 0.8, method="victim_age_gate",
                            version=GATE_VERSION, gate_reason=hard[0]))
    return out


# ---------------------------------------------------------------------------
# Sentences, custody
# ---------------------------------------------------------------------------

_CUSTODY_RE = re.compile(
    r"\b(?:held|remains?|remained|detained|booked|lodged|incarcerated|jailed|remanded)\s+(?:\w+\s+){0,2}?"
    r"(?:in|into|at|to)\s+(?:the\s+)?(?:[\w'’\-.]+\s+){0,6}?"
    r"(?:custody|jail|correctional\s+(?:facility|center)|detention\s+(?:center|facility)|prison)\b"
    r"|\bheld\s+without\s+(?:bond|bail)\b|\bremains?\s+in\s+custody\b|\bin\s+custody\s+pending\b",
    re.IGNORECASE,
)


def _sentence_display(text: str, s: int, e: int) -> str:
    return re.sub(r"\s+", " ", sg.normalize_surface(text[s:e])).strip()


def sentence_assertions(text: str) -> List[Dict]:
    """Duration / amount / life mentions. The gate assigns the clause kind."""
    surf = sg.normalize_surface(text)
    out: List[Dict] = []
    covered: List[Tuple[int, int]] = []
    # "10-to-life" names no unit, so it counts only where the clause says what it is.
    open_ended = [
        m.span() for m in sg.OPEN_LIFE_RE.finditer(surf) if m.group("unit") or sg.sentence_kind(text, *m.span()) != "unknown"
    ]
    candidates = [(s, e, "open_life") for s, e in open_ended]
    candidates += [
        (m.start(), m.end(), "duration") for m in sg.DURATION_RE.finditer(surf)
        if not any(m.start() < e and m.end() > s for s, e in open_ended)
    ]
    candidates += [(m.start(), m.end(), "amount") for m in sg.MONEY_RE.finditer(surf)]
    # "sentenced to 25 years to life" is also a life match, and it starts earlier. The term with its number wins.
    candidates += [
        (m.start(), m.end(), "life") for m in sg.LIFE_RE.finditer(surf)
        if not any(m.start() < e and m.end() > s for s, e in open_ended)
    ]
    for s, e, kind in sorted(candidates):
        if any(s < ce and e > cs for cs, ce in covered):
            continue
        if _pp._sentence_match_is_url_junk(text, s, e):
            continue
        phrase = _sentence_display(text, s, e)
        # 2.x anchor rule: bare durations need sentencing / prison language nearby.
        if kind == "duration" and _pp._sentence_duration_requires_anchor(phrase) and not (
            _pp._sentence_match_in_sentencing_clause(text, s, e) or sg._EXPOSURE_CUES.search(text[slice(*sg.clause_at(text, s, e))])
        ):
            continue
        covered.append((s, e))
        out.append(_raw("sentence", phrase, None, s, e, 0.8, pattern=kind))
    for m in _CUSTODY_RE.finditer(text):
        out.append(_raw("sentence", _sentence_display(text, m.start(), m.end()), "custody",
                        m.start(), m.end(), 0.8, pattern="custody"))
    return out


# ---------------------------------------------------------------------------
# CyberTip scope (investigation_type)
# ---------------------------------------------------------------------------

_TIP_TOKEN_RE = re.compile(
    _pp._CYBERTIP_PATTERN + r"|Cyber\s*Tips?|cybertips?"
    # A tip named without the word (#71): "a tip from the National Center for Missing …",
    # "a report from … (NCMEC)". "by NCMEC" is left out: it introduces NCMEC statistics.
    r"|\b(?:tips?|reports?|leads?|referrals?)\s+(?:\w+\s+){0,3}?(?:from|through|via)\s+(?:the\s+)?"
    r"(?:NCMEC\b|National\s+Center\s+for\s+Missing)",
    re.IGNORECASE,
)
_TIP_BOILERPLATE = re.compile(
    r"\b(?:can|may|should)\s+be\s+(?:made|reported|submitted)|\breport(?:s|ed)?\s+(?:it\s+)?(?:to|at|online)\b[^.]{0,60}"
    r"(?:cybertip|missingkids)|1-800|\bmissingkids\.org\b|\bonline\s+reports\s+of\b|\bsteadily\s+increased\b"
    r"|\breceives?\s+(?:thousands\s+of\s+)?CyberTips\b|\bhas\s+received\s+more\s+than\b|\b\d{1,3}(?:,\d{3})+\s+(?:cyber\s*tips?|tips|leads|reports)\b|\b(?:hundreds|thousands)\s+of\s+(?:cyber\s*)?tips\b"
    r"|\bmore\s+than\s+[\d,]+\s+(?:cyber\s*tips?|reports)\b|\bnation'?s\s+centralized\b|\bthe\s+public\b|\bincreased\s+by\b|\bin\s+20\d\d,\s+(?:the\s+)?(?:task\s+force|ICAC|NCMEC|reports)\b"
    r"|\b(?:file|submit|make|report)\s+a\s+cyber\s*tip|\breceives?\s+(?:thousands\s+of\s+|hundreds\s+of\s+)?(?:online\s+)?cyber\s*tip"
    r"|\bclearing\s*house\b|\bcan\s+be\s+reported\b|\bif\s+you\s+have\s+(?:a\s+|any\s+)?(?:tip|information)\b|\bplease\s+(?:submit|report|contact)\b",
    re.IGNORECASE,
)
_TIP_CASE_ACTION = re.compile(
    r"\breceiv(?:ed|ing)\b|\b(?:was|were)\s+(?:generated|submitted|sent|made|forwarded|referred|filed|reported)\b|\bsubmitted\s+by\b"
    r"|\bgenerated\s+by\b|\bfrom\s+(?:the\s+)?(?:NCMEC|National\s+Center|Facebook|Google|Snapchat|Kik|Instagram|Microsoft|Dropbox"
    r"|Discord|Twitter|Yahoo|Tumblr|TikTok|Meta|Verizon|Apple|Synchronoss|Imgur|Reddit|Omegle|a\s+social\s+media|an?\s+online|an?\s+electronic)\b"
    r"|\bregarding\b|\brelated\s+to\b|\binvolving\b|\bassociated\s+with\b|\bin\s+connection\s+with\b"
    r"|\b(?:led|leads)\s+(?:to|them|investigators|law\s+enforcement|detectives|officers|authorities|police)\b"
    r"|\bprompted\b|\binitiated\b|\bbegan\b|\bstarted\b|\bafter\s+(?:a|an|the)\b|\breported\s+(?:that|to\s+NCMEC)\b"
    r"|\bthrough\s+(?:a|an|the|multiple|several)?\s*cyber\s*tip|\bcame\s+to\s+the\s+attention\b|\bstemm(?:ed|ing)\s+from\b"
    r"|\bbased\s+(?:on|upon)\b|\bresulted?\s+from\b|\bin\s+regards?\s+to\b|\bfrom\s+(?:a|an|the)\s+cyber\s*tip"
    # Verbs the list missed (#71): "followed up on a CyberTip", "following a … cyber tip",
    # "launched over a cyber tip", "sent a cyber tip to", "as a result of a cyber tip",
    # "stem from a … CyberTip", "acting on a tip", "in response to a CyberTip".
    r"|\bfollow(?:ed|ing)?\s+up\s+on\b|\bfollowing\s+(?:a|an|the|two|several|multiple)\b"
    r"|\bover\s+(?:a|an)\s+(?:\w+\s+){0,2}?cyber\s*tip|\bas\s+a\s+result\s+of\b|\bstems?\s+from\b"
    r"|\bacting\s+on\b|\bsent\s+(?:a|an|the)\s+(?:\w+\s+){0,2}?cyber\s*tip|\bleads?\s+to\b"
    r"|\blaunched\b|\btriggered\b|\bin\s+response\s+to\b|\bupon\s+receipt\b",
    re.IGNORECASE,
)


def cybertip_assertions(text: str) -> List[Dict]:
    out = []
    for m in _TIP_TOKEN_RE.finditer(text):
        ss, se = sg.sentence_at(text, m.start(), m.end())
        sentence = text[ss:se]
        if _TIP_BOILERPLATE.search(sentence):
            role, conf = "boilerplate", 0.8
        elif _TIP_CASE_ACTION.search(sentence):
            role, conf = "case_action", 0.85
        else:
            role, conf = "unscoped", 0.5
        out.append(_raw("investigation_type", "cybertip", role, m.start(), m.end(), conf, pattern="cybertip_scope"))
    return out


# ---------------------------------------------------------------------------
# CyberTip reporter (#20): who sent the tip, when the release says so
# ---------------------------------------------------------------------------

# Electronic service providers as releases name them: (value, pattern). The value is
# the name CaseLinker stores; the mapper links it to a platform node when one exists.
_ESPS: Tuple[Tuple[str, str], ...] = (
    ("Google", r"Google(?:,?\s+(?:Inc|LLC)\.?)?"),
    ("YouTube", r"YouTube"),
    ("Kik", r"Kik(?:\s+Interactive|\s+Messenger)?"),
    ("Snapchat", r"Snap(?:chat|\s+Inc\.?)"),
    ("Facebook", r"Facebook(?:\s*/\s*Meta(?:\s+Platforms)?(?:,?\s+Inc\.?)?)?"),
    ("Meta", r"Meta(?:\s+Platforms)?(?:,?\s+Inc\.?)?"),
    ("Instagram", r"Instagram"),
    ("WhatsApp", r"WhatsApp"),
    ("Microsoft", r"Microsoft(?:\s+Corporation)?"),
    ("Skype", r"Skype"),
    ("OneDrive", r"OneDrive"),
    ("Dropbox", r"Dropbox"),
    ("Discord", r"Discord"),
    ("Twitter / X", r"Twitter|X\s+Corp\.?"),
    ("Yahoo", r"Yahoo!?"),
    ("AOL", r"AOL|America\s+Online"),
    ("Tumblr", r"Tumblr"),
    ("Reddit", r"Reddit"),
    ("TikTok", r"TikTok|ByteDance"),
    ("iCloud", r"iCloud"),
    ("Apple", r"Apple(?:,?\s+Inc\.?)?"),
    ("Synchronoss", r"Synchronoss(?:\s+Technologies)?"),
    ("Verizon", r"Verizon"),
    ("Comcast", r"Comcast"),
    ("MeetMe", r"MeetMe"),
    ("Imgur", r"Imgur"),
    ("Roblox", r"Roblox"),
    ("Omegle", r"Omegle"),
    ("Telegram", r"Telegram"),
    ("Twitch", r"Twitch"),
    ("Grindr", r"Grindr"),
    ("Yubo", r"Yubo"),
    ("Mega.nz", r"MEGA(?:\.nz)?"),
    ("MediaFire", r"MediaFire"),
    ("Pinterest", r"Pinterest"),
    ("Amazon", r"Amazon(?:\.com)?"),
    ("Zoom", r"Zoom\s+Video"),
    ("Tagged", r"Tagged(?:,?\s+Inc\.?)"),
)
_ESP_RE = "(?:" + "|".join(f"(?P<esp{i}>{p})" for i, (_, p) in enumerate(_ESPS)) + ")"
_REPORT_VERB = r"(?:submitted|filed|sent|made|generated|reported|flagged|forwarded|provided|created)"
_ARTICLE = (
    r"(?:(?:the|a|an)\s+)?(?:(?:social\s+media|messaging|instant\s+messaging|cloud\s+storage|electronic\s+service|online|video|chat)\s+)?"
    r"(?:app(?:lication)?|platform|company|provider|service|site)?\s*(?:\(ESP\)\s*)?,?\s*"
)
# "{ESP} submitted a CyberTip", "Kik, a messaging app, reported … to NCMEC"
_ESP_SUBJECT = re.compile(
    rf"(?<![\w-]){_ESP_RE}\b(?:,[^,.]{{0,60}},)?\s+(?:had\s+|has\s+|later\s+)?(?:{_REPORT_VERB}\b[^.]{{0,80}}?"
    r"(?:cyber\s*tip|tip(?:line)?\b|report|NCMEC|National\s+Center)|reported\s+(?:that|to)\b"
    # "Google had reported a user had uploaded …" (#71, ncmec_2023_408)
    r"|reported\s+(?:a|an|the)\s+(?:\w+\s+)?(?:user|account|subscriber|customer)s?\b)",
    re.IGNORECASE,
)
# "a CyberTip sent by Microsoft", "CyberTips from Google", "CyberTipline reports from the app Kik"
_ESP_AFTER_TIP = re.compile(
    rf"(?:cyber\s*tip(?:line)?s?|tips?|reports?)(?:\s+reports?)?(?:\s+\w+){{0,4}}?\s+"
    rf"(?:from|by|sent\s+by|submitted\s+by|made\s+by|generated\s+by|filed\s+by|via)\s+{_ARTICLE}{_ESP_RE}\b",
    re.IGNORECASE,
)
# "NCMEC received [a CyberTip] from Google", "that NCMEC received from Google"
_ESP_TO_NCMEC = re.compile(
    rf"(?:NCMEC|National\s+Center\s+for\s+Missing\s+(?:and|&)\s+Exploited\s+Children)\b[^.]{{0,40}}?"
    rf"\breceived\b[^.]{{0,60}}?\bfrom\s+{_ARTICLE}{_ESP_RE}\b",
    re.IGNORECASE,
)
# Next sentence: "AOL had discovered an e-mail …", "Google detected the upload"
_ESP_DISCOVERED = re.compile(
    rf"^\W*{_ESP_RE}\b\s+(?:had\s+|has\s+)?(?:discovered|detected|identified|flagged|located|found|observed|notified)\b",
    re.IGNORECASE,
)
# The ESP named only as where content sat: "uploaded to a Facebook account" (not a reporter).
_CONTENT_PLACE_AFTER = re.compile(r"^\s*(?:accounts?|users?|profiles?|usernames?|messages?|chats?|servers?|groups?)\b", re.IGNORECASE)

_CATEGORY_BODY = (
    r"(?:online\s+)?social\s+media(?:\s+and\s+messaging)?\s+(?:platforms?|compan(?:y|ies)|app(?:lication)?s?|sites?|providers?)"
    r"|(?:instant\s+)?messaging\s+(?:apps?|applications?|platforms?|services?)"
    r"|cloud\s+storage\s+(?:providers?|services?|compan(?:y|ies))"
    r"|electronic\s+service\s+providers?|internet\s+service\s+providers?"
    r"|file[- ]sharing\s+(?:services?|sites?|platforms?)|online\s+platforms?|video\s+(?:sharing\s+)?platforms?"
)
_CATEGORY_RE = re.compile(
    rf"\b(?:an?|the|multiple|several|two|three|various)\s+(?P<cat>{_CATEGORY_BODY})\b", re.IGNORECASE
)
# A category is the reporter only as the source of the tip ("a CyberTip from a social media
# platform", "reported to NCMEC by a cloud storage provider") or the subject of a reporting
# verb. "Account information from the ESP" is a subpoena return, not a report.
_CATEGORY_SOURCE = re.compile(
    rf"(?:cyber\s*tip\w*|tips?|reports?|CTRs?)\b[^.]{{0,60}}?\b(?:from|by)\s+$|\b{_REPORT_VERB}\s+(?:by|from)\s+$"
    r"|\breported\s+to\b[^.]{0,110}?\bby\s+$",
    re.IGNORECASE,
)
_CATEGORY_VERB_AFTER = re.compile(
    rf"\s*(?:,[^,.]{{0,40}},\s*)?(?:had\s+|has\s+)?(?:{_REPORT_VERB}|notified|alerted)\b", re.IGNORECASE
)
_CONTENT_GAP = re.compile(
    r"upload|download|shar|post|distribut|transferr|obtain|informat|gather|identif|subpoena|stor|discover", re.IGNORECASE
)
_INCLUDING = re.compile(r"^[^.]{0,20}?\bincluding\b(?P<list>[^.]*)", re.IGNORECASE)
_PUBLIC_RE = re.compile(
    r"\b(?:a|an|the\s+(?:child|victim)'?s?)\s+(?:concerned\s+)?"
    r"(?P<who>citizen|parent|mother|father|relative|family\s+member|member\s+of\s+the\s+public|witness|neighbor|teacher|tipster)\b"
    rf"[^.]{{0,40}}\b(?:submitted|made|filed|reported)\b[^.]{{0,40}}cyber\s*tip",
    re.IGNORECASE,
)


def _category_slug(text: str) -> str:
    t = re.sub(r"\s+", " ", text.lower())
    for key, slug in (("social media", "social_media"), ("messaging", "messaging_app"),
                      ("cloud storage", "cloud_storage"), ("internet service", "internet_service_provider"),
                      ("electronic service", "electronic_service_provider"), ("file", "file_sharing"),
                      ("video", "video_platform"), ("online platform", "online_platform")):
        if key in t:
            return slug
    return "electronic_service_provider"


def _esp_hits(m: re.Match) -> Tuple[str, int, int]:
    for i, (value, _) in enumerate(_ESPS):
        if m.group(f"esp{i}"):
            return value, m.start(f"esp{i}"), m.end(f"esp{i}")
    raise ValueError("no ESP group matched")


def reporter_span_supports(span: str, role, value) -> bool:
    """The span gate for ``cybertip_reporter``: the span is exactly the ESP, category or person named."""
    span = span.strip()
    if role == "named_esp":
        m = re.fullmatch(_ESP_RE, span, re.IGNORECASE)
        return bool(m) and _esp_hits(m)[0] == value
    if role == "category":
        return bool(re.fullmatch(_CATEGORY_BODY, span, re.IGNORECASE)) and _category_slug(span) == value
    if role == "public":
        return value == "public" and bool(span)
    return False


def cybertip_reporter_assertions(text: str) -> List[Dict]:
    """Who sent a case-scoped CyberTip, read from the tip sentence and the one after it.

    NCMEC receives every CyberTip, so NCMEC, ICAC and the agencies that relay a
    tip are never the reporter. An ESP named only as where the content was
    ("uploaded to a Snapchat account") is not one either. Roles: ``named_esp``
    (value = the ESP), ``category`` (value = the kind of provider), ``public``.
    No assertion means the release does not say who reported.
    """
    out: List[Dict] = []
    seen: Set[Tuple[int, int]] = set()
    spans = sg.sentence_spans(text)
    for m in _TIP_TOKEN_RE.finditer(text):
        ss, se = sg.sentence_at(text, m.start(), m.end())
        sentence = text[ss:se]
        if _TIP_BOILERPLATE.search(sentence) or not _TIP_CASE_ACTION.search(sentence):
            continue
        following = next(((s, e) for s, e in spans if s >= se), None)
        named_patterns = (_ESP_SUBJECT, _ESP_AFTER_TIP, _ESP_TO_NCMEC)
        windows = [(ss, sentence, named_patterns)]
        if following:
            windows.append((following[0], text[following[0]:following[1]], named_patterns + (_ESP_DISCOVERED,)))
        named = False
        for base, chunk, patterns in windows:
            for pat in patterns:
                for hit in pat.finditer(chunk):
                    value, s, e = _esp_hits(hit)
                    if _CONTENT_PLACE_AFTER.match(chunk[e:]):
                        continue
                    key = (base + s, base + e)
                    if key in seen:
                        continue
                    seen.add(key)
                    named = True
                    out.append(_raw("cybertip_reporter", value, "named_esp", base + s, base + e, 0.9,
                                    pattern="cybertip_reporter"))
        if named:
            continue
        for base, chunk, _patterns in windows:
            for hit in _CATEGORY_RE.finditer(chunk):
                before, after = chunk[max(0, hit.start() - 140):hit.start()], chunk[hit.end():]
                source = _CATEGORY_SOURCE.search(before)
                if source and _CONTENT_GAP.search(source.group(0)):
                    source = None
                if not (source or _CATEGORY_VERB_AFTER.match(after)):
                    continue
                appositive = re.match(rf"\s*,\s*{_ESP_RE}\b", after, re.IGNORECASE)
                if appositive:
                    value, s, e = _esp_hits(appositive)
                    out.append(_raw("cybertip_reporter", value, "named_esp", base + hit.end() + s,
                                    base + hit.end() + e, 0.9, pattern="cybertip_reporter"))
                    continue
                listed = _INCLUDING.match(after)
                if listed:
                    offset = base + hit.end() + listed.start("list")
                    names = [(m, *_esp_hits(m)) for m in re.finditer(_ESP_RE, listed.group("list"), re.IGNORECASE)]
                    for _m, value, s, e in names:
                        out.append(_raw("cybertip_reporter", value, "named_esp", offset + s, offset + e, 0.85,
                                        pattern="cybertip_reporter_list"))
                    if names:
                        continue
                key = (base + hit.start("cat"), base + hit.end("cat"))
                if key not in seen:
                    seen.add(key)
                    out.append(_raw("cybertip_reporter", _category_slug(hit.group("cat")), "category",
                                    key[0], key[1], 0.7, pattern="cybertip_reporter"))
        for hit in _PUBLIC_RE.finditer(sentence):
            key = (ss + hit.start("who"), ss + hit.end("who"))
            if key not in seen:
                seen.add(key)
                out.append(_raw("cybertip_reporter", "public", "public", key[0], key[1], 0.7,
                                pattern="cybertip_reporter"))
    return out


# ---------------------------------------------------------------------------
# Prior history (#64): an earlier conviction, registration or supervision, per defendant
# ---------------------------------------------------------------------------

import caselinker.processing.pattern.ai_extraction_patterns as _ai

PRIOR_KINDS = ("prior_conviction", "registered_offender", "on_supervision")
_SEX_OFFENSE_RE = re.compile(
    r"\b(?:sex\w*|child\w*|minors?|porn\w*|CSAM|abuse\s+material|indecen\w*|molest\w*|rape|lewd\w*"
    r"|obscen\w*|entic\w*|exploitation)\b", re.IGNORECASE)
_COUNT_BEFORE_RE = re.compile(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\s+(?:\w+\s+)?$",
                              re.IGNORECASE)
_WORD_COUNT = {w: i for i, w in enumerate(
    ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"))}
_YEAR_RE = re.compile(r"\b((?:19|20)\d\d)\b")
_CLAUSE_CUT_RE = re.compile(r",\s+(?!\d)|;")
_PRIOR_SPAN_RES = (
    _ai.REGISTERED_SEX_OFFENDER_RE, _ai.PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE, _ai.PRIOR_STATUS_RE,
    _ai.PRIOR_SUPERVISION_RE, _ai.PRIOR_CONVICTION_WORDING_RE, _ai.DATED_CONVICTION_RE,
)


def prior_span_supports(span: str) -> bool:
    """The span gate for ``prior_history``: the span is exactly one prior-history phrase."""
    span = (span or "").strip()
    return any(rx.fullmatch(span) for rx in _PRIOR_SPAN_RES)


def _prior_matches(text: str, batch_year) -> List[Tuple[int, int, str, str]]:
    """(start, end, kind, why_not) per phrase, longest first where two overlap.

    ``why_not`` is empty for a record and names the reason otherwise: the words before
    negate it, make it hypothetical or make it this case's own conviction, or a dated
    conviction is not two years before the release.
    """
    found: List[Tuple[int, int, str, str]] = []
    for rx, kind in ((_ai.REGISTERED_SEX_OFFENDER_RE, "registered_offender"),
                     (_ai.PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE, "prior_conviction"),
                     (_ai.PRIOR_STATUS_RE, None),
                     (_ai.PRIOR_SUPERVISION_RE, "on_supervision"),
                     (_ai.PRIOR_CONVICTION_WORDING_RE, "prior_conviction")):
        for m in rx.finditer(text):
            k = kind or ("registered_offender" if "register" in m.group(0).lower() else "prior_conviction")
            why = _ai.prior_match_excluded(text, m.start())
            found.append((m.start(), m.end(), k, why))
    for m in _ai.DATED_CONVICTION_RE.finditer(text):
        year = int(m.group(1))
        if not batch_year:
            continue
        found.append((m.start(), m.end(), "prior_conviction", "" if year <= int(batch_year) - 2 else "this_case_year"))
    found.sort(key=lambda f: (f[0], -(f[1] - f[0])))
    kept: List[Tuple[int, int, str, str]] = []
    for f in found:
        if not any(f[0] < k[1] and k[0] < f[1] for k in kept):
            kept.append(f)
    return kept


def _defendant_near(text: str, start: int, end: int, persons) -> str:
    """The person named in the same sentence, closest to the phrase (before it first)."""
    ss, se = sg.sentence_at(text, start, end)
    near = [(ps, pe, name) for ps, pe, name in (tuple(p[:3]) for p in persons or [] if len(p) >= 3)
            if ss <= ps and pe <= se and name]
    if not near:
        return ""
    before = [p for p in near if p[1] <= start]
    pick = max(before, key=lambda p: p[1]) if before else min(near, key=lambda p: p[0])
    return str(pick[2]).strip()


def prior_history_assertions(text: str, batch_year=None, persons=None) -> List[Dict]:
    """One assertion per prior-history phrase (#64). Role is the kind, or ``not_prior``.

    Kinds: ``prior_conviction`` (an earlier conviction, "convicted felon", a dated one),
    ``registered_offender`` (registered sex offender, failure to register) and
    ``on_supervision`` (on parole, probation or supervised release at the time). Extras
    hold what the phrase states and nothing else: a count ("two prior convictions"), a
    year, whether the clause names a sex offense, and the defendant the sentence names
    (pseudonymised to a per-case token before storage).
    """
    from caselinker.processing.pattern.temporal_tags import latest_year_named

    batch_year = batch_year or latest_year_named(text)
    out: List[Dict] = []
    for s, e, kind, why in _prior_matches(text, batch_year):
        ss, se = sg.sentence_at(text, s, e)
        clause = text[s: min(se, e + 120)]
        count = None
        c = _COUNT_BEFORE_RE.search(text[max(ss, s - 20): s] + text[s:e].split()[0] + " ")
        if c and kind == "prior_conviction" and re.search(r"convictions\b", text[s:e], re.IGNORECASE):
            raw = c.group(1).lower()
            count = int(raw) if raw.isdigit() else _WORD_COUNT.get(raw)
        year = None
        dated = _ai.DATED_CONVICTION_RE.fullmatch(text[s:e])
        if dated:
            year = int(dated.group(1))
        else:
            # The year in this clause only: stop at a comma that does not sit inside a date
            # ("pleaded guilty on Aug. 29, 2023" is another event). A registered offender's year
            # counts only when its clause names a conviction ("from a 2013 conviction"), since
            # "a registered sex offender in October of 2019, when he began …" dates this case.
            after = text[e: min(se, e + 80)]
            cut = _CLAUSE_CUT_RE.search(after)
            after = after[: cut.start()] if cut else after
            y = _YEAR_RE.search(after) or _YEAR_RE.search(text[max(ss, s - 30): s])
            if y and kind == "registered_offender" and not re.search(r"convict", after, re.IGNORECASE):
                y = None
            if y and batch_year and int(y.group(1)) <= int(batch_year) - 1:
                year = int(y.group(1))
        sex = kind == "registered_offender" or bool(_SEX_OFFENSE_RE.search(clause))
        out.append(_raw("prior_history", "not_prior" if why else kind, "not_prior" if why else kind, s, e, 0.85,
                        pattern="prior_history", kind=kind, why_not=why or None, count=count, year=year,
                        sex_offense=sex, defendant_entity=_defendant_near(text, s, e, persons) or None))
    return out


# ---------------------------------------------------------------------------
# Legal context: statutes, federal districts, named operations
# ---------------------------------------------------------------------------
# Things two cases can share as one node: the U.S. Code section a release cites,
# the federal judicial district that prosecuted it, and a named enforcement
# operation it was part of. Each value is canonical, read from one span.

_USC_RE = re.compile(
    r"\b(?P<title>18|21|34|47)\s*U\.?\s?S\.?\s?C\.?\s*(?:A\.?\s*)?(?:§§?|Sections?|Sec\.)?\s*(?P<sec>\d{3,5}[A-Z]?)"
    r"|\bTitle\s+(?P<title2>18|21|34|47),?\s+United\s+States\s+Code,?\s+Sections?\s+(?P<sec2>\d{3,5}[A-Z]?)",
)

# The 94 U.S. district courts (28 U.S.C. §§ 81–131), by state: the divisions a
# state has, or () for a single district.
_FEDERAL_DISTRICTS: Dict[str, Tuple[str, ...]] = {
    "Alabama": ("Northern", "Middle", "Southern"), "Alaska": (), "Arizona": (),
    "Arkansas": ("Eastern", "Western"), "California": ("Northern", "Eastern", "Central", "Southern"),
    "Colorado": (), "Connecticut": (), "Delaware": (), "Columbia": (),
    "Florida": ("Northern", "Middle", "Southern"), "Georgia": ("Northern", "Middle", "Southern"),
    "Hawaii": (), "Idaho": (), "Illinois": ("Northern", "Central", "Southern"),
    "Indiana": ("Northern", "Southern"), "Iowa": ("Northern", "Southern"), "Kansas": (),
    "Kentucky": ("Eastern", "Western"), "Louisiana": ("Eastern", "Middle", "Western"),
    "Maine": (), "Maryland": (), "Massachusetts": (), "Michigan": ("Eastern", "Western"),
    "Minnesota": (), "Mississippi": ("Northern", "Southern"), "Missouri": ("Eastern", "Western"),
    "Montana": (), "Nebraska": (), "Nevada": (), "New Hampshire": (), "New Jersey": (),
    "New Mexico": (), "New York": ("Northern", "Southern", "Eastern", "Western"),
    "North Carolina": ("Eastern", "Middle", "Western"), "North Dakota": (),
    "Ohio": ("Northern", "Southern"), "Oklahoma": ("Northern", "Eastern", "Western"), "Oregon": (),
    "Pennsylvania": ("Eastern", "Middle", "Western"), "Puerto Rico": (), "Rhode Island": (),
    "South Carolina": (), "South Dakota": (), "Tennessee": ("Eastern", "Middle", "Western"),
    "Texas": ("Northern", "Southern", "Eastern", "Western"), "Utah": (), "Vermont": (),
    "Virginia": ("Eastern", "Western"), "Washington": ("Eastern", "Western"),
    "West Virginia": ("Northern", "Southern"), "Wisconsin": ("Eastern", "Western"), "Wyoming": (),
    "Guam": (), "the Northern Mariana Islands": (), "the Virgin Islands": (),
}
_DISTRICT_STATES = sorted(_FEDERAL_DISTRICTS, key=len, reverse=True)
_DISTRICT_RE = re.compile(
    r"\b(?:(?P<div>Northern|Southern|Eastern|Western|Middle|Central)\s+)?District\s+of\s+(?P<state>"
    + "|".join(re.escape(s) for s in _DISTRICT_STATES) + r")\b(?![ \t]+(?:Court\s+of\s+Appeals|Circuit))"
)
# A district names the prosecuting court or office only in a prosecution sentence.
_DISTRICT_CUE = re.compile(
    r"Attorney|Court|Judge|Magistrate|grand\s+jury|prosecut|sentenced|pleaded|pled|charged|indicted|"
    r"convicted|USAO|federal\s+(?:case|charges?)",
    re.IGNORECASE,
)

# Named operations that two or more releases name, each read from its context
# in the corpus. Person names, single generic words and headline fragments
# ("Operation Results in …") are left out, as are names that different
# releases give to different operations (Angel, Clean Sweep, Spring Cleaning).
# Numbered iterations ("Broken Heart IV", "Keiki Shield 18") are the same
# operation; a longer name ("Angel Guard") is not.
NAMED_OPERATIONS: Tuple[str, ...] = (
    "Glass House", "Predator Alert", "Predator", "Safety Net", "Watchdog", "Safeguard", "Statewide",
    "Restore Justice", "Koala", "Take Back America", "Emissary", "Joint Hammer", "Uiraçu", "Nest Egg",
    "Broken Heart", "Janus", "Relentless Justice", "Stovewood", "Open House",
    "Screen Capture", "Sneaky Peach", "Guardians of the Hope", "Voice of Childhood", "Home Alone",
    "Ever Vigilant", "Protecting Tomorrow", "Someone Like Me", "Boo Dat", "Cross Country", "Safe Screen",
    "Keiki Shield", "Argos", "Blue Lace", "Next Door", "Kick Boxer", "Safe Summer", "Winter Guardian",
    "Creeper Ban", "Somnus", "Aeges", "Cyber Trace", "Cassiel", "Innocence Lost", "Grayskull",
    "Boogeyman", "Southern Impact", "Safe Online Summer", "Access Denied",
    "Online Guardian", "Northern Lights", "NO Saints and Sinners", "North Star", "Overwatch",
)
_OPERATION_RE = re.compile(
    r"\bOperation\s+[\"“'‘]?(?P<name>"
    + "|".join(re.escape(n) for n in sorted(NAMED_OPERATIONS, key=len, reverse=True))
    + r")(?![\w'’-])(?!\s+(?!(?:In|Targets|Leads|Results|Nets)\b)[A-Z][a-z])"
)


def _usc_value(m: "re.Match") -> str:
    title = m.group("title") or m.group("title2")
    sec = (m.group("sec") or m.group("sec2")).upper()
    return f"{title} U.S.C. § {sec}"


def _district_value(m: "re.Match") -> Optional[str]:
    divs = _FEDERAL_DISTRICTS.get(m.group("state"))
    if divs is None:
        return None
    div = m.group("div")
    if divs and div not in divs:
        return None   # "District of Texas" alone, or a division the state does not have
    if not divs and div:
        return None
    return f"{div + ' ' if div else ''}District of {m.group('state')}"


def legal_context_assertions(text: str) -> List[Dict]:
    """Statutes cited, federal districts prosecuting, named operations taking part.

    Roles: ``statute`` (value "18 U.S.C. § 2252A"), ``federal_district`` (value
    "Eastern District of Virginia"), ``named_operation`` (value "Glass House").
    """
    out: List[Dict] = []
    for m in _USC_RE.finditer(text):
        out.append(_raw("legal_context", _usc_value(m), "statute", m.start(), m.end(), 0.95,
                        pattern="usc_citation"))
    for m in _DISTRICT_RE.finditer(text):
        value = _district_value(m)
        if not value:
            continue
        ss, se = sg.sentence_at(text, m.start(), m.end())
        if not _DISTRICT_CUE.search(text[ss:se]):
            continue
        out.append(_raw("legal_context", value, "federal_district", m.start(), m.end(), 0.9,
                        pattern="federal_district"))
    for m in _OPERATION_RE.finditer(text):
        out.append(_raw("legal_context", m.group("name"), "named_operation", m.start(), m.end(), 0.9,
                        pattern="named_operation"))
    return out


def legal_context_span_supports(span: str, role: str, value) -> bool:
    span = (span or "").strip()
    if role == "statute":
        m = _USC_RE.fullmatch(span)
        return bool(m) and _usc_value(m) == value
    if role == "federal_district":
        m = _DISTRICT_RE.fullmatch(span)
        return bool(m) and _district_value(m) == value
    if role == "named_operation":
        m = _OPERATION_RE.fullmatch(span)
        return bool(m) and m.group("name") == value
    return False


# ---------------------------------------------------------------------------
# Investigative steps and imposed supervised release (#106)
# The span is the phrase or the device noun, never the words around it.
# ---------------------------------------------------------------------------

_SEARCH_WARRANT_RE = re.compile(r"\bsearch\s+warrants?\b", re.IGNORECASE)
_FORENSIC_EXAM_RE = re.compile(
    r"\bforensic(?:al)?\s+(?:examinations?|exams?|analyses|analysis|imaging)\b",
    re.IGNORECASE,
)
_DEVICE_NOUN = r"computers?|laptops?|phones?|cellphones?|cell phones?|devices?|hard drives?|tablets?"
_DEVICE_NOUN_RE = re.compile(rf"\b(?:{_DEVICE_NOUN})\b", re.IGNORECASE)
_DEVICE_SEIZURE_RE = re.compile(
    rf"\b(?:seized|confiscated)(?:\s+\w+){{0,4}}\s+(?:{_DEVICE_NOUN})\b"
    rf"|\b(?:{_DEVICE_NOUN})(?:\s+\w+){{0,4}}\s+(?:was|were)\s+(?:seized|confiscated)\b",
    re.IGNORECASE,
)
_SR = r"(?:(?:federal|mandatory|court-ordered|post-imprisonment)\s+)?supervised\s+release"
_SR_REST_OF_LIFE = r"(?:rest|remainder)\s+of\s+(?:his|her|their)\s+(?:natural\s+)?(?:life(?:time)?|lives)"
# "lifetime of", "life term of", "for life", "for the rest of his life", "the rest of his life on".
# "lifetime supervision" is left out: states use it for parole and probation too.
_SR_LIFE_RE = re.compile(
    rf"\blife(?:[\s-]?time)?(?:[\s-]+(?:term|period))?(?:\s+(?:of|on))?\s+{_SR}\b"
    rf"|\bsupervised\s+release\s+(?:for\s+(?:an?\s+(?:term|period)\s+of\s+)?|(?:term\s+)?of\s+)(?:a\s+)?life(?:time)?\b"
    rf"|\bsupervised\s+release\s+for\s+(?:the\s+)?{_SR_REST_OF_LIFE}\b"
    rf"|\b{_SR_REST_OF_LIFE}\s+(?:on|under)\s+{_SR}\b",
    re.IGNORECASE,
)
# The duration has to be the supervised-release term. A prison term earlier in
# the same sentence ("5 years in prison and 10 years of supervised release") is not one.
_SR_AFTER_RE = re.compile(
    r"^(?:['’]s)?(?:\s+(?:of|on))?\s+supervised\s+release\b|^(?:\s+term\s+of)\s+supervised\s+release\b",
    re.IGNORECASE,
)
_SR_BEFORE_RE = re.compile(
    r"\bsupervised\s+release\s+(?:of|for|term\s+of)\s+$",
    re.IGNORECASE,
)
# Imposed or only possible (#177). The cue nearest before the term decides, so "faces 20 years
# in prison, a fine, and a lifetime of ..." is possible however long the sentence is.
_SR_ORDER_RE = re.compile(
    r"\bsentenc(?:ed|ing\s+(?:him|her|them))\b|\bordered\b|(?<!sentence )\bimposed\b|\bhanded\s+down\b|\bplaced\s+on\b"
    r"|\breceived\s+(?:an?\s+|the\s+)?(?:[\w-]+\s+){0,3}?(?:sentence|term|years?|months?)\b|\b(?:was|been)\s+given\b",
    re.IGNORECASE,
)
_SR_POSSIBLE_RE = re.compile(
    r"\bfac(?:es?|ing)\b|\bcarr(?:y|ies|ying)\b|\bpunishable\b|\bif\s+(?:convicted|found\s+guilty)\b"
    r"|\bupon\s+conviction\b|\bin\s+the\s+event\s+of\s+a\s+conviction\b|\brecommend(?:s|ed|ing)?\b"
    r"|\b(?:could|may|might|would|can)\s+(?:also\s+)?(?:be|face|receive|get|serve|include|result|sentence|order|impose|bring)\b"
    r"|\bbe\s+(?:sentenced|imposed)\b|\bwhen\s+sentenced\b",
    re.IGNORECASE,
)
# These describe an imposed term as well ("sentenced to the statutory maximum of 30 years"),
# so they count only when nothing before the term says it was ordered.
_SR_LIMIT_RE = re.compile(
    r"\b(?:maximum|minimum|statutory|possible|potential)\b(?!\s+(?:of\s+)?parole)|\bpossibility\s+of\b(?!\s+parole)"
    r"|\bup\s+to\b|\bpenalt(?:y|ies)\b|\bplea\s+agreement\b|\bagree[sd]\b(?!\s+to\s+plead)|\bprovides?\s+for\b"
    r"|\bnot\s+more\s+than\b|\bor\s+both\b|\binnocent\s+until\b",
    re.IGNORECASE,
)
_SR_SENTENCED_RE = re.compile(r"(?<!\bbe\s)\bsentenced\b", re.IGNORECASE)
# Right before the term: a floor, a ceiling, or the low end of a range ("five years to a life term").
_SR_BOUND_BEFORE_RE = re.compile(
    r"(?:\bup\s+to|\bat\s+least|\b(?:not|no)\s+(?:less|more|greater)\s+than|\bm(?:in|ax)imum(?:\s+mandatory)?(?:\s+term)?(?:\s+of)?"
    r"|\bpossible|\bpotential(?:\s+of)?|\bpossibility\s+of|\byears?\)?\s+to|\bbetween\s+[\w-]+\s+years?\s+and)\s+(?:an?\s+)?$",
    re.IGNORECASE,
)
_SR_RANGE_AFTER_RE = re.compile(r"^\s*(?:years?\s+)?(?:up\s+)?to\s+(?:a\s+)?life", re.IGNORECASE)
# A term already running for an earlier case ("while serving a lifetime of supervised release").
_SR_RUNNING_RE = re.compile(
    r"\b(?:while|already|currently|was|were)\s+(?:still\s+)?(?:serving|on)\s+(?:an?\s+|his\s+|her\s+|their\s+)?$",
    re.IGNORECASE,
)
_STEP_SPAN_MAX = 80


def _sr_only_possible(before: str) -> Optional[bool]:
    """Whether the words before a term make it a possible penalty. ``None`` when they do not say."""
    def last(pattern) -> int:
        return max((m.start() for m in pattern.finditer(before)), default=-1)

    possible = last(_SR_POSSIBLE_RE)
    # "will be sentenced" and "could be placed on" order nothing.
    conditional = [m.span() for m in _SR_POSSIBLE_RE.finditer(before)]
    ordered = max((m.start() for m in _SR_ORDER_RE.finditer(before)
                   if not any(s <= m.start() <= e + 1 for s, e in conditional)), default=-1)
    if ordered >= 0:
        return possible > ordered
    return True if possible >= 0 or last(_SR_LIMIT_RE) >= 0 else None


def _sr_not_imposed(text: str, start: int, end: int) -> bool:
    sentence_start, _ = sg.sentence_at(text, start, end)
    before = sg.normalize_surface(text[sentence_start:start])
    if _SR_BOUND_BEFORE_RE.search(before) or _SR_RUNNING_RE.search(before) or _SR_RANGE_AFTER_RE.match(text[end:end + 24]):
        return True
    possible = _sr_only_possible(before)
    if possible is None and sentence_start > 0 and not _SR_SENTENCED_RE.search(text):
        # "He faces up to 20 years. Upon release, he will be subject to five years of ..."
        # In a release that reports a sentencing, the same words describe the imposed term.
        previous_start, _ = sg.sentence_at(text, sentence_start - 1, sentence_start)
        possible = _sr_only_possible(sg.normalize_surface(text[previous_start:sentence_start]))
    return bool(possible)


def _sr_attached(text: str, start: int, end: int) -> bool:
    after = sg.normalize_surface(text[end:end + 40])
    before = sg.normalize_surface(text[max(0, start - 40):start])
    return bool(_SR_AFTER_RE.match(after) or _SR_BEFORE_RE.search(before))


def investigative_step_assertions(text: str) -> List[Dict]:
    """Search warrant, device seizure, and forensic exam the release states.

    Values are tokens (``search_warrant``, ``forensic_exam``) or a device noun
    from a closed list. The device span is that noun, so a name between
    "seized" and the noun is not the stored value.
    """
    out: List[Dict] = []
    for m in _SEARCH_WARRANT_RE.finditer(text):
        if m.end() - m.start() <= _STEP_SPAN_MAX:
            out.append(_raw("investigative_steps", "search_warrant", "stated", m.start(), m.end(), 0.8))
    for m in _FORENSIC_EXAM_RE.finditer(text):
        if m.end() - m.start() <= _STEP_SPAN_MAX:
            out.append(_raw("investigative_steps", "forensic_exam", "stated", m.start(), m.end(), 0.8))
    seen = set()
    for m in _DEVICE_SEIZURE_RE.finditer(text):
        if m.end() - m.start() > _STEP_SPAN_MAX:
            continue
        for noun in _DEVICE_NOUN_RE.finditer(text[m.start():m.end()]):
            s, e = m.start() + noun.start(), m.start() + noun.end()
            if (s, e) in seen:
                continue
            seen.add((s, e))
            out.append(_raw("investigative_steps", text[s:e].strip().lower(), "device", s, e, 0.75))
    return out


def investigative_step_span_supports(text: str, start: int, end: int, role: str, value) -> bool:
    if start is None or end is None or not (0 <= start < end <= len(text)) or end - start > _STEP_SPAN_MAX:
        return False
    span = text[start:end].strip()
    if role == "stated" and value == "search_warrant":
        return _SEARCH_WARRANT_RE.fullmatch(span) is not None
    if role == "stated" and value == "forensic_exam":
        return _FORENSIC_EXAM_RE.fullmatch(span) is not None
    if role == "device":
        if _DEVICE_NOUN_RE.fullmatch(span) is None or span.lower() != str(value or "").strip().lower():
            return False
        return any(
            m.start() <= start and end <= m.end() and m.end() - m.start() <= _STEP_SPAN_MAX
            for m in _DEVICE_SEIZURE_RE.finditer(text)
        )
    return False


def supervised_release_assertions(text: str) -> List[Dict]:
    """Imposed supervised-release terms. Possible penalties ("faces", "at least", "five years to life") stay out.

    A lifetime phrase is the term ``life``. A numbered term is kept only when
    the duration itself is the supervised-release term.
    """
    out: List[Dict] = []
    for m in _SR_LIFE_RE.finditer(text):
        if m.end() - m.start() > _STEP_SPAN_MAX or _sr_not_imposed(text, m.start(), m.end()):
            continue
        out.append(_raw("supervised_release", "life", "imposed", m.start(), m.end(), 0.8))
    for m in sg.DURATION_RE.finditer(text):
        if _sr_not_imposed(text, m.start(), m.end()):
            continue
        if not _sr_attached(text, m.start(), m.end()):
            continue
        span = text[m.start():m.end()]
        if sg.DURATION_RE.fullmatch(span.strip()) is None:
            continue
        value = re.sub(r"\s+", " ", sg.normalize_surface(span)).strip()
        out.append(_raw("supervised_release", value, "imposed", m.start(), m.end(), 0.75))
    return out


def supervised_release_span_supports(text: str, start: int, end: int, value) -> bool:
    if start is None or end is None or not (0 <= start < end <= len(text)) or end - start > _STEP_SPAN_MAX:
        return False
    if _sr_not_imposed(text, start, end):
        return False
    span = text[start:end].strip()
    if value == "life":
        return _SR_LIFE_RE.fullmatch(span) is not None
    if not _sr_attached(text, start, end) or sg.DURATION_RE.fullmatch(span) is None:
        return False
    norm = re.sub(r"\s+", " ", sg.normalize_surface(span)).strip()
    return norm == str(value or "").strip()
