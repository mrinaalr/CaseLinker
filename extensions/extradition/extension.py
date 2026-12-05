"""extradition: the release states an extradition. Rehearsal only until the maintainer admits it."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"extradition": "literal"}

_PATTERN = re.compile(r"\bextradit(?:ed|ion)\b", re.IGNORECASE)


def detect_extradition(ctx):
    return [
        {"field": "extradition", "role": "stated", "span_start": m.start(), "span_end": m.end(), "confidence": 0.7}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
