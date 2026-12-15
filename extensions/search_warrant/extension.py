"""search_warrant: a stated search warrant.

Admitted as investigative_steps.search_warrant. This file is the rehearsal copy.
"""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"search_warrant": "literal"}

_PATTERN = re.compile(r"\bsearch warrants?\b", re.IGNORECASE)


def detect_search_warrant(ctx):
    return [
        {"field": "search_warrant", "role": "stated", "span_start": m.start(), "span_end": m.end(), "confidence": 0.8}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
