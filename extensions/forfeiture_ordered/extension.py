"""forfeiture_ordered: a forfeiture the release says was ordered or agreed. Rehearsal only."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"forfeiture_ordered": "literal"}

_PATTERN = re.compile(r"\b(?:ordered|agreed)\s+to\s+forfeit\b", re.IGNORECASE)


def detect_forfeiture_ordered(ctx):
    return [
        {"field": "forfeiture_ordered", "role": "ordered", "span_start": m.start(), "span_end": m.end(),
         "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
