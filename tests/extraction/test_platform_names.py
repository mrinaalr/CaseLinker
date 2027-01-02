"""Platform names that are also ordinary words or people's names.

Fixtures copy the wording of live releases, cited by case_id, with made-up people.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for sub in ("src", "src/processing", "src/storage", "src/ingestion"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import caselinker.processing.processing as processing  # noqa: E402

PP = processing.assertions_module.patterns._pp


def platforms(text: str) -> list[str]:
    return PP.extract_platforms({"case_text": text})


# nj_ag_2017_001
DOG = (
    "The Division of Criminal Justice exhibited its new cyber forensics van, and the State Police showcased "
    "its new electronics detection dog, Mega, both of which contributed greatly to the success of the "
    "operation. Detectives allegedly found over 10 nude images of an underage girl on his phone."
)


def test_generic_tags_stay_extracted():
    found = platforms(
        "He contacted the child online, over the internet, in a chat, and on social media, and also on Snapchat."
    )
    for label in ("online", "internet", "chat", "social media", "Snapchat"):
        assert label in found, found


def test_mega_the_dog_is_not_a_platform():
    assert "Mega.nz" not in platforms(DOG)


def test_mega_as_an_adjective_or_surname_is_not_a_platform():
    # ncmec_2025_239, nj_ag_2013_011
    assert "Mega.nz" not in platforms("A former youth pastor from a mega church was arrested on child abuse charges.")
    assert "Mega.nz" not in platforms("Orrin Mega pleaded guilty on Aug. 14 to second-degree distribution of child pornography.")


@pytest.mark.parametrize(
    "text",
    [
        "He used file-hosting service Mega to download child pornography.",  # doj_safe_childhood_2024_302
        "He kept them in his encrypted cloud storage account held by Mega LTD.",  # doj_safe_childhood_2024_435
        "He admitted using apps such as TamTam, ICQ, Mega, and Telegram.",  # doj_safe_childhood_2026_345
        "He shared these files through various online platforms including Telegram and Mega.",  # doj_safe_childhood_2026_232
        "He stored the videos on MEGA.",
        "Investigators traced the upload to mega.nz.",
    ],
)
def test_mega_the_service_is_still_a_platform(text):
    assert "Mega.nz" in platforms(text)


def test_facetime_is_a_platform():
    # nj_ag_2017_001
    got = platforms("He allegedly engaged multiple underage girls in conversations on FaceTime, which he recorded.")
    assert "FaceTime" in got


def test_facetime_reaches_the_case_graph_as_a_messaging_service():
    sys.path.insert(0, str(REPO / "ontology" / "pipeline"))
    from caselinker.graphs.features_to_cac import PLATFORM_MAP

    assert PLATFORM_MAP["FaceTime"][0] == PLATFORM_MAP["Skype"][0] == "MessagingService"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("He posted an ad on Craig's List.", "Craigslist"),
        ("He posted an ad on Craig\u2019s List.", "Craigslist"),
        ("He messaged the minor on X-box.", "Xbox Live"),
        ("He used X-box Live to contact the child.", "Xbox Live"),
        ("He sent photos through Snap Chat.", "Snapchat"),
        ("He contacted the victim on Snap-Chat.", "Snapchat"),
        ("He shared videos on Tik Tok.", "TikTok"),
        ("He shared videos on Tik-Tok.", "TikTok"),
        ("He downloaded files using Bit Torrent.", "BitTorrent"),
        ("He downloaded files using Bit-Torrent.", "BitTorrent"),
        ("He stored images in One Drive.", "OneDrive"),
        ("He stored images in One-Drive.", "OneDrive"),
        ("He shared links via Drop Box.", "Dropbox"),
        ("He shared links via Drop-Box.", "Dropbox"),
    ],
)
def test_split_platform_spellings_match_canonical_label(text, expected):
    assert expected in platforms(text), (text, platforms(text))


@pytest.mark.parametrize(
    ("text", "unexpected"),
    [
        ("one drive was seized from the bedroom.", "OneDrive"),
        ("he left it in a drop box outside the office.", "Dropbox"),
    ],
)
def test_lowercase_one_drive_and_drop_box_are_not_platforms(text, unexpected):
    assert unexpected not in platforms(text), (text, platforms(text))


# Issue #194: names added to the platform lexicon. Sentences are made up, with no person names.
ADDED_PLATFORM_CASES = [
    ("Google Photos", "He uploaded the images to Google Photos and shared a link with others."),
    ("MeetMe", "He met the child on MeetMe and later sent messages to her."),
    ("Backpage", "The advertisement was posted on Backpage with a contact number."),
    ("Chatstep", "They exchanged messages in a Chatstep room."),
    ("Musical.ly", "The videos were posted on Musical.ly and viewed by other users."),
    ("Freenet", "Investigators found files shared through Freenet on the computer."),
    ("LiveMe", "He streamed video on LiveMe and spoke with viewers."),
    ("Viber", "They communicated on Viber to arrange the meeting."),
    ("Gigatribe", "He shared the files on GigaTribe, a peer-to-peer network."),
    ("Gigatribe", "An agent found the folder through the Gigatribe program."),
    ("Google Hangouts", "He sent her messages on Google Hangouts for a month."),
    ("Google Hangouts", "The images were sent through the Google Hangout application."),
    ("Google Photos", "The files were saved in a Google Photo account."),
    ("LiveMe", "He used the app Live.me to stream video."),
]


@pytest.mark.parametrize(("name", "sentence"), ADDED_PLATFORM_CASES)
def test_added_platform_name_is_extracted(name, sentence):
    assert name in platforms(sentence)


@pytest.mark.parametrize("name", [case[0] for case in ADDED_PLATFORM_CASES])
def test_added_platform_names_resolve_to_platforms_used_tag_category(name):
    from caselinker_mcp.tag_categories import infer_tag_category

    assert infer_tag_category(name) == "platforms_used"
    assert infer_tag_category(name.lower()) == "platforms_used"


def test_gigatribe_has_one_label_in_platforms_signals_and_graph():
    from caselinker.graphs.features_to_cac import PLATFORM_MAP
    from caselinker.processing.pattern.pattern_processing import extract_technology_signals

    sentence = "He shared the files on GigaTribe, a peer-to-peer network."
    assert platforms(sentence) == ["Gigatribe"]
    assert extract_technology_signals({"case_text": sentence})["p2p_clients"] == ["Gigatribe", "peer-to-peer"]
    assert PLATFORM_MAP["Gigatribe"] == PLATFORM_MAP["LimeWire"]


def test_a_hangout_without_google_is_not_a_platform():
    assert platforms("The park is a hangout for teenagers, and he hangs out there.") == []


def test_live_me_in_a_sentence_is_not_liveme():
    assert "LiveMe" not in platforms("She told officers he would not let her live. Me and my sister called.")


def test_musically_adverb_is_not_musical_ly():
    assert "Musical.ly" not in platforms("The film had a musically upbeat soundtrack.")


@pytest.mark.parametrize(
    "text",
    [
        # anchorage_pd_2022_009, doj_safe_childhood_2026_392
        "The case was brought as part of Project Safe Neighborhoods (PSN), a program that reduces violent crime.",
        "PSN brings together all levels of law enforcement and the communities they serve.",
        "The Pennsylvania State Police (PSP) arrested him after a CyberTip.",
        "The daycare had a play station, a sandbox and a slide.",
    ],
)
def test_psn_and_psp_are_not_playstation(text):
    assert platforms(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "He met the boy on the PlayStation Network.",
        "He met the boy on the PlayStation\nNetwork.",
        "He sent messages through PlayStation systems and a phone.",  # doj_safe_childhood_2020_127
        "He played Playstation 2 online with the boy.",  # doj_archives_2009_421
        "Agents seized a Play Station Game Console.",  # doj_archives_2009_377
        "They talked over his PlayStation5. He then asked for photos.",  # south_florida_icac_2025_032
        "Agents seized two PlayStations.",
    ],
)
def test_playstation_is_a_platform(text):
    assert "PlayStation Network" in platforms(text)


def test_a_safe_neighborhoods_release_that_names_a_playstation_keeps_it():
    assert platforms("Agents seized a PlayStation. The case is part of Project Safe Neighborhoods (PSN).") == ["PlayStation Network"]


def test_a_move_to_playstation_is_a_pathway_and_psn_is_not():
    from caselinker.processing.pattern.pattern_processing import extract_platform_pathway

    named = lambda text: [event["platform"] for event in extract_platform_pathway(text)["platform_events"]]
    assert named("They met on Snapchat and moved to PlayStation.") == ["Snapchat", "PlayStation Network"]
    assert named("They met on Snapchat. The case is part of PSN.") == ["Snapchat"]
