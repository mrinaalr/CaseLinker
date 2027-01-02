"""Gender of the accused from the headline and opening lines (#108). Every text and name is made up."""

from __future__ import annotations

import pytest

from caselinker.processing.field_assertions.assertions import collect_assertions
from caselinker.processing.field_assertions.resolution import resolve_case
from caselinker.processing.gender_extraction import extract_perpetrator_gender
from caselinker.processing.merge_processing import MergeProcessing


@pytest.mark.parametrize("text, expected", [
    ("Elmwood Man Sentenced to 9 Years in Federal Prison\nMay 3, 2024", "male"),
    ("ELMWOOD WOMAN PLEADS GUILTY TO POSSESSION OF CHILD SEXUAL ABUSE MATERIAL", "female"),
    ("Two Elmwood men indicted on federal charges", "male"),
    ("Three women charged after joint investigation", "female"),
    ("Elmwood, Ohio, man was\narrested on Tuesday", "male"),
    ("Man who posed as a modeling agent sentenced to 22 years", "male"),
    ("Elmwood Man Posing as a Young Girl Sentenced", "male"),
    ("State Police arrest Elmwood woman following an investigation", "female"),
    ("Attorney General announces the arrest of a Fair County man on ten charges", "male"),
    ("Attorney General Charges Fair County Man With Possession", "male"),
    ("Detectives have charged a 25-year-old Elmwood woman with two offences", "female"),
    ("Mother sentenced for possession", "female"),
    ("Father and son arrested in joint investigation", "male"),
    ("Elmwood Man and Fairview Man Plead Guilty", "male"),
    ("Elmwood man sentenced for recording women in a locker room", "male"),
    ("An Elmwood woman who wrote to a boy was sentenced today", "female"),
])
def test_gender_is_read_from_the_headline(text, expected):
    assert extract_perpetrator_gender(text) == expected


@pytest.mark.parametrize("text", [
    "Elmwood man, girlfriend plead guilty",
    "Elmwood Woman and Son Plead Guilty to Federal Charges",
    "State Police Charge Fair County Man and Woman With Two Offenses",
    "The arrests of a woman from Elmwood, Ohio and a man from Fairview were announced today",
    "Elmwood couple sentenced. The man was arrested in May.",
    "Husband and wife sentenced in Elmwood",
    "Former officer, wife sentenced",
    "Teacher and her husband charged",
    "Elmwood man sentenced. His ex-wife pleads guilty.",
])
def test_a_man_and_a_woman_or_an_unclear_pair_give_nothing(text):
    assert extract_perpetrator_gender(text) is None


@pytest.mark.parametrize("text", [
    "Woman assaulted, man arrested",
    "Former teacher sentenced to ten years",
    "Corin Ashcombe, 34, of Elmwood, was sentenced today. He had written to a girl.",
    "The defendant shared a video he made with an Elmwood woman who was arrested in another case",
    "Man's computer searched in Elmwood",
    "Police spokeswoman: teacher charged",
    "Undercover officer posed as a 13-year-old girl; suspect charged",
])
def test_nothing_is_guessed_from_names_pronouns_or_other_people(text):
    assert extract_perpetrator_gender(text) is None


def test_only_the_opening_lines_are_read():
    filler = "The case was investigated by the Elmwood Police Department. " * 10
    assert extract_perpetrator_gender("Teacher sentenced. " + filler + "In another case an Elmwood man was arrested.") is None


def test_a_gender_beside_the_age_still_wins():
    text = "Elmwood man arrested, woman released. A 34-year-old woman was charged with possession."
    assert extract_perpetrator_gender(text, [34]) == "female"


def _stored(text: str):
    resolution = resolve_case(collect_assertions(text, case_id="made_up", use_spacy=False), text=text)["age"]
    return MergeProcessing()._apply_resolved_ages({"case_text": text, "source": "DOJ", "ml_features": {}}, resolution)


def test_the_gender_is_stored_with_the_case():
    assert _stored("Elmwood Man Sentenced\nCorin Ashcombe, 34, was sentenced to 9 years.")["perpetrator_gender"] == "male"


def test_a_page_about_many_accused_gets_no_gender_from_its_headline():
    people = " ".join(f"{name}, {age}, of Elmwood, was arrested and charged." for name, age in
                      (("Corin Ashcombe", 34), ("Reese Thistlewood", 41), ("Marlo Fenwick", 52), ("Devon Larkspur", 27), ("Ari Quillfeather", 63)))
    stored = _stored(f"Elmwood man among those arrested\n{people}")
    assert stored["multi_defendant_operation"] and "perpetrator_gender" not in stored
