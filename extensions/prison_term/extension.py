"""prison_term: a prison term stated as imposed, not a supervised-release term. Rehearsal only."""
import re

import caselinker.processing.field_assertions.span_gate as span_gate

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"prison_term": "duration"}

_NOT_IMPOSED = re.compile(r"\b(?:faces?|facing|up to|carries|carry|carrying|maximum)\b", re.IGNORECASE)


def _statutory(text, start):
    return _NOT_IMPOSED.search(text[max(0, start - 50):start]) is not None


def detect_prison_term(ctx):
    out = []
    text = ctx.text
    for m in span_gate.DURATION_RE.finditer(text):
        if _statutory(text, m.start()):
            continue
        after = text[m.end():m.end() + 24]
        if re.search(r"supervised", after, re.IGNORECASE):
            continue
        if not re.search(r"\b(?:prison|imprisonment)\b", after, re.IGNORECASE):
            continue
        if not span_gate.DURATION_RE.fullmatch(text[m.start():m.end()].strip()):
            continue
        out.append({"field": "prison_term", "role": "imposed",
                    "span_start": m.start(), "span_end": m.end(), "confidence": 0.7})
    return out
