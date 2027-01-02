"""Regression tests for statutory maximum exposure wording (#375)."""

from caselinker.processing.field_assertions.span_gate import sentence_kind
from caselinker.processing.pattern.pattern_processing import extract_prosecution_outcome

_EXPOSURE_CASES = [
    (
        "The law provides for a maximum total sentence of 20 years in prison, "
        "a fine of $250,000, or both.",
        "20 years",
    ),
    (
        "The law provides for a total sentence of 10 years in prison.",
        "10 years",
    ),
    (
        "In the event of a conviction, the maximum potential penalties are "
        "35 years imprisonment.",
        "35 years",
    ),
]


def test_statutory_maximum_wording_is_not_stored_as_sentence() -> None:
    for text, _duration in _EXPOSURE_CASES:
        outcome = extract_prosecution_outcome({"case_text": text})
        assert outcome is None or not outcome.get("sentences"), (text, outcome)


def test_statutory_maximum_wording_is_exposure_in_span_gate() -> None:
    for text, duration in _EXPOSURE_CASES:
        start = text.index(duration)
        end = start + len(duration)
        assert sentence_kind(text, start, end) == "exposure", text


def test_imposed_statutory_maximum_remains_imposed() -> None:
    for text, duration in (
        ("Doe was sentenced to 20 years today, the statutory maximum for the offense.", "20 years"),
        ("Doe was sentenced to the maximum penalty of 10 years in prison.", "10 years"),
        ("Doe was sentenced to maximum prison time of 7 years.", "7 years"),
    ):
        outcome = extract_prosecution_outcome({"case_text": text})
        assert outcome is not None and duration in (outcome.get("sentences") or []), (text, outcome)

        start = text.index(duration)
        end = start + len(duration)
        assert sentence_kind(text, start, end) == "imposed", text
