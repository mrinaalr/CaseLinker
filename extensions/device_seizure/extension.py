"""device_seizure: a device the release says was seized.

Admitted as investigative_steps.device_seizure. The stored span is the device noun.
This file is the rehearsal copy.
"""
import re

DOCUMENT_KINDS = ("press_release",)
FIELDS = {"device_seizure": "literal"}

_DEVICE = r"computers?|laptops?|phones?|cellphones?|cell phones?|devices?|hard drives?|tablets?"
_PATTERN = re.compile(
    rf"\b(?:seized|confiscated)(?:\s+\w+){{0,4}}\s+(?:{_DEVICE})\b"
    rf"|\b(?:{_DEVICE})(?:\s+\w+){{0,4}}\s+(?:was|were)\s+(?:seized|confiscated)\b",
    re.IGNORECASE,
)


def detect_device_seizure(ctx):
    return [
        {"field": "device_seizure", "role": "stated", "span_start": m.start(), "span_end": m.end(), "confidence": 0.75}
        for m in _PATTERN.finditer(ctx.text)
        if m.end() - m.start() <= 80
    ]
