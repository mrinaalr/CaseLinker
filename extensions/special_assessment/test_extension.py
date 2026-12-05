"""special_assessment: the imposed amount is kept. A statutory ceiling is not."""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was ordered to pay a $100 special assessment. "
    "The statute carries a maximum special assessment of $200."
)
PHRASE = "$100"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("special_assessment", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
    assert out["kept"][0]["value"] == 100
