"""fine_imposed: a fine stated as imposed, not a special assessment. Rehearsal only."""
import re

import caselinker.processing.field_assertions.span_gate as span_gate

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"fine_imposed": "money"}

_NOT_IMPOSED = re.compile(r"\b(?:faces?|facing|up to|carries|carry|carrying|maximum)\b", re.IGNORECASE)


def _statutory(text, start):
    return _NOT_IMPOSED.search(text[max(0, start - 50):start]) is not None


def detect_fine_imposed(ctx):
    out = []
    text = ctx.text
    for m in span_gate.MONEY_RE.finditer(text):
        if _statutory(text, m.start()):
            continue
        window = text[max(0, m.start() - 24):m.end() + 24]
        if re.search(r"special assessment", window, re.IGNORECASE):
            continue
        if not re.search(r"\b(?:fined|fines?)\b", window, re.IGNORECASE):
            continue
        if not span_gate.MONEY_RE.fullmatch(text[m.start():m.end()].strip()):
            continue
        out.append({"field": "fine_imposed", "role": "imposed",
                    "span_start": m.start(), "span_end": m.end(), "confidence": 0.75})
    return out
