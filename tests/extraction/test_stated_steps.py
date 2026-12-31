"""Search warrants, device seizures, forensic exams, and imposed supervised release.

The device span is the noun. A name between "seized" and that noun is not stored.
A prison term in the same sentence is not a supervised-release term. "faces" and
"up to" stay out. Every person here is made up.
"""

from __future__ import annotations

import pytest

from caselinker.processing.field_assertions.assertions import collect_assertions, resolve

TEXT = (
    "The court imposed lifetime supervised release. "
    "Agents executed a search warrant at the house. "
    "Officers seized Brambleton laptop from the desk. "
    "A cell phone was seized the same day. "
    "A forensic examination followed. "
    "Brambleton was sentenced to 5 years in prison and 10 years of supervised release. "
    "He faces up to 20 years of supervised release on another count."
)


def _resolved():
    assertions = collect_assertions(TEXT, case_id="stated_steps", use_spacy=False)
    return assertions, resolve(assertions, text=TEXT)


def test_the_four_facts_resolve_without_the_name_or_the_prison_term_or_the_ceiling():
    assertions, res = _resolved()
    steps = res["investigative_steps"]["final_value"]
    release = res["supervised_release"]["final_value"]
    assert steps["search_warrant"] is True
    assert steps["forensic_exam"] is True
    assert steps["device_seizure"] is True
    assert steps["devices"] == ["cell phone", "laptop"]
    assert release["terms"] == ["10 years", "life"]
    assert release["life"] is True
    stored = [a for a in assertions if a["field"] in ("investigative_steps", "supervised_release") and a["span_ok"]]
    assert {a["span_text"] for a in stored if a["role"] == "device"} == {"laptop", "cell phone"}
    blob = repr(steps) + repr(release) + repr([(a["value"], a["span_text"]) for a in stored])
    assert "Brambleton" not in blob
    assert "5 years" not in release["terms"]
    assert "20 years" not in release["terms"]


def test_a_span_wider_than_the_device_noun_does_not_pass_the_gate():
    from caselinker.processing.field_assertions.assertions import gate_assertion

    start = TEXT.index("seized Brambleton laptop")
    end = start + len("seized Brambleton laptop")
    gated = gate_assertion(TEXT, {
        "field": "investigative_steps", "method": "regex", "value": "laptop", "role": "device",
        "span_start": start, "span_end": end, "confidence": 0.75,
    })
    assert gated["span_ok"] == 0
    assert gated["span_text"] is None


def test_reresolve_appends_the_new_fields():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "run" / "reresolve_assertions.py"
    spec = importlib.util.spec_from_file_location("reresolve_stated_steps", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fresh = module._new_detected([], TEXT)
    fields = {a["field"] for a in fresh}
    assert "investigative_steps" in fields
    assert "supervised_release" in fields
    assert all(a["span_ok"] for a in fresh if a["field"] in fields)


def test_search_warrant_with_a_line_break_between_words_is_detected():
    from caselinker.processing.pattern.assertion_patterns import investigative_step_assertions

    assertions = investigative_step_assertions("Police served a search\nwarrant.")

    assert [a["value"] for a in assertions] == ["search_warrant"]


def test_supervised_release_with_a_line_break_between_words_is_detected_before_and_after_term():
    from caselinker.processing.pattern.assertion_patterns import supervised_release_assertions

    assertions = supervised_release_assertions(
        "He received 10 years of supervised\nrelease. "
        "The order imposed supervised\nrelease for 5 years."
    )

    assert [a["value"] for a in assertions] == ["10 years", "5 years"]


def _terms(text):
    """Terms after detection and the gate, the way a case is stored."""
    res = resolve(collect_assertions(text, case_id="supervised_release", use_spacy=False), text=text)
    return (res["supervised_release"]["final_value"] or {}).get("terms", [])


@pytest.mark.parametrize("phrase", [
    "a lifetime of supervised release",
    "a lifetime\nof supervised\nrelease",
    "a lifetime term of supervised release",
    "a life-term of supervised release",
    "a lifetime period of supervised release",
    "a life term of federal supervised release",
    "lifetime supervised release",
    "supervised release for life",
    "supervised release for a period of life",
    "supervised release for the rest of his life",
    "supervised release for the remainder of his natural life",
])
def test_every_wording_of_an_imposed_lifetime_term_is_life(phrase):
    assert _terms(f"Brambleton was sentenced to 30 years in prison, followed by {phrase}.") == ["life"]


def test_a_life_spent_on_supervised_release_is_life():
    assert _terms("The court also sentenced Brambleton to spend the rest of his life on supervised release.") == ["life"]


@pytest.mark.parametrize("text", [
    # the cue is far from the term: the check has to read the whole sentence
    "Brambleton faces 15 to 30 years in federal prison, a $250,000 fine, a $5,000 special assessment, and a lifetime of supervised release.",
    "The maximum potential penalties are 35 years in prison, a $750,000 fine, and supervised release for life.",
    "If convicted, Brambleton will be sentenced to 10 years in prison and lifetime supervised release.",
    "The penalties are five years to a life term of supervised release.",
    "The charge calls for supervised release of five years to life.",
    "Brambleton could be placed on supervised release for life.",
    "Under the plea agreement, the parties recommend 10 years in prison followed by 15 years of supervised release.",
    "Receipt carries a mandatory minimum of 15 years in prison and five years of supervised release.",
    "The charge brings a $250,000 fine, or both, and not less than five years of supervised release.",
    # the sentence before says the penalty is only possible, and nobody has been sentenced
    "Brambleton faces up to 20 years in prison. Upon his release, he will be subject to five years of supervised release.",
    # a term that was running before this case
    "Brambleton admitted the offense while serving a lifetime of supervised release for prior convictions.",
])
def test_a_possible_penalty_or_an_earlier_term_is_not_stored(text):
    assert _terms(text) == []


@pytest.mark.parametrize("text, terms", [
    ("Brambleton was sentenced to 15 years in prison, the mandatory minimum sentence, to be followed by 20 years of supervised release.", ["20 years"]),
    ("Brambleton was sentenced to the statutory maximum of 30 years in prison followed by a lifetime of supervised release.", ["life"]),
    ("Brambleton was sentenced to 30 years in prison without the possibility of parole followed by 10 years of supervised release.", ["10 years"]),
    ("Brambleton was sentenced May 10 to 13 years in prison and ten years of supervised release.", ["ten years"]),
    ("Brambleton will also be ordered to register as a sex offender and must serve five years of supervised release.", ["five years"]),
    ("Brambleton was sentenced to 10 years. The crime carries up to 20 years in prison. Upon release, he will be on supervised release for life.", ["life"]),
])
def test_an_imposed_term_survives_the_words_of_a_penalty_nearby(text, terms):
    assert _terms(text) == terms


def test_the_gate_rejects_a_lifetime_span_that_is_only_possible():
    from caselinker.processing.field_assertions.assertions import gate_assertion

    phrase = "lifetime of supervised release"
    for text, ok in ((f"Brambleton faces 30 years in prison, a $250,000 fine, a $5,000 assessment, and a {phrase}.", 0),
                     (f"Brambleton was sentenced to 30 years in prison and a {phrase}.", 1)):
        start = text.index(phrase)
        gated = gate_assertion(text, {"field": "supervised_release", "method": "regex", "value": "life", "role": "imposed",
                                      "span_start": start, "span_end": start + len(phrase), "confidence": 0.8})
        assert gated["span_ok"] == ok
