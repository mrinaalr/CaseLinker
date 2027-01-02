"""Who went to the police when it was a parent or another relative (#304). Every sentence and name is made up."""

from __future__ import annotations

import pytest

from caselinker.processing.field_assertions.assertions import collect_assertions
from caselinker.processing.field_assertions.resolution import resolve_case
from caselinker.processing.merge_processing import MergeProcessing
from caselinker.processing.pattern.pattern_processing import extract_relationship


def _reported_by(text: str):
    return resolve_case(collect_assertions(text, case_id="made_up", use_spacy=False), text=text)["reported_by"]["final_value"]


@pytest.mark.parametrize("text, expected", [
    ("The girl's mother called the police.", ["mother"]),
    ("The mother of a 13-year-old girl in Ohio reported to law enforcement that a man was writing to her daughter.", ["mother"]),
    ("After finding the messages, the victim's father contacted the Elmwood County Sheriff's Office.", ["father"]),
    ("The boy told his parents, who then went to the police.", ["parent"]),
    ("When the mother saw the messages, she alerted the Elmwood Police Department.", ["mother"]),
    ("The mother of the child found some of the images and contacted law enforcement.", ["mother"]),
    ("She told her mother,\nwho reported the incident to state authorities.", ["mother"]),
    ("Elmwood Police received a complaint from the victim's mother.", ["mother"]),
    ("Officers were contacted by the parents of a 15-year-old boy.", ["parent"]),
    ("She was reported missing by her father to the Elmwood Police Department.", ["father"]),
    ("A family member of the victim reported the abuse to the FBI.", ["relative"]),
    ("The child's aunt notified the police.", ["relative"]),
    ("The victim's sister informed authorities.", ["sibling"]),
    ("The girl's grandmother reported her missing.", ["grandparent"]),
    ("The victim's stepfather made a report to the Elmwood Police Department.", ["stepparent"]),
    ("The child's guardian contacted the sheriff's office.", ["guardian"]),
    ("She told a friend, and the friend's mother alerted law enforcement.", ["parent_of_friend"]),
    ("The girl wrote to a friend whose mother called the police.", ["parent_of_friend"]),
    ("The mother of a friend contacted police.", ["parent_of_friend"]),
    ("The first girl's mother called police. Later the father of the second victim notified the FBI.", ["father", "mother"]),
])
def test_the_relative_who_reported_is_stored_as_a_role(text, expected):
    assert _reported_by(text) == expected


@pytest.mark.parametrize("text", [
    "The mother was interviewed by detectives.",
    "The mother told police that she was at work that evening.",
    "The victim's mother also reported that her daughter uses two tablets.",
    "The girl told her mother about the messages.",
    "Parents were notified by the Elmwood Police Department.",
    "Police contacted the boy's mother.",
    "Parents who have concerns should contact the police.",
    "An undercover officer posing as the mother of a 9-year-old girl contacted the sheriff's office.",
    "The parents reported the messages to the school, who in turn notified the police.",
    "Her mother told a teacher, who called the police.",
    "She confided in friends and family and later reported Alder to the police.",
    "He said it would tear the family apart if she reported him.",
    "The Department of Children and Families contacted the sheriff's office.",
    "Cameras covered the door of the family bathroom and staff notified law enforcement.",
    "A family friend reported the abuse to the police.",
    "Two brothers reported the abuse to the FBI.",
])
def test_a_relative_who_did_not_report_gives_nothing(text):
    assert _reported_by(text) is None


@pytest.mark.parametrize("text", [
    "The child's mother called 911. The mother, Corin Ashcombe, 34, was arrested two days later.",
    "The girl's mother contacted police. Detectives arrested the girl's mother in May.",
    "The wife called the police. The wife was later charged with the same offense.",
])
def test_a_relative_who_was_charged_gives_nothing(text):
    assert _reported_by(text) is None


@pytest.mark.parametrize("text", [
    "Corin Ashcombe, 34, was arrested in May. Ashcombe's sister contacted the police about the computer.",
    "Corin Ashcombe Jr., 34, of Elmwood, was sentenced. A relative of Ashcombe filed a complaint with the sheriff's office.",
    "Ashcombe was sentenced today. Officers went to the house following a report by Ashcombe's brother.",
    "The defendant's brother notified police.",
    "His wife alerted law enforcement and filed a report.",
    "The images were found on the defendant's phone by his wife, who reported them to the Elmwood County Sheriff's Office.",
    "Ashcombe's then-wife found two memory cards and reported it to law enforcement.",
    "ASHCOMBE's wife told the officers she called 9-1-1 because of the files on the computer.",
    "The charges stem from a 911 call by Ashcombe's wife in July.",
    "Corin Ashcombe, 34, came to the attention of Elmwood police when his sister reported him.",
])
def test_a_relative_of_the_accused_has_a_value_of_its_own(text):
    assert _reported_by(text) == ["relative_of_accused"]


def test_relatives_of_the_child_and_of_the_accused_stay_apart():
    text = "The victim's sister called police. Later the defendant's sister contacted the FBI."
    assert _reported_by(text) == ["relative_of_accused", "sibling"]


@pytest.mark.parametrize("text", [
    "Elmwood's mother contacted the police about a neighbor.",
    "The abuse was reported to police by a friend of Ashcombe's wife.",
    "The abuse was reported to police by a friend of the girl's mother.",
    "She was a family member of Ashcombe and reported the abuse to the police.",
    "The girl's mother told her husband, who called the police.",
    "Ashcombe's wife told investigators that she was at work.",
    "Officers arrested Ashcombe and his wife after a call to police.",
])
def test_a_person_whose_side_is_not_clear_gives_nothing(text):
    assert _reported_by(text) is None


def test_the_role_is_stored_and_never_the_name():
    text = "The victim's mother, Reese Thistlewood, contacted the Elmwood Police Department in May."
    assertions = [a for a in collect_assertions(text, case_id="made_up", use_spacy=False) if a["field"] == "reported_by"]
    assert [(a["value"], a["span_text"]) for a in assertions] == [("mother", "mother")]
    merged = MergeProcessing()._apply_resolved_reported_by({}, resolve_case(assertions, text=text)["reported_by"])
    assert merged == {"reported_by": ["mother"]}


def test_a_case_without_a_report_by_a_relative_has_no_field():
    merged = MergeProcessing()._apply_resolved_reported_by({"reported_by": ["mother"]}, resolve_case([], text="")["reported_by"])
    assert merged == {}


def test_the_relationship_to_the_victim_is_read_as_before():
    """Who reported and who the accused was to the child are two fields: the mother who called is not the accused."""
    reported = "The girl's mother called the police. Corin Ashcombe, 34, was arrested."
    accused = "The defendant was the victim's father. The girl's mother called the police."
    assert extract_relationship({"case_text": reported}) == "unknown" and _reported_by(reported) == ["mother"]
    assert extract_relationship({"case_text": accused}) == "father" and _reported_by(accused) == ["mother"]
