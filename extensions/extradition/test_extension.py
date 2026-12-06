"""extradition: the word is kept when a made-up release states it."""
from caselinker_mcp import repair_expand

SAMPLE = "He was extradited from another state to face the charge in a made-up court."
PHRASE = "extradited"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("extradition", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
