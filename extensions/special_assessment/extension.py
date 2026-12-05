"""special_assessment: a special assessment amount stated as imposed. Rehearsal only."""
import re

import caselinker.processing.field_assertions.span_gate as span_gate

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"special_assessment": "money"}

_NEAR = re.compile(r"special assessment|\bJVTA\b|\bAVAA\b", re.IGNORECASE)

_NOT_IMPOSED = re.compile(r"\b(?:faces?|facing|up to|carries|carry|carrying|maximum)\b", re.IGNORECASE)


def _statutory(text, start):
    return _NOT_IMPOSED.search(text[max(0, start - 50):start]) is not None


def detect_special_assessment(ctx):
    out = []
    text = ctx.text
    for m in span_gate.MONEY_RE.finditer(text):
        if _statutory(text, m.start()):
            continue
        window = text[max(0, m.start() - 50):m.end() + 50]
        if not _NEAR.search(window):
            continue
        if not span_gate.MONEY_RE.fullmatch(text[m.start():m.end()].strip()):
            continue
        out.append({"field": "special_assessment", "role": "imposed",
                    "span_start": m.start(), "span_end": m.end(), "confidence": 0.8})
    return out
