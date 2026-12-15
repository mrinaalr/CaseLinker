"""supervised_release: a term of supervised release stated as imposed.

Admitted as the supervised_release field. The pipeline keeps a duration only when
it is the supervised-release term, and it also keeps a lifetime term. This file
is the rehearsal copy.
"""
import re

import caselinker.processing.field_assertions.span_gate as span_gate

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"supervised_release": "duration"}

_NOT_IMPOSED = re.compile(r"\b(?:faces?|facing|up to|carries|carry|carrying|maximum)\b", re.IGNORECASE)


def _statutory(text, start):
    return _NOT_IMPOSED.search(text[max(0, start - 50):start]) is not None


def detect_supervised_release(ctx):
    out = []
    text = ctx.text
    for m in span_gate.DURATION_RE.finditer(text):
        if _statutory(text, m.start()):
            continue
        window = text[max(0, m.start() - 40):m.end() + 40]
        if not re.search(r"supervised release", window, re.IGNORECASE):
            continue
        if not span_gate.DURATION_RE.fullmatch(text[m.start():m.end()].strip()):
            continue
        out.append({"field": "supervised_release", "role": "imposed",
                    "span_start": m.start(), "span_end": m.end(), "confidence": 0.75})
    return out
