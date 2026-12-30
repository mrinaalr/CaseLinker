"""registration_ordered: an order to register is kept. A prior registration is not this phrase."""
from caselinker_mcp import repair_expand

SAMPLE = "He was ordered to register as a sex offender. He had been a registered sex offender before this case."
PHRASE = "ordered to register as a sex offender"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("registration_ordered", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS


def test_detector_finds_additional_registration_wording():
    samples = [
        ("He will be a Tier III sex offender upon his release.", "will be a Tier III sex offender"),
        ("He must also register as a sex offender.", "must also register as a sex offender"),
        ("He will have to register as a sex offender.", "will have to register as a sex offender"),
        ("He will also have to register as a sex offender.", "will also have to register as a sex offender"),
        ("The court ordered him to register as a sex offender.", "ordered him to register as a sex offender"),
        ("He is required\nto register as a sex offender.", "required\nto register as a sex offender"),
    ]
    for text, phrase in samples:
        out = repair_expand.rehearse_extension("registration_ordered", [{"case_id": "s", "text": text}])
        assert out["errors"] == []
        start = text.index(phrase)
        assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == [[start, start + len(phrase)]]


def test_detector_skips_undecided_registration():
    for text in [
        "He would be required to register if found guilty.",
        "He would\nbe required to register if convicted.",
        "If convicted, John Doe will have to register as a sex offender.",
    ]:
        out = repair_expand.rehearse_extension("registration_ordered", [{"case_id": "s", "text": text}])
        assert out["errors"] == []
        assert out["kept"] == []
