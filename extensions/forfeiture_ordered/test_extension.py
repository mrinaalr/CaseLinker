"""forfeiture_ordered: an ordered forfeiture is kept. A bare use of the word is not."""
from caselinker_mcp import repair_expand

SAMPLE = "He agreed to forfeit the devices. The release also said criminals forfeit their freedom."
PHRASE = "agreed to forfeit"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("forfeiture_ordered", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
