"""registration_ordered: an order to register is kept. A prior registration is not this phrase."""
from caselinker_mcp import repair_expand

SAMPLE = "He was ordered to register as a sex offender. He had been a registered sex offender before this case."
PHRASE = "ordered to register as a sex offender"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("registration_ordered", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
