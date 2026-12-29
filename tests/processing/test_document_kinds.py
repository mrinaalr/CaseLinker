"""Which route a PDF takes, and how court files become cases. Every page here is made up."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

from caselinker.ingestion.ingestion import ingest_file, ingest_multiple_pdfs
from caselinker.processing import document_kinds
from caselinker.processing.document_kinds import batch_kind, kind_of, pacer
from caselinker.processing.field_assertions import detectors

NUMBER = "2:20-cr-00000-ABC"
CAPTION = "UNITED STATES DISTRICT COURT\nDISTRICT OF ARIZONA\nUNITED STATES OF AMERICA,\nv.\nDEFENDANT ONE\n"
BODY = "This page holds enough ordinary words for the reader to know that it is text and not a picture of one.\n" * 2
PRESS = (
    "Man sentenced for possession\nSource: https://www.justice.gov/usao-az/pr/example\n"
    "PHOENIX - A man was sentenced today in the United States District Court. He was one of two defendants.\n"
)


def stamp(entry, page, pages, number=NUMBER):
    return f"Case {number}   Document {entry}   Filed 01/02/20   Page {page} of {pages}\n"


def filing(title, entry, pages, number=NUMBER, stamped=True, caption=CAPTION):
    out = []
    for page in range(1, pages + 1):
        head = stamp(entry, page, pages, number) if stamped else ""
        out.append(head + (f"{caption}{title}\n" if page == 1 else "") + f"{BODY}{title} body {page}\n")
    return out


def pdf(path: Path, pages) -> Path:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((36, 36), text, fontsize=8)
    doc.save(str(path))
    return path


INDICTMENT = filing("INDICTMENT", 1, 2)
PLEA = filing("PLEA AGREEMENT", 22, 3)
JUDGMENT = filing("JUDGMENT IN A CRIMINAL CASE", 40, 2)


def cases(*paths):
    return batch_kind("pacer", paths)


def shape(record):
    return [(f["filing_id"], f["docket_entry"], f["first_page"], f["last_page"]) for f in record["filings"]]


# --- the route ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "pacer_azicac_case_003.pdf",
        "PACER_azicac_case_003_judgment.pdf",
        "recap_azicac_case_003.pdf",
        "pacer -- azicac_case_003 -- plea agreement.pdf",
        "gov.uscourts.azd.123456.22.0.pdf",
    ],
)
def test_the_file_name_decides_first(name):
    assert kind_of(name, PRESS) == "pacer"
    assert kind_of(name, "") == "pacer"  # a scan has no text to ask


@pytest.mark.parametrize(
    "text",
    [
        INDICTMENT[0],
        stamp(9, 1, 1) + BODY,
        CAPTION + BODY,
        CAPTION.replace("v.\n", "").replace("UNITED STATES OF AMERICA", "- against -") + BODY,
        "U.S. District Court\nCRIMINAL DOCKET FOR CASE #: " + NUMBER,
    ],
)
def test_the_content_decides_when_the_name_says_nothing(text):
    assert kind_of("scan0001.pdf", text) == "pacer"


@pytest.mark.parametrize(
    "text",
    [
        PRESS,
        "",
        "FOR IMMEDIATE RELEASE\n" + CAPTION,
        PRESS.split("\n", 2)[2] + "The case is United States v. Defendant One, 20-cr-00000.",
        "He pleaded guilty in the United States District Court. Assistant U.S. Attorney Jane V. Example prosecuted.",
    ],
)
def test_a_press_release_is_never_taken_for_a_filing(text):
    assert kind_of("doj_2020.pdf", text) == "press_release"


@pytest.mark.parametrize("name", ["recap_of_2024_arrests.pdf", "pacers_program.pdf", "az_ag_2020.pdf"])
def test_a_word_in_a_press_file_name_is_not_a_court_file(name):
    assert kind_of(name, PRESS) == "press_release"


def test_the_first_files_of_a_run_are_routed_alike_in_every_thread():
    """Ingest reads four files at once. In a new process, all four ask before the kinds are loaded."""
    code = (
        "import importlib, sys, threading, time\n"
        "from concurrent.futures import ThreadPoolExecutor\n"
        "from caselinker.processing import document_kinds as d\n"
        "real = importlib.import_module\n"
        "d.importlib.import_module = lambda name: (time.sleep(0.2), real(name))[1]\n"
        "ready = threading.Barrier(4)\n"
        "ask = lambda n: (ready.wait(), d.kind_of(f'pacer_x_case_{n}.pdf'))[1]\n"
        "print(set(ThreadPoolExecutor(4).map(ask, range(4))))\n"
    )
    done = subprocess.run([sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "{'pacer'}", done.stderr


# --- one PDF to its filings -------------------------------------------------------------------


def test_one_big_pdf_is_one_case_cut_into_its_filings(tmp_path):
    [case] = cases(pdf(tmp_path / "pacer_azicac_case_003.pdf", INDICTMENT + PLEA + JUDGMENT))
    assert case["id"] == "pacer_azicac_case_003"
    assert case["document_kind"] == "pacer"
    assert shape(case) == [("indictment", "1", 1, 2), ("plea_agreement", "22", 3, 5), ("judgment", "40", 6, 7)]
    assert "PLEA AGREEMENT body 3" in case["filings"][1]["pages"][-1]["text"]


def test_the_same_filings_sent_one_at_a_time_are_the_same_case(tmp_path):
    [case] = cases(
        pdf(tmp_path / "pacer_azicac_case_003_indictment.pdf", INDICTMENT),
        pdf(tmp_path / "pacer_azicac_case_003_plea agreement.pdf", PLEA),
        pdf(tmp_path / "pacer_azicac_case_003_judgment.pdf", JUDGMENT),
    )
    assert case["id"] == "pacer_azicac_case_003"
    assert [f["doc_type"] for f in case["filings"]] == ["indictment", "plea_agreement", "judgment"]
    assert [f["type_from"] for f in case["filings"]] == ["file_name"] * 3


def test_a_filing_sent_twice_is_kept_once(tmp_path):
    [case] = cases(
        pdf(tmp_path / "pacer_azicac_case_003.pdf", INDICTMENT + PLEA),
        pdf(tmp_path / "pacer_azicac_case_003_plea agreement.pdf", PLEA),
    )
    assert [f["doc_type"] for f in case["filings"]] == ["indictment", "plea_agreement"]


def test_unstamped_filings_are_cut_at_the_next_caption(tmp_path):
    pages = filing("INDICTMENT", 1, 2, stamped=False) + filing("PLEA AGREEMENT", 2, 2, stamped=False)
    [case] = cases(pdf(tmp_path / "pacer_x_case_001.pdf", pages))
    assert shape(case) == [("indictment", None, 1, 2), ("plea_agreement", None, 3, 4)]


def test_pages_that_do_not_say_stay_together(tmp_path):
    [case] = cases(pdf(tmp_path / "pacer_x_case_001.pdf", [BODY + "one", BODY + "two", BODY + "three"]))
    assert shape(case) == [("other", None, 1, 3)]


def test_an_exhibit_stamped_in_another_case_does_not_cut_the_filing(tmp_path):
    other = "2:19-cr-00001-XYZ"
    pages = [stamp(5, 1, 4) + CAPTION + "PLEA AGREEMENT\n" + BODY]
    pages += [stamp(77, page, 1, other) + stamp(5, page, 4) + f"{BODY}{page}" for page in (2, 3, 4)]
    [case] = cases(pdf(tmp_path / "pacer_x_case_001.pdf", pages))
    assert shape(case) == [("plea_agreement", "5", 1, 4)]


@pytest.mark.parametrize(
    "title, kind",
    [
        ("SUPERSEDING INDICTMENT", "superseding_indictment"),
        ("SUPERSEDING\nINDICTMENT", "superseding_indictment"),
        ("I N D I C T M E N T", "indictment"),
        ("INFORMATION", "information"),
        ("CRIMINAL COMPLAINT", "complaint"),
        ("AMENDED JUDGMENT IN A CRIMINAL CASE", "amended_judgment"),
        ("GOVERNMENT'S SENTENCING MEMORANDUM", "sentencing_memorandum"),
        ("STATEMENT OF FACTS", "statement_of_facts"),
        ("ORDER", None),
    ],
)
def test_the_type_is_the_title_of_the_filing(title, kind):
    assert pacer.filing_type(f"{CAPTION}{title}\n{BODY}") == kind


def test_a_filing_named_inside_a_sentence_is_not_the_title():
    text = f"{CAPTION}ORDER\nThe court has read the plea agreement and the indictment.\n{BODY}"
    assert pacer.filing_type(text) is None


def test_findings_in_an_order_of_detention_are_not_findings_of_guilt():
    assert pacer.filing_type(f"{CAPTION}ORDER OF DETENTION PENDING TRIAL\nPART I FINDINGS OF FACT\n{BODY}") is None
    assert pacer.filing_type(f"{CAPTION}FINDINGS OF FACT AND CONCLUSIONS OF LAW\n{BODY}") == "findings_of_fact"


def test_a_cover_sheet_of_check_boxes_is_not_the_filing():
    cover = "DEFENDANT INFORMATION RELATIVE TO A CRIMINAL ACTION\nCOMPLAINT\nINFORMATION\nINDICTMENT\n"
    assert pacer.filing_type(cover, INDICTMENT[0]) == "indictment"


@pytest.mark.parametrize(
    "label, kind",
    [
        ("Plea Agreement (12)", "plea_agreement"),
        ("SEALED INDICTMENT by USA", "indictment"),
        ("Indictment - Superseding Indictment", "superseding_indictment"),
        ("Judgment upon Plea of Guilty", "judgment"),
        ("Response to Motion to Dismiss Indictment", "brief"),
        ("Opposition Brief", "brief"),
        ("Memorandum Opinion and Order", "opinion"),
        ("Order Dismissing Indictment", None),
        ("Order on Motion to Withdraw Plea of Guilty", None),
        ("Report and Recommendation on Guilty Plea", None),
        ("Minute Entry for Change of Plea Hearing", None),
        ("Findings of Fact and Order of Detention", None),
        ("Motion for Judgment of Acquittal", None),
    ],
)
def test_a_paper_about_a_filing_is_not_that_filing(tmp_path, label, kind):
    assert pacer.read_name(f"pacer -- x_case_001 -- {label}.pdf") == ("x_case_001", kind, None)
    if kind is None:
        assert pacer.filing_type(f"{CAPTION}{label.upper()}\n{BODY}") is None


def test_the_title_of_a_superseding_indictment_beats_its_docket_name(tmp_path):
    [case] = cases(pdf(tmp_path / "pacer -- x_case_001 -- Indictment.pdf", filing("SUPERSEDING INDICTMENT", 1, 1)))
    assert shape(case)[0][0] == "superseding_indictment"
    [case] = cases(pdf(tmp_path / "pacer -- x_case_002 -- Plea Agreement.pdf", filing("FACTUAL BASIS", 1, 1)))
    assert shape(case)[0][0] == "plea_agreement"  # the statement of facts is part of it


# --- files to cases ---------------------------------------------------------------------------


def test_unnamed_files_are_put_together_by_the_case_number(tmp_path):
    other = "2:20-cr-00009-ABC"
    found = cases(
        pdf(tmp_path / "a.pdf", INDICTMENT),
        pdf(tmp_path / "b.pdf", filing("INDICTMENT", 1, 1, other)),
        pdf(tmp_path / "c.pdf", JUDGMENT),
    )
    assert [c["source_files"] for c in found] == [["a.pdf", "c.pdf"], ["b.pdf"]]


def test_one_number_in_two_courthouses_is_two_cases(tmp_path):
    found = cases(
        pdf(tmp_path / "a.pdf", INDICTMENT),
        pdf(tmp_path / "b.pdf", filing("INDICTMENT", 1, 1, "4:20-cr-00000-ABC")),
        pdf(tmp_path / "c.pdf", filing("INDICTMENT", 1, 1, caption=CAPTION.replace("ARIZONA", "MONTANA"))),
    )
    assert [c["source_files"] for c in found] == [["a.pdf"], ["b.pdf"], ["c.pdf"]]


def test_a_caption_without_its_courthouse_joins_the_only_match(tmp_path):
    bare = [f"{CAPTION}No. 20-cr-00000\nPLEA AGREEMENT\n{BODY}"]
    paths = [pdf(tmp_path / "a.pdf", INDICTMENT), pdf(tmp_path / "b.pdf", bare)]
    assert len(cases(*paths)) == 1
    paths.append(pdf(tmp_path / "c.pdf", filing("INDICTMENT", 1, 1, "4:20-cr-00000-ABC")))
    assert len(cases(*paths)) == 3  # two courthouses fit, so nothing is guessed


def test_two_names_with_one_case_number_are_one_case_under_the_first_name(tmp_path, capsys):
    first, second = pdf(tmp_path / "pacer_x_case_002.pdf", INDICTMENT), pdf(tmp_path / "pacer_x_case_001.pdf", JUDGMENT)
    [case] = cases(first, second)
    assert case["id"] == "pacer_x_case_002" and [f["doc_type"] for f in case["filings"]] == ["indictment", "judgment"]
    assert "one court case" in capsys.readouterr().err


def test_names_and_numbers_join_a_case_through_each_other(tmp_path):
    bare = [f"{CAPTION}STATEMENT OF FACTS\n{BODY}"]  # prints no number
    paths = [
        pdf(tmp_path / "pacer_x_case_002_judgment.pdf", JUDGMENT), pdf(tmp_path / "pacer_x_case_001_statement of facts.pdf", bare),
        pdf(tmp_path / "pacer_x_case_001_indictment.pdf", INDICTMENT), pdf(tmp_path / "pacer_x_case_003.pdf", filing("INDICTMENT", 1, 1, "2:21-cr-00078-ABC")),
    ]
    assert [(c["id"], len(c["filings"])) for c in cases(*paths)] == [("pacer_x_case_002", 3), ("pacer_x_case_003", 1)]


def test_one_name_for_several_prosecutions_is_a_case_for_each(tmp_path, capsys):
    second, third = "2:21-cr-00077-ABC", "2:21-cr-00078-ABC"
    paths = [
        pdf(tmp_path / "pacer_topic_complaint.pdf", filing("CRIMINAL COMPLAINT", 1, 1, "2:20-mj-00005")),  # no criminal number yet
        pdf(tmp_path / "pacer_topic_indictment.pdf", INDICTMENT), pdf(tmp_path / "pacer_topic_judgment.pdf", JUDGMENT),
        pdf(tmp_path / "pacer_topic_plea agreement.pdf", filing("PLEA AGREEMENT", 2, 1, second)),
        pdf(tmp_path / "pacer_topic_information.pdf", filing("INFORMATION", 1, 1, third)),
        pdf(tmp_path / "pacer_x_case_002_judgment.pdf", filing("JUDGMENT", 9, 1, second)),
    ]
    assert {c["id"]: [f["doc_type"] for f in c["filings"]] for c in cases(*paths)} == {
        "pacer_topic": ["complaint", "indictment", "judgment"], "pacer_x_case_002": ["plea_agreement", "judgment"], "pacer_topic_2": ["information"],
    }
    assert "files named topic are from 3 prosecutions" in capsys.readouterr().err


def test_a_number_the_court_did_not_stamp_splits_no_case(tmp_path):
    misread = [f"{CAPTION}No. 2:20-cr-00008\nSTATEMENT OF FACTS\n{BODY}"]  # a scan can turn one digit into another
    [case] = cases(pdf(tmp_path / "pacer_topic_indictment.pdf", INDICTMENT), pdf(tmp_path / "pacer_topic_statement of facts.pdf", misread))
    assert [f["doc_type"] for f in case["filings"]] == ["indictment", "statement_of_facts"]


def test_two_names_with_one_number_and_no_courthouse_stay_apart(tmp_path):
    bare = f"{CAPTION}No. 20-cr-00000\nPLEA AGREEMENT\n{BODY}"
    paths = [pdf(tmp_path / "pacer_x_case_001.pdf", [bare]), pdf(tmp_path / "pacer_x_case_002.pdf", [bare + " Again."])]
    assert [c["id"] for c in cases(*paths)] == ["pacer_x_case_001", "pacer_x_case_002"]

@pytest.mark.parametrize("name", ["pacer -- 2_20_cr_00000 -- Indictment.pdf", "pacer_20cr00000_indictment.pdf", "pacer usa v marden quillon.pdf", "pacer_marden_vs_state.pdf"])
def test_a_docket_number_or_a_party_in_the_file_name_is_not_the_id(tmp_path, name):
    [case] = cases(pdf(tmp_path / name, INDICTMENT))
    assert re.fullmatch(r"pacer_[0-9a-f]{12}", case["id"])


def test_the_docket_number_is_in_no_id_and_no_field(tmp_path):
    found = cases(
        pdf(tmp_path / "a.pdf", INDICTMENT), pdf(tmp_path / "gov.uscourts.azd.123456.22.0.pdf", filing("PLEA AGREEMENT", 22, 1, "2:21-cr-00077-ABC"))
    )
    for case in found:
        for one in case["filings"]:
            one.pop("pages")
        case.pop("source_files")
        for one in case["filings"]:
            one.pop("source_file")
        written = json.dumps(case)
        assert not any(number in written for number in ("cr-", "00000", "00077", "123456", "azd"))


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")
def test_a_scan_under_a_court_stamp_is_read(tmp_path):
    picture = pymupdf.open()
    picture.new_page().insert_text((60, 90), "PLEA AGREEMENT\nThe parties agree to these terms.", fontsize=18)
    image = picture[0].get_pixmap(dpi=200).tobytes("png")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=image)
    long_stamp = stamp(22, 1, 1).strip() + "   PageID.1234   Filed in the District of Arizona on 01/02/20"
    assert len(long_stamp) > pacer.MIN_PAGE_CHARS
    page.insert_text((36, 20), long_stamp, fontsize=8)
    doc.save(str(tmp_path / "pacer_x_case_001.pdf"))
    [case] = cases(tmp_path / "pacer_x_case_001.pdf")
    [only] = case["filings"]
    assert (only["doc_type"], only["docket_entry"], only["pages"][0]["method"]) == ("plea_agreement", "22", "ocr")


def test_a_scan_nobody_can_read_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pacer.shutil, "which", lambda _name: None)
    blank = pymupdf.open()
    page = blank.new_page()
    page.draw_rect(pymupdf.Rect(40, 40, 200, 200))
    blank.save(str(tmp_path / "pacer_x_case_001.pdf"))
    [case] = cases(tmp_path / "pacer_x_case_001.pdf")
    assert case["filings"][0]["pages"][0]["method"] == "none"
    assert "1 page(s) have no text" in capsys.readouterr().err


# --- the pipeline -----------------------------------------------------------------------------


def test_ingest_marks_a_court_file_and_leaves_a_press_release_as_it_was(tmp_path):
    press = pdf(tmp_path / "doj_2020.pdf", [PRESS + BODY])
    court = pdf(tmp_path / "pacer_x_case_001.pdf", INDICTMENT)
    assert "document_kind" not in ingest_file(str(press)).columns
    assert ingest_file(str(court)).iloc[0]["document_kind"] == "pacer"
    both = ingest_multiple_pdfs([str(press), str(court)])
    assert both["document_kind"].isna().tolist() == [True, False]


def test_a_mixed_run_hands_press_releases_the_frame_they_always_got(tmp_path, monkeypatch):
    from caselinker import pipeline
    from caselinker.processing import processing

    given = []
    monkeypatch.setattr(processing, "process_cases", lambda frame, **_kw: given.append(frame) or [{"id": "press_1", "source": "DOJ"}])
    press = pdf(tmp_path / "doj_2020.pdf", [PRESS + BODY])
    court = pdf(tmp_path / "pacer_x_case_001.pdf", INDICTMENT)
    alone = pipeline.process_frame(ingest_multiple_pdfs([str(press)]))
    mixed = pipeline.process_frame(ingest_multiple_pdfs([str(court), str(press)]))
    assert given[0].to_dict("list") == given[1].to_dict("list")
    assert [c["id"] for c in alone] == ["press_1"]
    assert [c["id"] for c in mixed] == ["press_1", "pacer_x_case_001"]
    pipeline.process_frame(ingest_multiple_pdfs([str(court)]))
    assert len(given) == 2  # no press release, no press readers


def test_a_court_case_is_not_written_to_the_press_table(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("KEEP_UNLINKED_CASES", "1")

    from caselinker.pipeline import store

    [court] = cases(pdf(tmp_path / "pacer_x_case_001.pdf", INDICTMENT))
    press = {"id": "az_ag_2020_001", "source": "AZ_AG", "case_text": "A made-up release.", "raw_data": {}}
    db, counts = tmp_path / "t.db", {}
    assert store([press, court], str(db), counts=counts) == 2
    assert counts == {"attempted": 2, "stored": 2}
    with sqlite3.connect(db) as connection:
        assert connection.execute("select id from cases").fetchall() == [("az_ag_2020_001",)]
        assert connection.execute("select id from document_cases").fetchall() == [("pacer_x_case_001",)]


def test_process_prints_the_case_and_what_is_in_it(tmp_path, capsys):
    from caselinker.cli import main

    assert main(["process", str(pdf(tmp_path / "pacer_x_case_001.pdf", INDICTMENT + PLEA))]) == 0
    printed = capsys.readouterr()
    assert printed.out.splitlines()[-2:] == ["1", "pacer_x_case_001"]
    assert "2 filing(s): indictment, plea_agreement" in printed.err


def test_profile_new_source_reads_a_court_file_filing_by_filing(tmp_path):
    from caselinker_mcp.repair_expand import _split_source

    source, parts = _split_source(pdf(tmp_path / "pacer_x_case_001.pdf", INDICTMENT + PLEA))
    assert source == "PACER"
    assert [p["case_id"] for p in parts] == ["pacer_x_case_001:indictment", "pacer_x_case_001:plea_agreement"]


# --- a kind added by a fork -------------------------------------------------------------------


@pytest.fixture()
def ticket(monkeypatch):
    document_kinds._kinds()
    monkeypatch.setattr(document_kinds, "_KINDS", dict(document_kinds._KINDS))
    monkeypatch.setattr(detectors, "DOCUMENT_KINDS", detectors.DOCUMENT_KINDS)
    document_kinds.register_kind(
        "ticket",
        file_name=lambda name: name.startswith("ticket_"),
        first_page=lambda text: "TICKET NUMBER" in text,
        batch=lambda paths, workers: [{"id": p.stem, "source": "HELPDESK"} for p in paths],
    )


def test_a_new_kind_needs_no_change_to_press_or_court_code(ticket, tmp_path):
    from caselinker.pipeline import process

    assert kind_of("ticket_004.pdf") == kind_of("scan.pdf", "TICKET NUMBER 4") == "ticket"
    assert kind_of("pacer_x_case_001.pdf", "TICKET NUMBER 4") == "pacer"
    assert kind_of("doj_2020.pdf", PRESS) == "press_release"
    assert process(str(pdf(tmp_path / "ticket_004.pdf", ["Printer out of paper."]))) == [
        {"id": "ticket_004", "source": "HELPDESK", "document_kind": "ticket"}
    ]
    assert "ticket" in detectors.DOCUMENT_KINDS


def test_a_kind_cannot_replace_another(ticket):
    for name in ("ticket", "pacer", "press_release"):
        with pytest.raises(ValueError):
            document_kinds.register_kind(name, batch=lambda _paths, _workers: [])


def test_a_filing_is_dated_by_the_court_stamp():
    from caselinker.processing.document_kinds.pacer import Page, _filed_on

    def on(text, kind="complaint"):
        return _filed_on([Page(1, text, "text_layer")], kind)

    assert on("Case 5:21-cr-00417-ABC   Document 1   Filed 03/09/21   Page 1 of 7\nCOMPLAINT") == "2021-03-09"
    assert on("Case 5:21-cr-00417-ABC Document 1\nFiled 03/09/2021 Page 1 of 7\n") == "2021-03-09"  # wrapped
    exhibit = "Case 2:19-cr-00001 Document 3 Filed 01/02/19 Page 1 of 1\nCase 5:21-cr-00417 Document 9 Filed 04/05/21 Page 2 of 7\nCase 5:21-cr-00417 Document 9 Filed 04/05/21 Page 2 of 7"
    assert on(exhibit) == "2021-04-05"  # the other case's stamp was already on the exhibit
    assert on("On 02/03/2020 the report was Filed 02/04/2020 with the police.") is None  # no court stamp
    assert on("Case 5:21-cr-00417 Document 1 Filed 13/45/21 Page 1 of 7") is None
    assert on("CRIMINAL DOCKET FOR CASE #: 5:21-cr-00417\nDate Filed: 03/10/2021\nDate Terminated: 05/01/2022", "docket") == "2021-03-10"


def test_reading_in_several_processes_gives_the_same_records(tmp_path):
    from caselinker.processing.document_kinds import batch_kind

    files = [pdf(tmp_path / f"pacer_x_case_{n:03}.pdf", INDICTMENT) for n in (1, 2, 3)]
    assert batch_kind("pacer", files, workers=2) == batch_kind("pacer", files)
