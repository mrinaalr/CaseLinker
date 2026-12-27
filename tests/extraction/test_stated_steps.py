"""Search warrants, device seizures, forensic exams, and imposed supervised release.

The device span is the noun. A name between "seized" and that noun is not stored.
A prison term in the same sentence is not a supervised-release term. "faces" and
"up to" stay out. Every person here is made up.
"""

from __future__ import annotations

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


def test_a_search_warrant_wrapped_across_lines_is_still_found():
    text = "Agents executed a search\nwarrant at the Brambleton house."
    res = resolve(collect_assertions(text, case_id="wrap_sw", use_spacy=False), text=text)
    assert res["investigative_steps"]["final_value"]["search_warrant"] is True


def test_supervised_release_wrapped_across_lines_is_still_found():
    text = "Brambleton was sentenced to 10 years of supervised\nrelease."
    res = resolve(collect_assertions(text, case_id="wrap_sr", use_spacy=False), text=text)
    assert res["supervised_release"]["final_value"]["terms"] == ["10 years"]
