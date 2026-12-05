"""lifetime_supervision: an imposed lifetime term is kept, and a statutory ceiling is not."""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was sentenced to lifetime supervised release. "
    "Another count carries a maximum of lifetime supervised release."
)
PHRASE = "lifetime supervised release"
start = SAMPLE.index(PHRASE)
EXPECTED_SPANS = [[start, start + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("lifetime_supervision", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
    assert [a["role"] for a in out["kept"]] == ["imposed"]
