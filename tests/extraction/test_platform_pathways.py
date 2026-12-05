"""Stated platform moves stay out of the alphabetical platforms_used set (#25).

Fixtures follow the wording of live releases, cited by case_id, with no real names.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
for sub in ("src", "src/Processing Layer", "src/Storage Layer", "src/Ingestion Layer"):
    path = str(REPO / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import processing  # noqa: E402

pp = processing.pattern_processing

# doj_safe_childhood_2024_050
STATED_SNAP_TG = (
    "A CyberTip from Snapchat showed that an account uploaded a file. "
    "He admitted he would meet people on Snapchat and move conversations to Telegram."
)
# mcao_2026_001
STATED_ROBLOX_DISCORD = (
    "He would contact victims on Roblox before convincing them to move the conversations to Discord."
)
# doj_safe_childhood_2025_106 and doj_safe_childhood_2026_390 share this wording
STATED_FB_KIK = (
    "An investigator, posing as a 12-year-old, electronically reached out to him on Facebook. "
    "He accepted the invite and the two parties began conversing. "
    "The communications eventually transitioned to Kik."
)
# doj_safe_childhood_2021_018 shape: co-use, no stated move
COUSE = "The accounts named were Instagram, Snapchat, and Discord."

# nj_ag footer (curly apostrophe as in the release) plus a real instrument
FOOTER = (
    "He contacted the child on Kik.\n"
    "Follow the New Jersey Attorney General’s Office online at Twitter , Facebook , "
    "Instagram & YouTube . The social media links provided are for reference only."
)


def _events(text: str) -> list[str]:
    return [row["platform"] for row in pp.extract_platform_pathway(text)["platform_events"]]


def _edges(text: str) -> list[tuple[str, str]]:
    return [(row["from"], row["to"]) for row in pp.extract_platform_pathway(text)["transitions"]]


def test_stated_moves_match_the_releases_they_were_taken_from():
    assert _edges(STATED_SNAP_TG) == [("Snapchat", "Telegram")]
    assert _edges(STATED_ROBLOX_DISCORD) == [("Roblox", "Discord")]
    assert _edges(STATED_FB_KIK) == [("Facebook", "Kik")]
    assert _edges("He switched from Snapchat to Telegram.") == [("Snapchat", "Telegram")]
    # nca_2026_008: the conversation noun comes after the destination
    assert _edges(
        "She met him through Discord before moving to Snapchat where conversations escalated."
    ) == [("Discord", "Snapchat")]


def test_mention_order_is_kept_and_the_filter_set_stays_alphabetical():
    text = "He used Telegram before he used Snapchat."
    features = pp.extract_features({"case_id": "order", "case_text": text})
    assert _events(text) == ["Telegram", "Snapchat"]
    assert features["platforms_used"] == ["Snapchat", "Telegram"]
    assert [row["platform"] for row in features["platform_events"]] == ["Telegram", "Snapchat"]
    assert features["platform_transitions"] == []


def test_co_occurrence_and_lookalike_sentences_are_not_transitions():
    assert _events(COUSE) == ["Instagram", "Snapchat", "Discord"]
    assert _edges(COUSE) == []
    for text in (
        "He obtained the files from a WhatsApp group and sent them to a Snapchat friend.",
        "The government alleged that from about June 2016 to March 2020, he used Dropbox and Instagram.",
        "The task force moved to a new office after he had used Discord.",
        "He used Snapchat and Telegram.",
        "Investigators named platforms ranging from Snapchat to Telegram.",
        "The accounts ranged from Snapchat to Telegram.",
        "He began using Facebook Messenger to communicate with a girl.",
    ):
        assert _edges(text) == [], text


def test_facebook_messenger_is_one_event_and_the_set_still_has_both_labels():
    text = "He began using Facebook Messenger to communicate with a girl."
    assert _events(text) == ["Facebook Messenger"]
    assert pp.extract_platforms({"case_text": text}) == ["Facebook", "Facebook Messenger"]


def test_generic_chat_and_agency_footers_are_not_events():
    assert _events("He joined a group chat on Telegram.") == ["Telegram"]
    assert "chat" in pp.extract_platforms({"case_text": "He joined a group chat on Telegram."})
    assert _events(FOOTER) == ["Kik"]
    assert _edges(FOOTER) == []
    assert "Twitter / X" not in pp.extract_platforms({"case_text": FOOTER})


def test_role_is_stated_only_beside_the_platform():
    snap = pp.extract_platform_pathway(STATED_SNAP_TG)["platform_events"]
    assert snap[0]["platform"] == "Snapchat" and snap[0]["role"] == "detection"
    assert snap[1]["platform"] == "Telegram" and snap[1]["role"] == "contact"
    stored = pp.extract_platform_pathway("He stored the videos on Dropbox.")["platform_events"]
    assert stored[0]["role"] == "storage"
    shared = pp.extract_platform_pathway("He distributed the files through Kik.")["platform_events"]
    assert shared[0]["role"] == "distribution"
    bare = pp.extract_platform_pathway("The affidavit names Snapchat once.")["platform_events"]
    assert bare[0]["role"] is None
    # "messaging platform" describes the app. It is not a stated contact.
    defined = pp.extract_platform_pathway(
        "A user uploaded material to Discord, an online messaging platform."
    )["platform_events"]
    assert defined[0]["platform"] == "Discord" and defined[0]["role"] == "distribution"


def test_stored_pathway_fields_hold_offsets_not_the_name():
    text = "Corin Ashcombe, 41, met people on Snapchat and moved conversations to Telegram."
    features = pp.extract_features({"case_id": "names", "case_text": text})
    blob = json.dumps({
        "platform_events": features["platform_events"],
        "platform_transitions": features["platform_transitions"],
    })
    assert "Ashcombe" not in blob and "Corin" not in blob
    assert features["platform_transitions"][0]["from"] == "Snapchat"
    assert "excerpt" not in features["platform_transitions"][0]


def test_public_excerpt_masks_a_name_between_the_platforms():
    text = "He met people on Snapchat, and Corin Ashcombe, 41, moved the conversations to Telegram."
    view = pp.public_platform_transitions("ex", text, ["Snapchat", "Telegram"], [])
    dumped = json.dumps(view)
    assert "Ashcombe" not in dumped and "Corin" not in dumped
    assert view["transitions"][0]["excerpt"]
    assert view["co_occurrence_is_not_a_transition"] is True
    assert view["mention_order_is_not_a_pathway"] is True
    assert "case_text" not in view


def test_cohort_graph_counts_stated_edges_and_leaves_co_occurrence_out():
    cohort = pp.public_platform_transition_cohort([
        {"id": "move", "case_text": STATED_SNAP_TG, "platforms_used": ["Snapchat", "Telegram"], "spans": []},
        {"id": "couse", "case_text": COUSE, "platforms_used": ["Discord", "Instagram", "Snapchat"], "spans": []},
        {"id": "again", "case_text": "He switched from Snapchat to Telegram.", "platforms_used": [], "spans": []},
    ])
    assert cohort["n_with_stated_transition"] == 2
    assert cohort["n_without_stated_transition"] == 1
    assert cohort["edges"] == [{
        "from": "Snapchat",
        "to": "Telegram",
        "basis": "stated",
        "case_ids": ["again", "move"],
        "example_case_id": "move",
        "example_excerpt": cohort["edges"][0]["example_excerpt"],
        "n_cases": 2,
    }]
    assert "Telegram" in cohort["edges"][0]["example_excerpt"]
    assert cohort["co_occurrence_is_not_a_transition"] is True
