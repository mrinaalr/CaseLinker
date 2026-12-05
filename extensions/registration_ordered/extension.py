"""registration_ordered: an order to register as a sex offender in this case. Rehearsal only."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"registration_ordered": "literal"}

_PATTERN = re.compile(
    r"\b(?:must register|required to register|ordered to register)(?:\s+as\s+a\s+sex\s+offender)?\b",
    re.IGNORECASE,
)


def detect_registration_ordered(ctx):
    return [
        {"field": "registration_ordered", "role": "ordered", "span_start": m.start(), "span_end": m.end(),
         "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
