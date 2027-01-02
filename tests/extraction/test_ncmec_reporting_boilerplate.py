"""Regression tests for ignoring NCMEC in reader-facing reporting advice (#380)."""

from caselinker.processing.pattern.pattern_processing import extract_investigation_info


def test_reporting_advice_alone_does_not_record_ncmec() -> None:
    for text in (
        "Investigators conducted an investigation. Report tips to NCMEC at 1-800-555-0100.",
        "The investigation continues. To report suspected child exploitation, call NCMEC at 1-800-843-5678.",
        "The investigation led to charges. For more information on online safety, visit the National Center for Missing and Exploited Children at www.missingkids.org.",
        "The investigation is ongoing. If you have any information, contact NCMEC or visit missingkids.org.",
    ):
        info = extract_investigation_info({"case_text": text})
        assert info is not None
        assert "NCMEC" not in info["agencies"], text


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
