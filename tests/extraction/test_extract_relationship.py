"""Regression tests for accused-grounded relationship_to_victim extraction (#267)."""

from __future__ import annotations

import pytest

from src.processing.pattern.pattern_processing import extract_relationship


@pytest.mark.parametrize(
    "text",
    [
        # Exact three sentences from #267
        "John Doe was arrested after the girl's mother called police.",
        "John Doe wrote to an undercover officer who posed as the father of a child.",
        "Police said he would coach her on what to say.",
        # Reporting / bystander relatives
        "The victim's mother discovered the messages on her phone and reported them to authorities.",
        "The child's father contacted law enforcement after finding the chats.",
        "The boy's parents notified investigators, leading to the defendant's arrest.",
        "John Doe lived with his mother and worked at a warehouse.",
        "Prosecutors urged every parent and teacher to talk with children about online safety.",
        "An undercover detective pretending to be the child's uncle communicated with the suspect.",
        "He tried to coach the victim before the forensic interview.",
        "John Doe's sister testified at the sentencing hearing.",
        "The victim's mother was interviewed by police after John Doe was arrested.",
    ],
)
def test_extract_relationship_ignores_ungrounded_mentions(text: str):
    assert extract_relationship({"case_text": text}) == "unknown"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("John Doe was sentenced after sexually abusing his 10-year-old daughter.", "father"),
        ("Jane Doe pleaded guilty to producing explicit images of her 7-year-old son.", "mother"),
        ("The couple was indicted for sexually exploiting their minor child.", "parent"),
        ("The victim's father was arrested on child exploitation charges.", "father"),
        ("The biological father of the victim was indicted on three counts.", "father"),
        ("John Doe, the victim's uncle, pleaded guilty to sexual abuse.", "uncle"),
        ("The defendant was the child's older brother.", "brother"),
        ("He admitted sexually abusing his 12-year-old niece over two years.", "uncle"),
        ("She was convicted of exploiting her minor nephew.", "aunt"),
        ("He pleaded guilty to molesting his younger sister.", "brother"),
        ("He admitted abusing his 11-year-old cousin.", "cousin"),
        ("A youth soccer coach was arrested for enticing a minor.", "coach"),
        ("John Doe, a high school math teacher, was sentenced to 20 years in federal prison.", "teacher"),
        ("The defendant used his position as a middle school teacher to groom students.", "teacher"),
        ("The defendant was a complete stranger to the victim.", "stranger"),
    ],
)
def test_extract_relationship_captures_accused_grounded_mentions(text: str, expected: str):
    assert extract_relationship({"case_text": text}) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("John Doe photographed his child victims.", "unknown"),
        ("The mother of a 13-year-old girl reported that John Doe had sent explicit messages to her daughter.", "unknown"),
        ("A father told police that John Doe had sexually assaulted his daughter.", "unknown"),
        ("A woman told police that John Doe had sexually assaulted her child.", "unknown"),
        ("John Doe paid a woman to record explicit videos of her daughter.", "unknown"),
        ("Parents entrusted their children to John Doe, who filmed them.", "unknown"),
        ("Anyone who believes John Doe had inappropriate contact with their child should call police.", "unknown"),
        ("John Doe sent a letter to the victim's mother threatening to have her arrested.", "unknown"),
        ("John Doe coerced a girl into taking explicit photos of her younger sister.", "unknown"),
        ("John Doe was charged with exploitation of a minor, and his brother was arrested for hiding evidence.", "unknown"),
        ("John Doe sent another user explicit images of his own daughter.", "father"),
        ("John Doe filmed himself abusing his stepdaughter.", "father"),
        ("A mother was arrested for producing explicit images of her daughter.", "mother"),
        ("Middle school teacher sentenced to 30 years in federal prison.", "teacher"),
        ("John Doe was working as an elementary school teacher when he was arrested.", "teacher"),
        ("John Doe is a tennis coach for children.", "coach"),
        # Additional corpus edge cases
        ("We urge parents to talk to their children about online safety.", "unknown"),
        ("John Doe took explicit photos of his daughter's friend.", "unknown"),
        ("John Doe sent a letter to Mary Smith, the victim's mother, threatening to have her arrested.", "unknown"),
        ("The victim's father, John Doe, 42, was sentenced to 25 years in prison.", "father"),
        ("Texas high school coach pleaded guilty to child exploitation.", "coach"),
        ("John Doe used his 9-year-old daughter to produce child pornography.", "father"),
        ("The public is encouraged to call if they have any reason to believe John Doe exploited their children.", "unknown"),
        ("John Doe sent money to the women while they abused their children.", "unknown"),
        ("She reported that John Doe had recorded her son.", "unknown"),
        ("John Doe recorded his girlfriend abusing her child.", "unknown"),
    ],
)
def test_extract_relationship_patterns_from_releases(text: str, expected: str):
    assert extract_relationship({"case_text": text}) == expected

