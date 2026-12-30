"""forfeiture_ordered: a forfeiture the release says was ordered or agreed. Rehearsal only."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"forfeiture_ordered": "literal"}

_PATTERN = re.compile(
    r"\b(?:"
    r"(?:ordered|agreed)\s+(?:(?:him|her|them|the\s+defendant|defendant)\s+)?to\s+forfeit|"
    r"consented\s+to\s+(?:the\s+)?forfeiture|"
    r"must\s+(?:also\s+)?forfeit|"
    r"will\s+(?:also\s+)?be\s+required\s+to\s+forfeit|"
    r"ordered\s+forfeiture\s+of|"
    r"entered\s+an\s+order\s+forfeiting|"
    r"also\s+forfeited"
    r")\b",
    re.IGNORECASE,
)


def detect_forfeiture_ordered(ctx):
    return [
        {"field": "forfeiture_ordered", "role": "ordered", "span_start": m.start(), "span_end": m.end(),
         "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
