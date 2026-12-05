"""device_seizure: the detector finds a seized device in a made-up release and the gate keeps it."""
from caselinker_mcp import repair_expand

SAMPLE = "Officers seized a laptop during the arrest. A phone was later returned."
PHRASE = "seized a laptop"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("device_seizure", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
