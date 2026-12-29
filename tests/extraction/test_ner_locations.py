"""NER stores the place the sentence names, so the location slug can be that string."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NER_DIR = REPO / "src" / "processing" / "ml"
sys.path.insert(0, str(NER_DIR))

from caselinker.processing.ml.ner_extraction import stored_location  # noqa: E402


def test_district_span_keeps_the_state_that_follows_it():
    text = "The charge was filed in the Southern District of Texas yesterday."
    start = text.index("Southern")
    end = start + len("Southern District")
    assert stored_location(text, start, end) == "Southern District of Texas"


def test_each_district_keeps_its_own_state():
    text = "the Western District of Missouri and the Western District of Wisconsin"
    first = text.index("Western")
    second = text.index("Western", first + 1)
    assert stored_location(text, first, first + len("Western District")) == "Western District of Missouri"
    assert stored_location(text, second, second + len("Western District")) == "Western District of Wisconsin"


def test_a_line_break_does_not_drop_the_state():
    text = "in the Southern District\nof Texas."
    start = text.index("Southern")
    end = start + len("Southern District")
    assert stored_location(text, start, end) == "Southern District of Texas"


def test_stanza_stores_each_district_with_its_state():
    import pytest
    from caselinker.processing.ml.ner_extraction import NERExtractor

    ner = NERExtractor()
    if ner.backend != "stanza" or not ner.stanza_pipeline:
        pytest.skip("Stanza NER is not the active backend")
    text = "The charge was filed in the Southern District of Texas and the Western District of Missouri."
    locations = ner.extract_entities(text)["locations"]
    assert "Southern District of Texas" in locations
    assert "Western District of Missouri" in locations
    assert "the Southern District" not in locations
    assert "Southern District" not in locations


def test_leading_the_is_not_part_of_the_stored_place():
    text = "the Washington County sheriff's office"
    start = text.index("Washington")
    end = start + len("Washington County")
    assert stored_location(text, start, end) == "Washington County"


# --- organizations: county sheriff in a run-on partner list (#60) ---------------

from caselinker.processing.ml.ner_extraction import stored_organization  # noqa: E402

NJ_LIST = (
    "Camden County\nProsecutor’s Office Camden County Sheriff’s Office Cape May County "
    "Prosecutor’s Office Collingswood\nPolice Department ... Ocean County Prosecutor’s\n"
    "Office Passaic County Sheriff’s Department Passaic County Prosecutor’s Office"
)


def test_sheriff_span_takes_the_county_written_before_it():
    start = NJ_LIST.index("Sheriff’s Office")
    end = NJ_LIST.index("Collingswood\nPolice Department") + len("Collingswood\nPolice Department")
    assert stored_organization(NJ_LIST, start, end).startswith("Camden County Sheriff’s Office Cape May")
    start = NJ_LIST.index("Sheriff’s Department")
    assert stored_organization(NJ_LIST, start, start + len("Sheriff’s Department")) == (
        "Passaic County Sheriff’s Department"
    )


def test_sheriff_span_takes_no_county_across_punctuation_or_from_an_agency_word():
    for text in ("the County Sheriff's Office said", "Prosecutor's Office, Sheriff's Office", "the Sheriff's Office"):
        start = text.index("Sheriff")
        assert not stored_organization(text, start, len(text)).lower().startswith(("county", "the", "prosecutor"))


def test_sheriff_span_keeps_a_parish_name():
    text = "St. Mary Parish Sheriff's Office"
    start = text.index("Sheriff")
    assert stored_organization(text, start, len(text)) == "St. Mary Parish Sheriff's Office"


def test_non_sheriff_span_is_unchanged():
    text = "Camden County Prosecutor's Office"
    start = text.index("Prosecutor")
    assert stored_organization(text, start, len(text)) == "Prosecutor's Office"


def test_secretary_of_state_police_is_not_read_as_the_state_police():
    text = "investigators, along with officers from the Secretary of State Police and the St. Clair County"
    start = text.index("State Police")
    assert stored_organization(text, start, start + len("State Police")) == "Secretary of State Police"


def test_sheriff_span_takes_no_words_from_another_agency_on_the_line_or_the_line_above():
    text = "Henry County Police Department\nHomeland Security Investigations Houston County Sheriff’s Office"
    start = text.index("Sheriff")
    assert stored_organization(text, start, len(text)) == "Houston County Sheriff’s Office"
    text = "Cuyahoga Co. Dept. of Child & Family Services Ottawa County Sheriff's Office"
    start = text.index("Sheriff")
    assert stored_organization(text, start, len(text)) == "Ottawa County Sheriff's Office"


def test_sheriff_span_takes_only_a_census_county_name():
    for text, want in [
        ("led by Sgt. Chris Hyatt-Coweta County Sheriff's Office", "Coweta County Sheriff's Office"),
        ("the Police Department. San Diego County Sheriff's Department", "San Diego County Sheriff's Department"),
        ("West Baton Rouge Parish Sheriff's Office", "West Baton Rouge Parish Sheriff's Office"),
        ("Atlantis County Sheriff's Office", "Sheriff's Office"),
        ("Miami-Dade County Sheriff's Office", "Miami-Dade County Sheriff's Office"),
    ]:
        start = text.index("Sheriff")
        assert stored_organization(text, start, len(text)) == want, text


# --- location normalization in _merge_locations (#210) -----------------------

from caselinker.processing.merge_processing import MergeProcessing  # noqa: E402


def _merge_locs(locations):
    return MergeProcessing()._merge_locations({}, {"locations": locations}).get("locations", [])


def test_merge_locations_expands_dotted_states_and_keeps_la_as_city():
    assert _merge_locs(["S.C.", "N.J.", "N.C.", "W.Va.", "L.A."]) == [
        "L.A.",
        "New Jersey",
        "North Carolina",
        "South Carolina",
        "West Virginia",
    ]


def test_merge_locations_preserves_mixed_case_and_normalizes_all_caps_or_lower():
    assert _merge_locs(
        [
            "DeKalb County",
            "McHenry County",
            "Miami-Dade County",
            "WINSTON-SALEM",
            "winston-salem",
            "COLUMBIA",
            "columbia",
        ]
    ) == [
        "Columbia",
        "DeKalb County",
        "McHenry County",
        "Miami-Dade County",
        "Winston-Salem",
    ]


def test_merge_locations_normalizes_all_caps_abbreviations():
    assert _merge_locs(["ST. LOUIS"]) == ["St. Louis"]
    assert _merge_locs(["KAN."]) == ["Kan."]
    assert _merge_locs(["PORT ST. LUCIE"]) == ["Port St. Lucie"]


def test_merge_locations_city_state_and_dotted_state_dedup():
    assert _merge_locs(["Charleston, S.C.", "Charleston, W.Va."]) == [
        "Charleston, South Carolina",
        "Charleston, West Virginia",
    ]
    assert _merge_locs(["South Carolina", "S.C."]) == ["South Carolina"]
    assert _merge_locs(["S.C.", "South Carolina"]) == ["South Carolina"]
