"""Which releases a court case is linked to. Every name, number and release here is made up."""

from __future__ import annotations

import re

import pytest

from caselinker.linkage import court_links as L

TEXAS = "Western District of Texas"
CAPTION = "UNITED STATES DISTRICT COURT\nWESTERN DISTRICT OF TEXAS\nUNITED STATES OF AMERICA\nv.\nQUILLON B. MARDEN, Jr.,\nDefendant.\nCase No. 5:21-cr-00417-ABC\nINDICTMENT\n"
NAMED = "Quillon Marden, 41, was charged."


def court(case_id="pacer_x_case_001", caption=CAPTION, district=TEXAS, statutes=("18 U.S.C. 2422(b)",), file_keys=()):
    record = {"filings": [{"pages": [{"text": caption}]}]}
    legal = {"federal_districts": [district] if district else [], "statutes": list(statutes)}
    return {"id": case_id, "link_keys": L.court_keys(record, district), "opened": L.opened(record), "file_keys": file_keys, "extracted_features": {"legal_context": legal}}


def release(press_id="tx_ag_2021_001", text=NAMED, district=TEXAS, locations=(), url="", date="2021-06-01"):
    start = text.find("Quillon")
    spans = [[start, text.index("Marden") + 6]] if start >= 0 else []
    return press_id, url, {"legal_context": {"federal_districts": [district] if district else []}, "locations": list(locations), "person_spans": spans, "date_range": {"start": date}}, text


@pytest.mark.parametrize(
    "caption, names",
    [
        (CAPTION, ["Quillon Marden"]),
        ("United States of America\nvs.\nQuillon Marden,\na/k/a\n\"Corwin Vale,\"\nand\nIsolde Farrow,\nDefendants.\nBefore Judge Percival Stone\n", ["Quillon Marden", "Isolde Farrow"]),
        ("UNITED STATES v. ISOLDE FARROW\nPLEA AGREEMENT\nThe United States, by Percival Stone, agrees", ["Isolde Farrow"]),
        ("CRIMINAL DOCKET\nDefendant (1)\nQuillon Marden\nrepresented by Percival Stone\nDefendant (2)\nIsolde Farrow\n", ["Quillon Marden", "Isolde Farrow"]),
        ("UNITED STATES OF AMERICA V. ISOLDE FARROW\nINFORMATION\n", ["Isolde Farrow"]),
        ("UNITED STATES OF AMERICA\nv.\nFILED UNDER SEAL\n", []),
        ("United States of America\nVv. ) )\n) Case No. 21-417\nQUILLON MARDEN, )\nDefendant.\n", ["Quillon Marden"]),  # as a scan reads it
        ("UNITED STATES OF AMERICA\nv.\nCRIMINAL COMPLAINT\nQUILLON MARDEN\nCase Number: 5:21-mj-417\n", ["Quillon Marden"]),
        ("UNITED STATES OF AMERICA\nv.\n(Judge Stone)\nQUILLON MARDEN,\nDefendant.\nINDICTMENT\n", ["Quillon Marden"]),
        ("UNITED STATES OF AMERICA\n - against - \nQUILLON MARDEN,\nDefendant.\n", ["Quillon Marden"]),
        ("UNITED STATES OF AMERICA,\nv.\nD-1 QUILLON MARDEN,\nD-2 ISOLDE FARROW,\nDefendants.\n", ["Quillon Marden", "Isolde Farrow"]),
        ("United States of America\nv.\nQUILLON MARDEN\nCRIMINAL COMPLAINT\nI, Percival Stone, the complainant in this case, state\n", ["Quillon Marden"]),
        ("UNITED STATES OF AMERICA\nv.\nQUILLON MARDEN  Case No. X\nINFORMATION\nPercival Stone\n", ["Quillon Marden"]),
        ("United States of America\nv. : Magistrate Percival Stone\nI, Corwin Vale, the undersigned complainant\n", []),  # nobody is guessed
        ("Letter from Quillon V. Marden Farrow\n", []),
        ("UNITED STATES v.\n1\n2\nPERCIVAL STONE (CABN 154284)\nChief, Criminal Division\nQUILLON MARDEN,\nDefendant.\n", []),  # pleading paper
        ("UNITED STATES v.\n1\n2\nPERCIVAL STONE\nActing United States Attorney\nISOLDE FARROW\n", []),
        ("UNITED STATES OF AMERICA\nvs.\nQUILLON MARDEN\nUNITED STATES OF AMERICA by:\nPERCIVAL STONE\n", ["Quillon Marden"]),
        ("UNITED STATES OF AMERICA\nv.\nJOHN DOE,\nDefendant.\n", []),
    ],
)
def test_defendants_of_a_caption(caption, names):
    assert L.caption_defendants(caption) == {L.name_key(n) for n in names}


def test_one_person_one_key():
    assert L.name_key("QUILLON B. MARDEN, Jr.") == L.name_key("Quillon Marden") != L.name_key("Quinn Marden")
    assert L.name_key("Marden") is None


@pytest.mark.parametrize(
    "found, method",
    [
        (release(), "defendant"),
        (release(text="The case is 5:21-cr-417."), "docket"),
        (release(text=NAMED + " The case is 5:21-cr-417."), "docket"),  # the stronger reason is kept
        (release(district=None, locations=["El Paso", "Texas"]), "defendant"),
        (release(district="Northern District of Texas"), None),
        (release(district=None, locations=["Ohio"]), None),
        (release(district=None), None),  # a name with no place
        (release(text="Quillon Farrow Marden's neighbour spoke."), "defendant"),
        (release(text="A man was charged."), None),
        (release(text="Acting U.S. Attorney Quillon Marden announced the sentence."), None),
        (release(text="He was sentenced by Senior U.S. District Judge\nQuillon Marden."), None),
        (release(text="A judge sentenced attorney Quillon Marden to prison."), "defendant"),
    ],
)
def test_reasons_to_link(found, method):
    assert L.links_for([court()], [found]) == ([("pacer_x_case_001", "tx_ag_2021_001", method)] if method else [])


def test_a_shared_name_is_not_enough_when_the_charges_are_about_something_else():
    export = court(statutes=["50 U.S.C. 4819", "18 U.S.C. 1343"])
    assert L.links_for([export], [release()]) == []
    assert L.links_for([export], [release(text="The case is 5:21-cr-417.")])[0][2] == "docket"
    assert L.links_for([court(statutes=[])], [release()])[0][2] == "defendant"  # charges not read, so nothing speaks against it


def test_a_release_is_not_about_a_case_opened_long_after_it():
    assert L.links_for([court()], [release(date="2020-12-30")])[0][2] == "defendant"  # an arrest, before the federal number
    assert L.links_for([court()], [release(date="2019-12-30")]) == []  # the same name, another prosecution
    assert L.links_for([court()], [release(date="2026-01-01")])[0][2] == "defendant"
    assert L.links_for([court()], [release(date="")])[0][2] == "defendant"  # no date, so nothing speaks against it
    named = court("pacer_tx_ag_2021_001", caption="Case 5:21-mj-00417 Document 1\nNo caption here.\n")
    assert L.links_for([named], [release(text="A man was charged.")])[0][2] == "file_name"
    assert L.links_for([named], [release(text="A man was charged.", date="2019-12-30")]) == []


def test_the_year_of_a_case_is_the_earliest_number_its_filings_print():
    pages = ["Case 5:22-cr-00417-ABC\nrelated to 5:19-cr-3\n", "No. 21-mj-88\n", "No number.\n"]
    assert L.opened({"filings": [{"pages": [{"text": text}]} for text in pages]}) == 2021
    assert L.opened({"filings": [{"pages": [{"text": "No number.\n"}]}]}) is None


@pytest.mark.parametrize(
    "judgment_names, method",
    [
        (["ISOLDE FARROW"], "codefendant"),  # the sentence is someone else's
        (["QUILLON MARDEN"], "defendant"),
        (["ISOLDE FARROW", "QUILLON MARDEN"], "defendant"),
        ([], "defendant"),  # a judgment whose caption cannot be read says nothing
    ],
)
@pytest.mark.parametrize("text", [NAMED, NAMED + " The case is 5:21-cr-417."])
def test_a_release_about_another_defendant_is_marked(judgment_names, method, text):
    caption = "UNITED STATES OF AMERICA\nv.\n{}\nDefendants.\nCase No. 5:21-cr-00417\n"
    case = court(caption=caption.format("QUILLON MARDEN,\nISOLDE FARROW,"))
    case["judged_keys"] = L.defendant_keys([{"pages": [{"text": caption.format(",\n".join(judgment_names))}]}], TEXAS)
    [(_, _, found)] = L.links_for([case], [release(text=text)])
    assert found == ("docket" if method == "defendant" and "cr-417" in text else method)


def test_a_file_name_does_not_link_a_case_about_something_else():
    export = court("pacer_tx_ag_2021_001", caption="No caption here.\n", statutes=["50 U.S.C. 4819"])
    assert L.links_for([export], [release(text="A man was charged.")]) == []


def test_every_release_a_file_was_named_after_is_linked():
    both = court("pacer_tx_ag_2021_001", caption="No caption here.\n", file_keys=("tx_ag_2021_001", "tx_ag_2021_002"))
    silent = [release(text="A man was charged."), release("tx_ag_2021_002", text="A man was charged.")]
    assert [link[1] for link in L.links_for([both], silent)] == ["tx_ag_2021_001", "tx_ag_2021_002"]


def test_a_file_named_after_a_press_case():
    named = court("pacer_tx_ag_2021_001", caption="No caption here.\n")
    silent = "A man was charged."
    assert L.links_for([named], [release(text=silent)]) == [("pacer_tx_ag_2021_001", "tx_ag_2021_001", "file_name")]
    assert L.links_for([named], [release(text=silent, district=None)])[0][2] == "file_name"
    assert L.links_for([named], [release(text=silent, district="District of Utah")]) == []
    # The press id has changed since: the caption points to another release, and this one says nothing of its place.
    renamed = court("pacer_tx_ag_2021_001")
    assert L.links_for([renamed], [release(text=silent, district=None), release("tx_ag_2021_002")]) == [
        ("pacer_tx_ag_2021_001", "tx_ag_2021_002", "defendant")
    ]


def test_a_case_with_no_district_is_linked_only_by_its_file_name():
    lost = court("pacer_tx_ag_2021_001", district=None)
    assert lost["link_keys"] == []
    assert L.links_for([lost], [release(), release("tx_ag_2021_002")]) == [("pacer_tx_ag_2021_001", "tx_ag_2021_001", "file_name")]


def test_keys_say_nothing_about_the_person(monkeypatch):
    keys = court()["link_keys"]
    assert len(keys) == 3 and all(re.fullmatch("[0-9a-f]{24}", key) for key in keys)
    monkeypatch.setattr(L, "_SALT", b"another run")
    assert not set(keys) & set(court()["link_keys"])  # a list of names cannot be hashed to look one up
