"""lifetime_supervision: lifetime supervised release the release states as imposed. Rehearsal only."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"lifetime_supervision": "literal"}

_PATTERN = re.compile(
    r"\blifetime supervised release\b|\bsupervised release for life\b|\blife term of supervised release\b",
    re.IGNORECASE,
)
_NOT_IMPOSED = re.compile(r"\b(?:faces?|facing|up to|carries|carry|carrying|maximum)\b", re.IGNORECASE)


def detect_lifetime_supervision(ctx):
    out = []
    for m in _PATTERN.finditer(ctx.text):
        if m.end() - m.start() > 80:
            continue
        if _NOT_IMPOSED.search(ctx.text[max(0, m.start() - 50):m.start()]):
            continue
        out.append({"field": "lifetime_supervision", "role": "imposed",
                    "span_start": m.start(), "span_end": m.end(), "confidence": 0.8})
    return out
