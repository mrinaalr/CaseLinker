"""search_warrant: the detector finds the phrase in a made-up release and the gate keeps it."""
from caselinker_mcp import repair_expand

SAMPLE = "Agents executed a search warrant at a house in a made-up town. A later search of the yard found nothing."
EXPECTED_SPANS = [[SAMPLE.index("search warrant"), SAMPLE.index("search warrant") + len("search warrant")]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("search_warrant", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
    assert [a["role"] for a in out["kept"]] == ["stated"]
