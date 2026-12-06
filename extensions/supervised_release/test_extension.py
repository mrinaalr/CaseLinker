"""supervised_release: an imposed term is kept. A statutory ceiling is not."""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was sentenced to 5 years of supervised release. "
    "The charge carries a maximum of 3 years of supervised release."
)
PHRASE = "5 years"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("supervised_release", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
    assert out["kept"][0]["value"]
