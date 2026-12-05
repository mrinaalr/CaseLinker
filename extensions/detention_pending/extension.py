"""detention_pending: detention pending trial or sentencing. Rehearsal only until the maintainer admits it."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"detention_pending": "literal"}

_PATTERN = re.compile(
    r"\b(?:ordered\s+)?(?:detained|remanded|held)\s+pending\s+(?:trial|sentencing)\b"
    r"|\bheld\s+without\s+(?:bail|bond)\b"
    r"|\bremanded\s+(?:in|into)\s+custody\b",
    re.IGNORECASE,
)


def detect_detention_pending(ctx):
    return [
        {"field": "detention_pending", "role": "stated", "span_start": m.start(), "span_end": m.end(),
         "confidence": 0.75}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
