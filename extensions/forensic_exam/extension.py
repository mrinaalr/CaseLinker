"""forensic_exam: a forensic examination the release states. Rehearsal only until the maintainer admits it."""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"forensic_exam": "literal"}

_PATTERN = re.compile(
    r"\bforensic(?:al)?\s+(?:examinations?|exams?|analyses|analysis|imaging)\b",
    re.IGNORECASE,
)


def detect_forensic_exam(ctx):
    return [
        {"field": "forensic_exam", "role": "stated", "span_start": m.start(), "span_end": m.end(), "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
