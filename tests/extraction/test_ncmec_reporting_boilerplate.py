"""Regression tests for ignoring NCMEC in reader-facing reporting advice (#380)."""

from caselinker.processing.agency_context_gate import apply_agency_context_gate
from caselinker.processing.pattern.pattern_processing import extract_investigation_info


def test_reporting_advice_alone_does_not_record_ncmec() -> None:
    for text in (
        "Investigators conducted an investigation. Report tips to NCMEC at 1-800-555-0100.",
        "The investigation continues. To report suspected child exploitation, call NCMEC at 1-800-843-5678.",
        "The investigation led to charges. For more information on online safety, visit the National Center for Missing and Exploited Children at www.missingkids.org.",
        "The investigation is ongoing. If you have any information, contact NCMEC or visit missingkids.org.",
        "The investigation is ongoing. Suspected exploitation may be reported to the National Center for Missing & Exploited Children at 1-800-843-5678.",
        "Detectives conducted an investigation and arrested the suspect. Any information should be immediately reported to the National Center for Missing & Exploited Children.",
        "The defendant was charged.\nTo report suspected child exploitation,\ncall NCMEC at 1-800-843-5678.\n\nThe investigation continues.",
    ):
        info = extract_investigation_info({"case_text": text})
        assert info is not None
        assert "NCMEC" not in info["agencies"], text


def test_lowercase_to_report_in_substantive_sentence_is_kept() -> None:
    text = "FBI investigators led the investigation after NCMEC contacted the police to report a case involving a minor."
    info = extract_investigation_info({"case_text": text})
    assert info is not None
    assert "NCMEC" in info["agencies"]


def test_agency_context_gate_rejects_ncmec_reporting_advice_only() -> None:
    boilerplate_text = (
        "The investigation is ongoing.\n"
        "Suspected exploitation may be reported to the\n"
        "National Center for Missing & Exploited Children at 1-800-843-5678."
    )
    kept, log = apply_agency_context_gate(
        "case_ncmec_boilerplate",
        boilerplate_text,
        ["NCMEC", "FBI"],
    )
    assert "NCMEC" not in kept
    assert "FBI" in kept
    rejected = {entry["label"]: entry for entry in log["rejected"]}
    assert "NCMEC" in rejected
    assert rejected["NCMEC"]["reason"] == "ncmec_reporting_boilerplate"

    substantive_text = "NCMEC contacted the police to report a case."
    kept_sub, _log_sub = apply_agency_context_gate(
        "case_ncmec_substantive",
        substantive_text,
        ["NCMEC", "FBI"],
    )
    assert "NCMEC" in kept_sub
    assert "FBI" in kept_sub


def test_substantive_ncmec_mention_is_kept() -> None:
    text = "Detectives received a CyberTip from NCMEC."
    info = extract_investigation_info({"case_text": text})
    assert info is not None
    assert "NCMEC" in info["agencies"]


def test_substantive_ncmec_mention_is_kept_alongside_reporting_advice() -> None:
    text = (
        "Detectives received a CyberTip from NCMEC. "
        "Report tips to NCMEC at 1-800-555-0100."
    )
    info = extract_investigation_info({"case_text": text})
    assert info is not None
    assert "NCMEC" in info["agencies"]


def test_full_ncmec_name_in_investigative_sentence_is_kept() -> None:
    text = (
        "The investigation began after the National Center for Missing and Exploited "
        "Children forwarded a report to local police. "
        "For more information, visit missingkids.org."
    )
    info = extract_investigation_info({"case_text": text})
    assert info is not None
    assert "NCMEC" in info["agencies"]
