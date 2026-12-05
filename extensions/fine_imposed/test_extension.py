"""fine_imposed: an imposed fine is kept. A special assessment and a statutory ceiling are not."""
from caselinker_mcp import repair_expand

SAMPLE = (
    "He was fined $5,000 and ordered to pay a $100 special assessment. "
    "Each count carries a maximum fine of $250,000."
)
PHRASE = "$5,000"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("fine_imposed", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS
    assert out["kept"][0]["value"] == 5000
