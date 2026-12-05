"""detention_pending: pending detention is kept in a made-up release."""
from caselinker_mcp import repair_expand

SAMPLE = "The court ordered detained pending trial a man from a made-up town."
PHRASE = "ordered detained pending trial"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("detention_pending", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
