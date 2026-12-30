"""Extractor mistakes a reingest would otherwise store again.

"online" had to sit next to "investigation", a CyberTip is not primary type
unknown, and a Project Safe Childhood footer is not a charge.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PATTERN = ROOT / "src" / "processing" / "pattern"
for p in (ROOT / "src" / "processing", PATTERN):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

_spec = importlib.util.spec_from_file_location("pattern_processing", PATTERN / "pattern_processing.py")
proc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proc)

_tspec = importlib.util.spec_from_file_location("temporal_tags", PATTERN / "temporal_tags.py")
tt = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(tt)


def test_online_must_sit_near_investigation():
    far = (
        "The defendant used an online account. "
        "Months later a federal investigation began."
    )
    info = proc.extract_investigation_info({"case_text": far})
    assert "online" not in (info or {}).get("types", [])

    near = "Following an online investigation, prosecutors announced the charges."
    info = proc.extract_investigation_info({"case_text": near})
    assert "online" in info["types"]


def test_cybertip_is_not_stored_as_unknown():
    text = (
        "NCMEC referred a CyberTip about the account. "
        "The investigation later identified the account holder."
    )
    info = proc.extract_investigation_info({"case_text": text})
    assert "cybertip" in info["types"]
    assert "unknown" not in info["types"]
    assert info["type"] == "cybertip"


def test_footer_is_not_a_charge():
    footer = (
        "This case was brought as part of Project Safe Childhood, a nationwide initiative "
        "to combat the growing epidemic of child sexual exploitation and abuse. "
        "The Child Exploitation and Obscenity Section assisted."
    )
    assert proc._extract_prosecution_charges(footer) == []

    charged = "He was charged with sexual exploitation of a minor."
    labels = [c["charge"] for c in proc._extract_prosecution_charges(charged)]
    assert "sexual exploitation of a minor" in labels


def test_a_longer_charge_is_not_counted_again_as_its_shorter_phrase():
    text = "He was convicted of one count of possession of child pornography."
    labels = [c["charge"] for c in proc._extract_prosecution_charges(text)]
    assert "possession of child pornography" in " ".join(labels)
    assert labels.count("child pornography") == 0


@pytest.mark.parametrize("text, charge", [
    ("two counts of possession of child pornography before United States District Judge Ada Quill.", "possession of child pornography"),
    ("two counts of distribution of child pornography on February 5.", "distribution of child pornography"),
    ("two counts of rape in Quarry County Common Pleas Court.", "rape"),
    ("two counts of sexual exploitation of a minor and was sentenced to prison.", "sexual exploitation of a minor"),
    ("two counts of possession of child pornography announced United States Attorney Ada Quill.", "possession of child pornography"),
    ("two counts Sexual Abuse of a Minor.", "Sexual Abuse of a Minor"),
    ("two counts\npossession of child pornography.", "possession of child pornography"),
    ("two counts of sexual contact with a person who was under 13.", "sexual contact with a person who was under 13"),
    ("two counts of sexual assault against a child.", "sexual assault against a child"),
    ("two counts of failure to register as a sex offender.", "failure to register as a sex offender"),
])
def test_a_charge_ends_where_the_next_clause_starts(text, charge):
    assert {"count": 2, "charge": charge} in proc._extract_prosecution_charges(text)


@pytest.mark.parametrize("text", [
    "He pleaded guilty to two counts before United States District Judge Ada Quill.",
    "He was found guilty of both. Two counts on Tuesday.",
    "One Count\nAda Quill Marden",
    "Lying to a peace officer, one count\n\nSexual predators were arrested that week.",
    "Incest\nSix counts\nBestiality, a sex offense",
    "He is named in two counts of the federal indictment.",
])
def test_words_after_a_count_that_are_not_a_charge_are_left_out(text):
    assert proc._extract_prosecution_charges(text) == []


def test_a_charge_never_carries_a_person_of_the_release():
    charges = [{"count": 3, "charge": c} for c in (
        "possession of obscene matter Ada Quill of Marden", "possession of obscene matter and Quill", "Ada Quill", "sexual assault in the second degree")]
    assert [c["charge"] for c in proc.cut_charges_at_people(charges, ["Ada Quill", "Child Pornography"])] == [
        "possession of obscene matter", "possession of obscene matter", "sexual assault in the second degree"]


def test_counts_written_as_words_keep_their_number():
    spelled = "He was charged with five counts of sexual exploitation of a minor."
    assert proc._extract_prosecution_charges(spelled) == [
        {"count": 5, "charge": "sexual exploitation of a minor"}
    ]

    digits = "He was charged with 5 counts of sexual exploitation of a minor."
    assert proc._extract_prosecution_charges(digits) == [
        {"count": 5, "charge": "sexual exploitation of a minor"}
    ]

    two_charges = (
        "He was charged with two counts of possession of child pornography "
        "and 10 counts of sexual exploitation of a minor."
    )
    assert proc._extract_prosecution_charges(two_charges) == [
        {"count": 2, "charge": "possession of child pornography"},
        {"count": 10, "charge": "sexual exploitation of a minor"},
    ]

    each = "He faces two counts each of sexual exploitation of a minor."
    assert proc._extract_prosecution_charges(each) == [
        {"count": 2, "charge": "sexual exploitation of a minor"}
    ]

    # "nine" inside a hyphenated "ninety-nine" must not be read as a count of nine.
    hyphen = "He faces ninety-nine counts of sexual exploitation of a minor."
    assert 9 not in [c["count"] for c in proc._extract_prosecution_charges(hyphen)]


def test_one_city_is_not_multi_state():
    dc = "WASHINGTON — A man in Washington, D.C., pleaded guilty."
    assert "multi_state" not in proc.extract_topics({"case_text": dc})
    vegas = "The arrest was in Las Vegas."
    assert "multi_state" not in proc.extract_topics({"case_text": vegas})
    two = "The investigation ran through Texas and Florida."
    assert "multi_state" in proc.extract_topics({"case_text": two})


def test_a_conduct_year_in_the_lede_is_not_the_publication_year():
    text = "From 2010 he offended.\n\nMarch 3, 2024\n\nProsecutors announced the plea."
    assert tt.publication_year(text, tt.date_mentions(text), 2024) == 2024


def test_dateline_and_on_date_are_publication():
    dateline = "Hallie, Ky. — May 2, 2019\n\nProsecutors announced a plea."
    roles = {a["value"]: a["role"] for a in tt.temporal_assertions(dateline, [])}
    assert roles.get("2019-05-02") == "publication"

    lead = "On May 14, 2025, the office announced the sentence."
    roles = {a["value"]: a["role"] for a in tt.temporal_assertions(lead, [])}
    assert roles.get("2025-05-14") == "publication"


def test_dc_counts_once_however_often_it_is_named():
    twice = (
        "A man from Washington, D.C. was arrested. "
        "He had lived in Washington, D.C. for years."
    )
    assert "multi_state" not in proc.extract_topics({"case_text": twice})
    dateline = "WASHINGTON, D.C. — A man pleaded guilty in Washington, D.C. federal court."
    assert "multi_state" not in proc.extract_topics({"case_text": dateline})
    two_states = "WASHINGTON — He drove from Texas to Florida to meet the victim."
    assert "multi_state" in proc.extract_topics({"case_text": two_states})
    dc_and_state = "He drove from Washington, D.C. to Maryland."
    assert "multi_state" in proc.extract_topics({"case_text": dc_and_state})


def test_under_12_accepts_hyphens_plurals_and_word_ages():
    for text in (
        "The victim was a 10-year-old child.",
        "The victim was 10 years old.",
        "The victim was a 10 year old child.",
        "The victim was a six-year-old child.",
        "The images showed 3 to 5 year olds.",
    ):
        assert "under_12" in proc.extract_severity({"case_text": text}), text
    for text in ("The victim was a 12-year-old child.", "A twenty-six-year-old man was arrested."):
        assert "under_12" not in proc.extract_severity({"case_text": text}), text


def test_task_force_and_office_yearly_totals_are_not_case_victim_counts():
    for text in (
        "In 2024, the task force was involved in rescuing more than 45 child victims.",
        "In 2025, the Attorney General's office rescued 30 child victims.",
        "Since 2019, the ICAC task force has helped rescue 60 minor victims.",
        "Last year, the office identified more than 25 child victims.",
        "The task force was involved in rescuing 45 sexually exploited child victims.",
    ):
        assert proc.extract_victim_count({"case_text": text}) is None, text


def test_real_case_victim_counts_survive_alongside_agency_footer():
    assert proc.extract_victim_count(
        {"case_text": "Investigators identified 3 child victims in this case."}
    ) == 3
    assert proc.extract_victim_count(
        {"case_text": "The task force identified 3 child victims in this case."}
    ) == 3
    assert proc.extract_victim_count(
        {"case_text": "In 2024, the defendant abused 2 child victims."}
    ) == 2

    mixed = (
        "Corin Ashcombe was arrested after investigators identified 3 child victims in this case. "
        "In 2024, the task force was involved in rescuing more than 45 child victims."
    )
    assert proc.extract_victim_count({"case_text": mixed}) == 3

    from caselinker.processing import processing

    raw = {
        "case_text": mixed,
        "case_id": "synthetic_victim_count_footer",
        "source": "TEST",
        "source_file": "test.pdf",
        "year": "2025",
    }
    features = processing.extract_features(raw)
    case = processing.assign_comparison_values(
        processing.MergeProcessing().merge_features(features, None)
    )
    assert case["victim_count"] == 3
