"""Who went to the police when it was a parent or another relative (#304).

Reads sentences such as "the victim's mother called the police" and keeps the role only,
never a name. A relative counts when the sentence says that this person made the report.
Being interviewed, told or notified is not a report. A wife, brother or other relative
of the accused is stored as ``relative_of_accused``, so that ``sibling`` is always the
child's. ``relative`` can be either side: "a family member alerted police" does not say
whose. Anything else that is unclear is left out.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

import caselinker.processing.field_assertions.span_gate as sg

FIELD = "reported_by"
METHOD_VERSION = "reported_by_1.0"
_NEARBY = 400   # characters read on each side of a relative

# The value stored, and the words a release uses for it. More exact kinds come first.
_KINDS: Tuple[Tuple[str, str], ...] = (
    ("stepparent", r"step[- ]?(?:mother|father|mom|dad|parent)s?"),
    ("grandparent", r"grand(?:mother|father|parent|ma|pa)s?"),
    ("guardian", r"(?:legal\s+)?guardians?"),
    ("mother", r"(?:mother|mom)s?"),
    ("father", r"(?:father|dad)s?"),
    ("parent", r"parents?"),
    ("sibling", r"(?:half[- ]|step)?(?:sister|brother|sibling)s?"),
    ("relative", r"(?:aunt|uncle|cousin|relative)s?|famil(?:y|ies)(?:\s+members?)?"),
    ("spouse", r"(?:(?:then|ex|now)[- ])?(?:wife|husband|spouse)"),   # only ever stored as relative_of_accused
)
_POSSESSIVE = r"(?:'s|’s|=s|s'|s’)"
_RELATIVE_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(f"(?P<{kind}>{words})" for kind, words in _KINDS) + r")(?![\w'’-])"
    r"(?!\s+(?:compan|friend|practice|doctor|court|violence|services|bathroom|home|house|residence|computer|car\b|dog|pet|and\s+(?:child|protective)))",
    re.IGNORECASE,
)
_FRIEND_BEFORE_RE = re.compile(rf"\bfriend(?:{_POSSESSIVE}|\s+whose)\s+$", re.IGNORECASE)
_FRIEND_AFTER_RE = re.compile(r"\s+of\s+(?:a|an|the|her|his|one)\s+(?:[\w'’]+\s+){0,2}?friends?\b", re.IGNORECASE)

_POLICE = (
    r"(?:police|sheriff\w*|deput(?:y|ies)|officers?|detectives?|authorities|law\s+enforcement|investigators?|9-?1-?1|"
    r"FBI|Federal\s+Bureau|HSI|Homeland\s+Security|ICAC|Internet\s+Crimes|State\s+Patrol|troopers?|RCMP|NCMEC|"
    r"National\s+Center\s+for\s+Missing|cyber\s*tip\w*|public\s+safety|attorney\s+general|(?:technology|criminal)\s+investigations?|[A-Z]{2,4}PD)"
)
_POLICE_RE = re.compile(rf"\b{_POLICE}\b", re.IGNORECASE)
_OTHERS_RE = re.compile(   # a report to one of these is not yet a report to the police
    r"\b(?:schools?|district|administrat\w+|principal|teachers?|counsel\w+|therapist|church|pastor|hospital|doctor|nurse|coach|employer|"
    r"mother|father|parents?|mom|dad|sister|brother|famil\w+|friends?|child\s+(?:protect|welfare|advoca)\w*|children\s+and|"
    r"(?:social|human|family)\s+services|social\s+worker|security|store|staff|NSPCC|ChildLine|company|platform|website|media|outlet|Facebook|Instagram|Snapchat)\b",
    re.IGNORECASE,
)

_ADVERBS = r"(?:(?:then|also|later|immediately|promptly|subsequently|eventually|quickly|first|in\s+turn(?:ed)?|had|has|have|ultimately|initially|finally)\s+)*"
_UP_TO_POLICE = rf"(?:(?!(?:that|about|and|who|by|to|when|after|because|for|with)\b)[\w'’.&()/-]+\s+){{0,7}}?{_POLICE}\b"
_ACTION_RE = re.compile(
    rf"(?<![\w-]){_ADVERBS}(?:"
    rf"(?:contacted|called|notified|alerted|informed|approached|phoned|telephoned|(?:went|complained|reached\s+out)\s+to)\s+{_UP_TO_POLICE}"
    rf"|brought\s+(?:this|the)\s+(?:matter|case)\s+to\s+(?:the\s+attention\s+of\s+)?{_UP_TO_POLICE}"
    r"|(?P<reported>reported|(?:filed|made|submitted)\s+(?:an?|the)\s+(?:\w+\s+){0,2}?(?:reports?|complaints?|cyber\s*tips?))\b)",
    re.IGNORECASE,
)
_TOLD_WHOM_RE = re.compile(r"(?:\s+(?!that\b|to\b|with\b)[\w'’,-]+){0,8}?\s+(?:to|with)\s+(?P<whom>[^.;]{1,70})", re.IGNORECASE)

# "a complaint from the victim's mother", "police were contacted by a relative", "reported by her parents"
_SOURCE_RE = re.compile(
    rf"\b(?:(?P<reached>(?:contacted|notified|alerted|called|informed|approached)\s+by)"
    rf"|(?P<reported>reported(?:\s+missing)?(?:\s+to(?:\s+(?!by\b)[\w'’.,-]+){{1,10}}?)?\s+by)"
    rf"|(?P<noun>report|complaint|cyber\s*tip|tip|call|information)s?\b(?P<between>(?:\s+(?!from\b|by\b)[\w'’-]+){{0,8}}?)\s+(?:from|by))\s+"
    rf"(?:[\w'’.=#-]+\s+){{0,7}}?$",
    re.IGNORECASE,
)
_RECEIVED_RE = re.compile(
    r"\b(?:receiv\w+|respond\w+|follow\w+|after|based\s+(?:up)?on|stemm\w+|prompted|result\w*|beg[ai]n|start\w*|initiated|regarding)\b", re.IGNORECASE
)

_TOLD_BEFORE_RE = re.compile(   # the relative is the one being told, not the one acting
    r"\b(?P<how>told|informed|showed|asked|contacted|called|notified|alerted|confronted|interviewed|to|with|from|by|for|in|against)\s+"
    rf"(?:(?:the|her|his|their|an?|another|both|one|of|minor|child|girl|boy|concerned|adult|own)\s+|[\w.-]+{_POSSESSIVE}\s+)*(?:(?:\w+\s+){{1,3}}and\s+)?$",
    re.IGNORECASE,
)
_STAGED_RE = re.compile(
    r"\b(?:undercover|pos(?:ing|ed)\s+as|pretend\w*|acting\s+as|purport\w*|fictitious|should|must|urged?|encourag\w+|falsely)\b", re.IGNORECASE
)
_NOT_THE_ACTOR_RE = re.compile(   # "a friend of the victim's mother", "she was a family member of the man"
    rf"(?:\b(?:friend|neighbor|co-?worker|attorney|lawyer|mother|father|brother|sister)s?\s+of\s+(?:(?:the|her|his|their|an?)\s+|[\w.-]+{_POSSESSIVE}\s+)+"
    r"|\b(?:she|he|victim|girl|boy)\s+(?:is|was)\s+(?:an?|the)\s+(?:\w+\s+)?)$", re.IGNORECASE
)
_ANOTHER_SPEAKER_RE = re.compile(r"\b(?:said|says|told|that|if|whom?|which|police|officers?|detectives?|deput\w+|school|teacher|counselor|friend|therapist)\b", re.IGNORECASE)

_ACCUSED_WORDS = r"(?:defendant|suspect|accused|offender|predator|perpetrator|man|woman|teacher|coach|boyfriend|girlfriend|husband|wife)"
_CHILD_RE = re.compile(
    r"\b(?:child(?:ren)?|kids?|girls?|boys?|minors?|victims?|teen\w*|daughters?|sons?|juveniles?|students?|youths?|infant|toddler|"
    r"baby|babies|\w+[- ]y(?:ea)?rs?[- ]olds?|females?|males?|Doe|MV[- ]?\d*)\b",
    re.IGNORECASE,
)
_INITIALS_RE = re.compile(r"(?:[A-Z]\.){1,3}[A-Z]?|[A-Z]{1,3}|#?\d+")
_WHOSE_BEFORE_RE = re.compile(rf"(?P<who>(?:[\w.#-]+\s+)?[\w.#-]+?){_POSSESSIVE}\s+(?:(?:own|adult|foster|older|younger|biological)\s+)?$")
_WHOSE_AFTER_RE = re.compile(r"\s+(?P<link>of|to)\s+(?P<who>[^,.;]{1,120})")
_CHARGED = r"(?:arrested|charged|indicted|convicted|sentenced|accused)"
_CHARGED_AFTER_RE = re.compile(
    rf"(?:\s+of\s+[^,.;]{{1,60}})?(?:,[^,.;]{{1,40}}){{0,2}},?\s+(?:(?:was|were|has\s+been|have\s+been|is|are)\s+(?:\w+\s+){{0,2}}?{_CHARGED}|pleaded|pled|admitted)\b",
    re.IGNORECASE,
)
_ACCUSED_RE = re.compile(r"(?:the|an?)\s+(?:defendant|suspect|accused|offender|predator|perpetrator|man)\b", re.IGNORECASE)
_NAME_RE = re.compile(r"[A-Z][\w.-]+(?:\s+[A-Z][\w.-]+){0,3}")
_TOLD_POLICE_OF_CALL_RE = re.compile(rf"told\s+(?:the\s+)?{_POLICE}\s+(?:that\s+)?(?:she|he|they)", re.IGNORECASE)
_CHARGED_BEFORE_RE = re.compile(rf"\b{_CHARGED}\s+(?:(?:the|her|his|their)\s+|[\w-]+{_POSSESSIVE}\s+)*$", re.IGNORECASE)


def _kind(m: "re.Match") -> str:
    return next(kind for kind, _ in _KINDS if m.group(kind))


def _name_of_a_child(who: str) -> bool:
    """True for "the victim", "Jane Doe" and "T.W.", false for "Smith" or "the defendant"."""
    if re.search(rf"\b{_ACCUSED_WORDS}\b", who, re.IGNORECASE):
        return False
    last = who.split()[-1]
    return bool(_CHILD_RE.search(who) or _INITIALS_RE.fullmatch(last) or last.islower())


def _relative_of_a_child(before: str, kind: str, after: str) -> bool:
    whose = _WHOSE_BEFORE_RE.search(before)
    if whose:
        return _name_of_a_child(whose.group("who"))
    of = _WHOSE_AFTER_RE.match(after)
    who = of.group("who") if of else ""
    if of and (of.group("link") == "of" or _CHILD_RE.search(who)):   # not "the mother to the police"
        return bool(_CHILD_RE.search(who)) and not re.match(rf"(?:the|an?)\s+{_ACCUSED_WORDS}\b(?!{_POSSESSIVE})", who, re.IGNORECASE)
    # "two brothers reported" are often the children themselves, and "his relatives" can be anybody's
    return kind != "sibling" and not (kind == "relative" and re.search(r"\bhis\s+(?:\w+\s+)?$", before))


def _is_accused(who: str, text: str) -> bool:
    """True for "the defendant", and for a name the release says was arrested, charged or sentenced."""
    if _ACCUSED_RE.match(who):
        return True
    name = _NAME_RE.match(who)
    if not name:
        return False
    surname = re.escape(name.group(0).split()[-1]) + r"(?:,?\s+(?:Jr|Sr|II|III)\b\.?)?"
    return bool(re.search(
        rf"\b{surname}(?:,[^;]{{1,90}},)?\s+(?:(?:was|were|is|has\s+been|had\s+been)\s+(?:\w+\s+){{0,2}}?{_CHARGED}|pleaded|pled|admitted|faces)\b"
        rf"|\b{surname},?\s+(?:an?\s+|age\s+)?(?:1[89]|[2-9]\d)(?![\d-]*\s*(?:months|years\s+in))\b"
        rf"|\b(?:{_CHARGED}|against)\s+(?:[\w.-]+\s+){{0,3}}?{surname}\b", text, re.IGNORECASE))


def _whose_relative(before: str, kind: str, after: str, text: str) -> Optional[str]:
    """"child" or "accused", or None when the sentence does not make it clear."""
    if kind != "spouse" and _relative_of_a_child(before, kind, after):
        return "child"
    whose, of = _WHOSE_BEFORE_RE.search(before), _WHOSE_AFTER_RE.match(after)
    who = whose.group("who") if whose else of.group("who") if of and of.group("link") == "of" else ""
    if kind == "spouse":   # "the girl's mother and her husband" are both on the child's side
        return None if (_name_of_a_child(who) if whose else _CHILD_RE.search(who) or _RELATIVE_RE.search(before)) else "accused"
    if not who and re.search(r"\b(?:his|her|their)\s+(?:\w+\s+)?$", before) and not _CHILD_RE.search(before):   # "Smith was reported by his brother"
        return "accused" if any(_is_accused(name.group(0), text) for name in _NAME_RE.finditer(before)) else None
    if whose:
        who = re.sub(r"^[a-z]+\s+(?=[A-Z])", "", who)   # "by Smith"
    return "accused" if who and _is_accused(who, text) else None


def _went_to_police(before: str, after: str) -> bool:
    """The relative is the one who acts: "her mother found the messages and called the police"."""
    for action in _ACTION_RE.finditer(after):
        words = " ".join(after[:action.start()].split())
        told = _TOLD_BEFORE_RE.search(before)
        if words in ("", "who", ", who"):
            linked = bool(words or not told)
        elif words == ",":
            linked = bool(re.search(r"\b(?:along|together)\s+with\s+[^,]{1,40}$", before, re.IGNORECASE))
        elif not re.search(r"\b(?:and|she|he|they)$", words) and re.fullmatch(r"(?:,[^,;]{1,60},|\([^()]{1,40}\)|(?:of|to|in)\s[^;]{1,140}?)(?:\s+who)?", words):
            linked = not told and not re.search(r"\b(?:said|says|told|that|and|was|were)\b", re.sub(r"\band\s+\w+(?:-\w+)*$", "", words))
        elif re.search(r"(?:^|[\s,])and$", words):
            linked = not told and not _ANOTHER_SPEAKER_RE.search(words)
        elif re.search(r"\b(?:she|he|they)$", words):
            # "told her mother, and she called" can be either of them; "discovered by her mother, and she called" cannot
            clear = not told or told.group("how").lower() == "by" or (words.endswith("they") and told.group("how").lower() != "with")
            linked = clear and (bool(_TOLD_POLICE_OF_CALL_RE.fullmatch(words)) or not _ANOTHER_SPEAKER_RE.search(words))
        else:
            linked = False
        if not linked:
            continue
        if action.group("reported"):
            if re.match(r"also\b", action.group(0), re.IGNORECASE) and re.match(r"\s+that\b", after[action.end():]):
                continue   # "the mother also reported that ..." is an answer, not the report itself
            whom = _TOLD_WHOM_RE.match(after[action.end():])
            if whom and _OTHERS_RE.search(whom.group("whom")) and not _POLICE_RE.search(re.split(r",|\bwho\b", whom.group("whom"))[0]):
                continue
        return True
    return False


def _named_as_source(before: str, after: str) -> bool:
    """The report is named by who made it: "police received a complaint from the victim's mother"."""
    m = _SOURCE_RE.search(before)
    if not m:
        return False
    lead, said = before[:m.start()], m.group(0)
    if m.group("reached"):
        return bool(_POLICE_RE.search(lead[-160:]))
    if m.group("reported"):
        return bool(_POLICE_RE.search(said)) or not _OTHERS_RE.search(said.split("by")[0])
    if m.group("noun").lower() == "information":
        return bool(_POLICE_RE.search(lead + after[:160])) and bool(re.search(r"\breceiv(?:ed|ing)\b", lead + m.group("between"), re.IGNORECASE))
    if not (_RECEIVED_RE.search(lead) or _POLICE_RE.search(lead)):
        return False
    return bool(_POLICE_RE.search(lead)) or not _OTHERS_RE.search(lead)


def _charged_kinds(text: str) -> set:
    """Relatives the release says were arrested or charged: never stored as the one who reported."""
    return {_kind(m) for m in _RELATIVE_RE.finditer(text)
            if _CHARGED_AFTER_RE.match(text[m.end():m.end() + 160]) or _CHARGED_BEFORE_RE.search(text[max(0, m.start() - 60):m.start()])}


def reported_by_assertions(text: str) -> List[Dict]:
    """One assertion for each relative the release says went to the police. The value is the role."""
    out: List[Dict] = []
    charged: Optional[set] = None
    for start, end in sg.sentence_spans(text):
        sentence = text[start:end]
        for m in _RELATIVE_RE.finditer(sentence):
            before, after, kind = sentence[max(0, m.start() - _NEARBY):m.start()], sentence[m.end():m.end() + _NEARBY], _kind(m)
            if kind in ("relative", "guardian") and before.strip() and m.group(0)[0].isupper():
                continue   # "Department of Children and Families", "Operation Hidden Guardian"
            acted = _went_to_police(before, after)
            if not (acted or _named_as_source(before, after)) or _STAGED_RE.search(before) or _NOT_THE_ACTOR_RE.search(before):
                continue
            first, last, value = m.start(), m.end(), kind
            friend_before, friend_after = _FRIEND_BEFORE_RE.search(before), _FRIEND_AFTER_RE.match(after)
            if friend_before or friend_after:
                value = "parent_of_friend"
                first -= len(before) - friend_before.start() if friend_before else 0
                last += friend_after.end() if friend_after else 0
                if kind not in ("mother", "father", "parent", "stepparent"):
                    continue
            else:
                side = _whose_relative(before, kind, after, text)
                if side is None:
                    continue
                value = kind if side == "child" else "relative_of_accused"
            charged = _charged_kinds(text) if charged is None else charged
            if kind in charged:
                continue
            out.append({"field": FIELD, "method": "regex", "method_version": METHOD_VERSION, "value": value, "role": "relative",
                        "span_start": start + first, "span_end": start + last, "confidence": 0.85,
                        "extras": {"pattern": "relative_acted" if acted else "named_as_source"}})
    return out


def reported_by_span_supports(span: str, value) -> bool:
    """The span gate: the span is the relative named, and it is the kind stored."""
    span = (span or "").strip()
    found = _RELATIVE_RE.search(span)
    if not found:
        return False
    if value == "parent_of_friend":
        return "friend" in span.lower()
    return bool(_RELATIVE_RE.fullmatch(span)) and value in (_kind(found), "relative_of_accused") and value != "spouse"
