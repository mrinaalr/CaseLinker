"""prison_term: an imposed prison term is kept. Supervised release and a statutory ceiling are not."""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was sentenced to 10 years in prison and 5 years of supervised release. "
    "He faces up to 20 years in prison on another count."
)
PHRASE = "10 years"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("prison_term", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
