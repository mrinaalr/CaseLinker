"""forensic_exam: the detector finds the examination in a made-up release and the gate keeps it."""
from caselinker_mcp import repair_expand

SAMPLE = "A forensic examination of the laptop followed the arrest in a made-up town."
PHRASE = "forensic examination"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("forensic_exam", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
