"""forfeiture_ordered: an ordered forfeiture is kept. A bare use of the word is not."""
from caselinker_mcp import repair_expand

SAMPLE = "He agreed to forfeit the devices. The release also said criminals forfeit their freedom."
PHRASE = "agreed to forfeit"
EXPECTED_SPANS = [[SAMPLE.index(PHRASE), SAMPLE.index(PHRASE) + len(PHRASE)]]


def test_detector_finds_the_value_and_the_gate_keeps_it():
    out = repair_expand.rehearse_extension("forfeiture_ordered", [{"case_id": "sample", "text": SAMPLE}])
    assert out["errors"] == []
    assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == EXPECTED_SPANS


def test_detector_finds_additional_forfeiture_wording():
    samples = [
        ("He consented to the forfeiture of his devices.", "consented to the forfeiture"),
        ("He must forfeit his laptop.", "must forfeit"),
        ("He will be required to forfeit devices used in the offense.", "will be required to forfeit"),
        ("The court ordered him to forfeit the phone.", "ordered him to forfeit"),
        ("The judge ordered forfeiture of the hard drive.", "ordered forfeiture of"),
        ("The court entered an order forfeiting the computer.", "entered an order forfeiting"),
        ("He also forfeited several electronic devices.", "also forfeited"),
    ]
    for text, phrase in samples:
        out = repair_expand.rehearse_extension("forfeiture_ordered", [{"case_id": "s", "text": text}])
        assert out["errors"] == []
        start = text.index(phrase)
        assert [[a["span_start"], a["span_end"]] for a in out["kept"]] == [[start, start + len(phrase)]]


def test_detector_skips_undecided_forfeiture_request():
    text = "Prosecutors are asking that he be required to forfeit an iPad."
    out = repair_expand.rehearse_extension("forfeiture_ordered", [{"case_id": "s", "text": text}])
    assert out["errors"] == []
    assert out["kept"] == []
