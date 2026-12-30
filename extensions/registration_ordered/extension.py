"""registration_ordered: an order to register as a sex offender in this case. Rehearsal only."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"registration_ordered": "literal"}

_PATTERN = re.compile(
    r"(?<!would\sbe\s)\b(?:"
    r"(?:must\s+(?:also\s+)?register|will\s+(?:(?:also|now)\s+)?have\s+to\s+register|required\s+to\s+register|"
    r"ordered\s+(?:(?:him|her|them|the\s+defendant|defendant)\s+)?to\s+register)"
    r"(?:\s+as\s+a\s+sex\s+offender)?|"
    r"will\s+be\s+a\s+Tier\s+(?:I{1,3}|[123])\s+sex\s+offender"
    r")\b",
    re.IGNORECASE,
)
_UNDETERMINED_PREFIX = re.compile(
    r"\b(?:would|could|may|might)\s+(?:also\s+)?be\s+$|"
    r"\bif\s+(?:\w+\s+){0,3}?(?:convicted|found\s+guilty)\b[^.]*$",
    re.IGNORECASE,
)


def detect_registration_ordered(ctx):
    return [
        {"field": "registration_ordered", "role": "ordered", "span_start": m.start(), "span_end": m.end(),
         "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
        and not _UNDETERMINED_PREFIX.search(ctx.text[max(0, m.start() - 120):m.start()])
    ]
