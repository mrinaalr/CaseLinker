"""Stated platform moves, kept apart from the alphabetical ``platforms_used`` set.

``platforms_used`` is a deduped set for filters. This module reads the release
in document order. ``platform_events`` is the first mention of each named
platform. ``transitions`` are moves the text states. Two platforms in the same
release are not a move.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Not pathway nodes. They stay in platforms_used.
_NOT_EVENTS = frozenset({
    "online",
    "internet",
    "chat",
    "social media",
    "Gen AI",
    "Webcam platform",
})

# Same case-sensitive exceptions as extract_platforms.
_CASE_SENSITIVE = frozenset({"Steam", "Whisper", "Tor", "AOL Instant Messenger"})

_ROLE_CUES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("detection", re.compile(
        r"(?i)\b(?:cyber-?tips?|cybertips?|tips?)\s+from\b|\breported by\b|\bflagged by\b|\bdetected by\b"
    )),
    ("contact", re.compile(
        r"(?i)\b(?:contact(?:ed|ing)?|messaged|messag(?:ed|ing)(?!\s+(?:platform|app|service|application|site))|"
        r"communicat(?:ed|ing)|chatted|chatting|"
        r"groom(?:ed|ing)|reach(?:ed)?\s+out|conversed|conversing|conversations?|"
        r"solicit(?:ed|ing)?|meet|met)\b"
    )),
    ("distribution", re.compile(
        r"(?i)\b(?:distribut(?:e|ed|ing)|shar(?:e|ed|ing)|post(?:ed|ing)|upload(?:ed|ing)|"
        r"trad(?:e|ed|ing)|transmitt(?:ed|ing))\b"
    )),
    ("storage", re.compile(
        r"(?i)\b(?:stor(?:e|ed|ing)|sav(?:e|ed|ing)|kept|download(?:ed|ing))\b"
    )),
)

# Weak verbs ("move") need a conversation noun so "moved to a new office" is not a pathway.
# switch / transition / migrate / shift are already the move.
_MOVE_TO = re.compile(
    r"(?i)\b(?P<verb>move[ds]?|moving|switch(?:ed|ing)?|transition(?:ed|s|ing)?|"
    r"migrat(?:e|ed|ing)|shift(?:ed|ing)?)\b"
    r"(?P<mid>(?:\s+[A-Za-z]+){0,8}?)\s+(?:to|onto)\s+(?:the\s+)?"
)
_STRONG_VERB = re.compile(r"(?i)^(?:switch|transition|migrat|shift)")
_CONVO = re.compile(
    r"(?i)\b(?:conversations?|chats?|communications?|messaging|discussions?|talks?)\b"
)
_SOURCE_PREP = re.compile(r"(?i)\b(?:on|via|through|using|from)\s+(?:the\s+)?$")
_RANGE_FROM = re.compile(
    r"(?i)(?:ranging|ranged|anything|anywhere|either|whether)\s+from\s+$"
)

INTERPRETATION_KIND = "stated_platform_transitions"
INTERPRETATION_NOTE = (
    "transitions are moves the text states. platform_events is first-mention order, "
    "not a pathway. platforms_used is an alphabetical set for filters. "
    "Co-occurrence of two platforms is not an edge. "
    "online, internet, chat, social media, and webcam are not events."
)
_EXCERPT_CAP = 360
MAX_COHORT = 500

Mention = Tuple[int, int, str]


def _is_sentence_boundary(text: str, i: int) -> bool:
    if text[i] not in ".!?":
        return False
    if i + 1 < len(text) and text[i + 1] not in " \n\t\"'”’":
        return False
    # "U.S." is an initial, not the end of a sentence.
    if text[i] == "." and i >= 1 and text[i - 1].isupper() and (i < 2 or not text[i - 2].isalpha()):
        return False
    return True


def _window_start(text: str, pos: int, max_chars: int = 320, max_bounds: int = 2) -> int:
    """Start of the lookback window: this sentence plus two before it, capped by characters."""
    limit = max(0, pos - max_chars)
    i = pos
    bounds = 0
    while i > limit:
        i -= 1
        if text[i] in ".!?" and _is_sentence_boundary(text, i):
            bounds += 1
            if bounds > max_bounds:
                j = i + 1
                while j < pos and text[j].isspace():
                    j += 1
                return j
    return limit


def _sentence_bounds(text: str, pos: int) -> Tuple[int, int]:
    start = 0
    for i, ch in enumerate(text[:pos]):
        if ch in ".!?" and _is_sentence_boundary(text, i):
            start = i + 1
    while start < pos and text[start].isspace():
        start += 1
    end = len(text)
    for i in range(pos, len(text)):
        if text[i] in ".!?" and _is_sentence_boundary(text, i):
            end = i + 1
            break
    return start, end


def _blank_footers(text: str, patterns: Sequence[re.Pattern]) -> str:
    """Replace agency social-footer matches with spaces, keeping character offsets."""
    if not text or not patterns:
        return text or ""
    mask = bytearray(len(text))
    for rx in patterns:
        for match in rx.finditer(text):
            for i in range(match.start(), match.end()):
                mask[i] = 1
    if not any(mask):
        return text
    chars = list(text)
    for i, bit in enumerate(mask):
        if bit:
            chars[i] = " "
    return "".join(chars)


def _keep_longest(spans: List[Mention]) -> List[Mention]:
    """Drop a shorter label covered by a longer one ('Facebook' inside 'Facebook Messenger')."""
    ordered = sorted(spans, key=lambda span: (span[0], -(span[1] - span[0]), span[2]))
    kept: List[Mention] = []
    for start, end, label in ordered:
        if any(start < kept_end and end > kept_start for kept_start, kept_end, _ in kept):
            continue
        kept.append((start, end, label))
    kept.sort()
    return kept


def find_platform_mentions(
    text: str,
    specs: Sequence[Tuple[str, str]],
    footer_patterns: Sequence[re.Pattern],
    mega_strict: re.Pattern,
    mega_name: re.Pattern,
    mega_context: re.Pattern,
) -> List[Dict[str, Any]]:
    """Named-platform spans in document order. Generics and footer brands are left out."""
    blanked = _blank_footers(text or "", footer_patterns)
    raw: List[Mention] = []
    for index, (label, pattern) in enumerate(specs):
        if label in _NOT_EVENTS:
            continue
        if label == "Mega.nz":
            for match in mega_strict.finditer(blanked):
                raw.append((match.start(), match.end(), label))
            for match in mega_name.finditer(blanked):
                window = (
                    blanked[max(0, match.start() - 80):match.start()]
                    + " "
                    + blanked[match.end():match.end() + 80]
                )
                if mega_context.search(window):
                    raw.append((match.start(), match.end(), label))
            continue
        flags = 0 if label in _CASE_SENSITIVE else re.IGNORECASE
        for match in re.finditer(pattern, blanked, flags):
            raw.append((match.start(), match.end(), label))
        if label == "AOL Instant Messenger":
            for match in re.finditer(r"\bAIM\b", blanked):
                raw.append((match.start(), match.end(), label))
    mentions = []
    for start, end, label in _keep_longest(raw):
        if end <= start:
            continue
        mentions.append({"label": label, "start": start, "end": end})
    return mentions


def _role(text: str, start: int, end: int) -> Optional[str]:
    sent_start, sent_end = _sentence_bounds(text, start)
    sentence = text[sent_start:sent_end]
    local_start = start - sent_start
    local_end = end - sent_start
    best: Optional[str] = None
    best_distance = 49
    for role, cue in _ROLE_CUES:
        for match in cue.finditer(sentence):
            if match.end() <= local_start:
                distance = local_start - match.end()
            elif match.start() >= local_end:
                distance = match.start() - local_end
            else:
                distance = 0
            if distance < best_distance:
                best_distance = distance
                best = role
    return best


def _source_prep(text: str, start: int) -> bool:
    return _SOURCE_PREP.search(text[max(0, start - 24):start]) is not None


def _stated_transitions(text: str, mentions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_start = {mention["start"]: mention for mention in mentions}
    found: List[Dict[str, Any]] = []
    seen = set()

    def add(src: Dict[str, Any], dst: Dict[str, Any], pattern: str) -> None:
        if src["label"] == dst["label"]:
            return
        key = (src["label"], dst["label"], dst["start"])
        if key in seen:
            return
        seen.add(key)
        found.append({
            "from": src["label"],
            "to": dst["label"],
            "basis": "stated",
            "pattern": pattern,
            "start": src["start"],
            "end": dst["end"],
        })

    for src_i, src in enumerate(mentions):
        pre = text[max(0, src["start"] - 24):src["start"]]
        if not re.search(r"(?i)\bfrom\s+$", pre) or _RANGE_FROM.search(pre):
            continue
        for dst in mentions[src_i + 1:]:
            if dst["start"] - src["end"] > 24:
                break
            mid = text[src["end"]:dst["start"]]
            if re.fullmatch(r"\s*to\s+", mid, flags=re.IGNORECASE):
                add(src, dst, "stated_from_to")
                break

    for match in _MOVE_TO.finditer(text):
        dest = by_start.get(match.end())
        if dest is None:
            continue
        strong = _STRONG_VERB.match(match.group("verb")) is not None
        window = _window_start(text, match.start())
        candidates = [
            mention for mention in mentions
            if window <= mention["start"] and mention["end"] <= match.start()
            and mention["label"] != dest["label"] and _source_prep(text, mention["start"])
        ]
        if not candidates:
            continue
        src = candidates[-1]
        before_move = re.search(r"(?i)\bbefore\b", text[src["end"]:match.start()])
        if (
            not strong
            and _CONVO.search(text[src["start"]:dest["end"]]) is None
            and before_move is None
        ):
            continue
        add(src, dest, "stated_move")

    found.sort(key=lambda row: (row["start"], row["end"], row["from"], row["to"]))
    return found


def analyze_platform_pathway(
    case_text: str,
    specs: Sequence[Tuple[str, str]],
    footer_patterns: Sequence[re.Pattern],
    mega_strict: re.Pattern,
    mega_name: re.Pattern,
    mega_context: re.Pattern,
) -> Dict[str, Any]:
    """Events and stated transitions for one release. No excerpts (those can hold names)."""
    text = case_text or ""
    mentions = find_platform_mentions(
        text, specs, footer_patterns, mega_strict, mega_name, mega_context,
    )
    events: List[Dict[str, Any]] = []
    seen = set()
    for mention in mentions:
        if mention["label"] in seen:
            continue
        seen.add(mention["label"])
        events.append({
            "platform": mention["label"],
            "order": len(events) + 1,
            "start": mention["start"],
            "end": mention["end"],
            "role": _role(text, mention["start"], mention["end"]),
        })
    return {
        "platform_events": events,
        "transitions": _stated_transitions(text, mentions),
    }


def masked_excerpt(text: str, start: int, end: int, spans: Iterable) -> str:
    """People-masked slice. Offsets stay; the name does not leave this function's caller."""
    from caselinker.processing.field_assertions import people_mask

    text = text or ""
    start = max(0, min(start, len(text)))
    end = max(start, min(end, len(text)))
    if end - start > _EXCERPT_CAP:
        start = end - _EXCERPT_CAP
        while start < end and not text[start].isspace():
            start += 1
    excerpt = text[start:end].strip()
    if not excerpt:
        return ""
    masked = people_mask.redact(excerpt, spans or [], offset=start)
    surnames = people_mask.person_surnames(text)
    return people_mask.mask_person_names(masked, surnames=surnames)[0]


def _as_platform_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return []
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def case_transition_view(
    case_id: str,
    case_text: str,
    platforms_used: Any,
    spans: Iterable,
    specs: Sequence[Tuple[str, str]],
    footer_patterns: Sequence[re.Pattern],
    mega_strict: re.Pattern,
    mega_name: re.Pattern,
    mega_context: re.Pattern,
) -> Dict[str, Any]:
    """One case, computed from the release. Excerpts are masked. The set is not reordered."""
    analyzed = analyze_platform_pathway(
        case_text, specs, footer_patterns, mega_strict, mega_name, mega_context,
    )
    transitions = []
    for row in analyzed["transitions"]:
        shown = dict(row)
        shown["excerpt"] = masked_excerpt(case_text, row["start"], row["end"], spans)
        transitions.append(shown)
    return {
        "case_id": case_id,
        "interpretation_kind": INTERPRETATION_KIND,
        "interpretation_note": INTERPRETATION_NOTE,
        "computed_from": "case_text",
        "platforms_used": _as_platform_list(platforms_used),
        "mention_order_is_not_a_pathway": True,
        "co_occurrence_is_not_a_transition": True,
        "platform_events": analyzed["platform_events"],
        "transitions": transitions,
    }


def cohort_transition_view(
    cases: Sequence[Dict[str, Any]],
    specs: Sequence[Tuple[str, str]],
    footer_patterns: Sequence[re.Pattern],
    mega_strict: re.Pattern,
    mega_name: re.Pattern,
    mega_context: re.Pattern,
) -> Dict[str, Any]:
    """Stated edges across cases. A case with only co-occurrence contributes no edge."""
    edges: Dict[Tuple[str, str], Dict[str, Any]] = {}
    n_with = 0
    for case in cases:
        view = case_transition_view(
            str(case.get("id") or ""),
            case.get("case_text") or "",
            case.get("platforms_used"),
            case.get("spans") or [],
            specs, footer_patterns, mega_strict, mega_name, mega_context,
        )
        if view["transitions"]:
            n_with += 1
        for row in view["transitions"]:
            key = (row["from"], row["to"])
            edge = edges.get(key)
            if edge is None:
                edge = {
                    "from": row["from"],
                    "to": row["to"],
                    "basis": "stated",
                    "case_ids": [],
                    "example_case_id": view["case_id"],
                    "example_excerpt": row["excerpt"],
                }
                edges[key] = edge
            if view["case_id"] not in edge["case_ids"]:
                edge["case_ids"].append(view["case_id"])
    edge_rows = []
    for edge in edges.values():
        edge["case_ids"] = sorted(edge["case_ids"])
        edge["n_cases"] = len(edge["case_ids"])
        edge_rows.append(edge)
    edge_rows.sort(key=lambda row: (-row["n_cases"], row["from"], row["to"]))
    n_found = len(cases)
    return {
        "interpretation_kind": INTERPRETATION_KIND,
        "interpretation_note": INTERPRETATION_NOTE,
        "computed_from": "case_text",
        "co_occurrence_is_not_a_transition": True,
        "mention_order_is_not_a_pathway": True,
        "n_found": n_found,
        "n_with_stated_transition": n_with,
        "n_without_stated_transition": n_found - n_with,
        "edges": edge_rows,
    }
