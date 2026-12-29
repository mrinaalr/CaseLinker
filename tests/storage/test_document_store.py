"""Court cases in tables of their own, on SQLite and on a local Postgres. Every filing is made up."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pymupdf
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_storage_parity import _postgres, _sqlite, local_pg  # noqa: E402,F401

from caselinker import pipeline  # noqa: E402
from caselinker.processing.document_kinds import cases_of_kind  # noqa: E402

CAPTION = "IN THE UNITED STATES DISTRICT COURT\nFOR THE WESTERN DISTRICT OF TEXAS\nUNITED STATES OF AMERICA\nv.\nQUILLON MARDEN\nDefendant.\n"
STAMP = "Case 5:21-cr-00417   Document {}   Filed {}   Page 1 of 1\n"
INDICTMENT = (
    STAMP.format(1, "03/09/21") + CAPTION + "INDICTMENT\nTHE GRAND JURY CHARGES:\nCOUNT ONE\nOn or about March 3, 2021, within the Western District of Texas, the defendant\n"
    "did knowingly persuade a minor.\nIn violation of Title 18, United States Code, Section 2422(b).\n"
)
JUDGMENT = (
    STAMP.format(30, "02/01/22") + CAPTION + "JUDGMENT IN A CRIMINAL CASE\nTHE DEFENDANT:\npleaded guilty to count(s) 1\n18 U.S.C. § 2422(b) Coercion and enticement of a minor 1\n"
    "IMPRISONMENT\nThe defendant is hereby committed to the custody of the Bureau of Prisons to be imprisoned for a\ntotal term of: 120 months\n"
)
RELEASE = "WESTERN DISTRICT OF TEXAS - Quillon Marden, 41, was charged with enticing a minor on Kik."


def pdf(path, text):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 50), text, fontsize=9)
        doc.save(path)
    return path


def press_case(press_id="tx_ag_2021_001"):
    return {
        "id": press_id, "source": "TX_AG", "source_url": f"https://example.test/{press_id}", "case_text": RELEASE,
        "raw_data": {"case_text": RELEASE},
        "legal_context": {"federal_districts": ["Western District of Texas"]}, "person_spans": [[28, 42]],
    }


@pytest.fixture
def filings(tmp_path):
    return [pdf(tmp_path / "pacer_x_case_001_indictment.pdf", INDICTMENT), pdf(tmp_path / "pacer_x_case_001_judgment.pdf", JUDGMENT)]


def exercise(storage, filings):
    storage.store_cases([press_case()])
    assert storage.store_document_cases(cases_of_kind("pacer", filings)) == 1
    first = storage.get_document_case("pacer_x_case_001")
    assert storage.store_document_cases(cases_of_kind("pacer", filings)) == 1  # the same files again
    again = storage.get_document_case("pacer_x_case_001")
    assert first["created_at"] == again["created_at"] and first["updated_at"] < again["updated_at"]
    cases = [again, *storage.get_document_cases(), *storage.get_document_cases(["pacer_x_case_001"])]
    for case in cases:
        del case["created_at"], case["updated_at"]
    assert storage.get_document_cases([]) == [] and storage.get_document_case("tx_ag_2021_001") is None
    return {"cases": cases, "links": storage.get_document_links(), "press": [c["id"] for c in storage.get_all_cases(include_raw_data=False)]}


def test_a_court_case_comes_back_in_the_shape_of_a_press_case(tmp_path, filings):
    got = exercise(_sqlite(tmp_path), filings)
    case = got["cases"][1]
    assert (case["id"], case["source"], case["document_kind"]) == ("pacer_x_case_001", "PACER", "pacer")
    assert case["date_range"] == {"start": "2021-03-09", "end": "2022-02-01"}  # filed, as a release is dated by its day
    assert case["offense_dates"] == {"start": "2021-03-03", "end": "2021-03-03"}
    outcome = case["prosecution_outcome"]
    assert (json.loads(outcome["charges"]), json.loads(outcome["sentences"])) == ([{"charge": "coercion and enticement of a minor", "count": None}], ["120 months"])
    assert case["linked_cases"] == [{"case_id": "tx_ag_2021_001", "method": "defendant"}]
    assert got["links"] == [{"case_id": "pacer_x_case_001", "press_case_id": "tx_ag_2021_001", "method": "defendant"}]
    assert got["press"] == ["tx_ag_2021_001"]  # the press table is as it was
    press = _sqlite(tmp_path).get_all_cases(include_raw_data=False)[0]
    assert set(press) - set(case) <= {"created_at", "updated_at", "legal_context", "person_spans", "document_version_id", "extraction_run_id"}
    filed = got["cases"][0]["filings"]
    assert [(f["doc_type"], f["filed"]) for f in filed] == [("indictment", "2021-03-09"), ("judgment", "2022-02-01")] and all(len(f["file_sha256"]) == 64 for f in filed)
    sentence = next(f for f in got["cases"][0]["facts"] if f["field"] == "prison_term")
    assert (sentence["value"]["months"], sentence["filing_id"], sentence["page"], sentence["standing"]) == (120, "judgment", 1, "JUDICIAL_FINDING")


def test_postgres_matches_sqlite(tmp_path, filings, local_pg, monkeypatch):  # noqa: F811
    assert exercise(_postgres(local_pg, monkeypatch), filings) == exercise(_sqlite(tmp_path), filings)


def test_no_name_and_no_page_text_reach_the_database(tmp_path, filings):
    exercise(_sqlite(tmp_path), filings)
    with sqlite3.connect(tmp_path / "parity.db") as db:
        stored = [row for t in ("document_cases", "document_filings", "document_facts", "document_case_links") for row in db.execute(f"select * from {t}")]
        longest = db.execute("select max(length(snippet)) from document_facts").fetchone()[0]
    text = json.dumps(stored).lower()
    assert len(stored) > 8 and longest < 300
    assert not any(word in text for word in ("quillon", "marden", "indictment.pdf"))


def test_a_run_with_some_of_the_files_does_not_shrink_a_case(tmp_path, filings, capsys):
    storage = _sqlite(tmp_path)
    storage.store_cases([press_case()])
    storage.store_document_cases(cases_of_kind("pacer", filings))
    assert storage.store_document_cases(cases_of_kind("pacer", filings[1:])) == 0
    assert "pacer_x_case_001 not stored: this run left out 1 of its files" in capsys.readouterr().out
    assert len(storage.get_document_case("pacer_x_case_001")["filings"]) == 2


def test_a_case_keeps_the_id_it_was_first_given(tmp_path, filings):
    storage = _sqlite(tmp_path)
    storage.store_cases([press_case()])
    [before] = cases_of_kind("pacer", filings[:1])
    storage.store_document_cases([{**before, "id": "pacer_first"}])
    assert storage.store_document_cases(cases_of_kind("pacer", filings)) == 1  # the same case, one filing more
    [case] = storage.get_document_cases()
    assert case["id"] == "pacer_first" and len(storage.get_document_case("pacer_first")["filings"]) == 2


def test_press_and_court_in_one_run_are_linked(tmp_path, filings):
    counts = {}
    assert pipeline.store([*cases_of_kind("pacer", filings), press_case()], str(tmp_path / "t.db"), counts=counts) == 2
    assert counts == {"attempted": 2, "stored": 2}
    from caselinker.storage.storage import CaseStorage

    assert len(CaseStorage(str(tmp_path / "t.db")).get_document_links()) == 1


@pytest.mark.parametrize("keep, stored", [("", 0), ("1", 1)])
def test_a_court_case_no_release_is_about_is_left_out_unless_asked_for(tmp_path, filings, monkeypatch, capsys, keep, stored):
    monkeypatch.setenv("KEEP_UNLINKED_CASES", keep)
    counts, path = {}, str(tmp_path / "t.db")
    other = {**press_case("ut_ag_2021_009"), "legal_context": {"federal_districts": ["District of Utah"]}}
    assert pipeline.store([other, *cases_of_kind("pacer", filings)], path, counts=counts) == 1 + stored
    assert counts == {"attempted": 1 + stored, "stored": 1 + stored}  # leaving it out is no failure, so ingest does not try again
    assert ("left out 1 court case(s) that no stored press release is about: pacer_x_case_001." in capsys.readouterr().out) == (not stored)
    from caselinker.storage.storage import CaseStorage

    assert len(CaseStorage(path).get_document_cases()) == stored


def test_a_link_to_a_press_case_that_is_gone_is_not_returned(tmp_path, filings):
    storage = _sqlite(tmp_path)
    exercise(storage, filings)
    with sqlite3.connect(tmp_path / "parity.db") as db:
        db.execute("delete from cases")
    assert storage.get_document_links() == [] and storage.get_document_cases()[0]["linked_cases"] == []


def test_a_read_only_database_from_before_these_tables(tmp_path):
    from caselinker.storage.storage import CaseStorage

    path = tmp_path / "old.db"
    storage = CaseStorage(str(path))
    with sqlite3.connect(path) as db:
        for table in ("document_case_links", "document_facts", "document_filings", "document_cases"):
            db.execute(f"drop table {table}")
    assert (storage.get_document_cases(), storage.get_document_case("pacer_x"), storage.get_document_links()) == ([], None, [])


def test_the_corpus_export_carries_the_court_tables():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "run"))
    from corpus_export import CORPUS_TABLES

    from caselinker.storage.document_store import TABLES

    assert [t for t in CORPUS_TABLES if t in TABLES] == list(TABLES)  # and parents before children


def test_a_kind_that_gives_only_an_id_and_a_source_is_stored_too(tmp_path):
    storage = _sqlite(tmp_path)
    assert storage.store_document_cases([{"id": "ticket_001", "source": "HELPDESK", "document_kind": "ticket"}]) == 1
    [case] = storage.get_document_cases()
    assert (case["document_kind"], case["platforms_used"], case["prosecution_outcome"], case["linked_cases"]) == ("ticket", [], {}, [])
