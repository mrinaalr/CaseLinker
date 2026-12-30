"""Case vs awareness vs roundup. No network and no real narratives."""

import pytest

from collector.case_release_filter import classify_release


def test_arrest_release_is_kept():
    title = "Man charged with child sexual offences"
    body = "He was charged with possession of child abuse material and remanded."
    assert classify_release(title, body) == "keep"


def test_awareness_is_skipped():
    title = "Tips for parents during awareness month"
    body = "The ICAC task force shared statistics and guidance for parents."
    assert classify_release(title, body) == "skip"


def test_footer_boilerplate_does_not_qualify_another_crime():
    title = "Man charged after a burglary"
    body = (
        "He was charged with burglary.\n\n"
        "About the ICAC\n"
        "The Internet Crimes Against Children task force investigates child exploitation."
    )
    assert classify_release(title, body) == "skip"


def test_child_porn_arrest_title_is_kept():
    assert classify_release(
        "Man arrested for child porn offences",
        "Details of the arrest were released.",
    ) == "keep"


def test_child_luring_charge_is_kept():
    assert classify_release(
        "Charges laid for child luring",
        "He was charged after the investigation.",
    ) == "keep"


def test_numbered_group_is_a_roundup():
    assert classify_release(
        "26 people charged in online child sexual exploitation investigations",
        "Police announced the results of the investigation.",
    ) == "roundup"


def test_one_person_with_repeated_charge_words_is_kept():
    assert classify_release(
        "Man arrested for child pornography offences",
        "He was arrested. He was charged with possession. He was charged with distribution.",
    ) == "keep"


def test_three_charged_people_is_a_roundup():
    title = "Operation example"
    body = (
        "A was charged with child pornography. "
        "B was charged with child pornography. "
        "C was charged with child pornography."
    )
    assert classify_release(title, body) == "roundup"


def test_word_number_group_is_a_roundup():
    assert classify_release(
        "Eleven adults arrested over alleged sexual exploitation of children",
        "Gardaí charged the group after the investigation.",
    ) == "roundup"


def test_policy_title_is_skipped():
    assert classify_release(
        "Publication of policy on the investigation of sexual crime and crimes against children",
        "The investigation policy sets out how reports are handled.",
    ) == "skip"


def test_juvenile_indecent_behavior_is_kept():
    assert classify_release(
        "Indecent behavior charge",
        "John Doe was charged with indecent behavior with juveniles.",
    ) == "keep"


def test_teenager_sexual_messages_is_kept():
    assert classify_release(
        "Sentencing announcement",
        "John Doe was sentenced for sending sexual messages to a teenager.",
    ) == "keep"


def test_under_17_obscene_images_is_kept():
    assert classify_release(
        "Federal indictment",
        "Jane Doe is accused of obscene images of persons under 17.",
    ) == "keep"


def test_adult_age_girl_is_skipped():
    assert classify_release(
        "Sentencing announcement",
        "John Doe was sentenced for forcing a 19-year-old girl into prostitution.",
    ) == "skip"
    assert classify_release(
        "Arrest announcement",
        "John Doe was arrested for sexual abuse of a 19-year-old girl.",
    ) == "skip"


def test_child_word_without_crime_word_is_skipped():
    assert classify_release(
        "Burglary arrest",
        "Teenager charged after a burglary. The boy was arrested on Monday.",
    ) == "skip"
    assert classify_release(
        "Case update",
        "John Doe was sentenced for sexual assault. The girl testified.",
    ) == "skip"


def test_word_age_and_molest_are_kept():
    assert classify_release(
        "Arrest announcement",
        "John Doe was arrested for molesting a boy.",
    ) == "keep"
    assert classify_release(
        "Indictment",
        "John Doe was indicted for sexual abuse of a five-year-old.",
    ) == "keep"


@pytest.mark.parametrize("body", [
    "John Doe was convicted of sex trafficking of adults under 18 U.S.C. 1591.",
    "John Doe was charged under 18 USC 1470 with sending obscene matter to an adult.",
    "John Doe was sentenced to under 10 years in prison for the sexual assault of a woman.",
    "John Doe was sentenced for the sexual assault of a 19 year old girl.",
    "Teenager charged with failure to stop after a crash.",
    "A boy was arrested in Middlesex County after a burglary.",
])
def test_law_references_terms_and_parts_of_words_do_not_count(body):
    assert classify_release("Case announcement", body) == "skip"


def test_solicitation_of_a_boy_is_kept():
    assert classify_release("Arrest announcement", "John Doe was arrested for soliciting a boy online.") == "keep"
