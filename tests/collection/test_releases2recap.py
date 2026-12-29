"""From press releases to the court files RECAP holds for free. Every name, number and file here is made up."""

from __future__ import annotations

import json

import pymupdf
import pytest

from caselinker.collector.pacer import releases2recap as R
from caselinker.linkage.districts import district_from_court_id

TEXAS = "Western District of Texas"


def release(press_id, name, district=TEXAS, date="2021-06-01"):
    text = f"{name}, 41, was sentenced."
    return press_id, "", {"person_spans": [[0, len(name)]], "legal_context": {"federal_districts": [district]}, "date_range": {"start": date}}, text


INDEX = [release("tx_ag_2021_001", "Quillon Marden"), release("tx_ag_2021_002", "Isolde Farrow"), release("tx_ag_2021_003", "Quillon Marden"),
         release("ut_ag_2021_001", "Corwin Vale", "District of Utah")]


def docket(number, party, court="txwd", files=2, more=False, pages=5):
    docs = [{"id": number * 10 + i, "filepath_local": f"recap/{number}.{i}.pdf", "document_number": i, "short_description": "Indictment", "page_count": pages} for i in range(files)]
    return {"docket_id": number, "court_id": court, "docketNumber": f"5:21-cr-{number:05d}", "party": [party, "USA"], "recap_documents": docs, "meta": {"more_docs": more}}


class Client:
    def __init__(self, *pages, rest=()):
        self.pages, self.asked, self.files, self.rest = list(pages), [], [], list(rest)

    def _request(self, method, path, params=None):
        self.asked.append((path, params))
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        rows, more = page
        return type("Response", (), {"json": lambda _self: {"results": rows, "next": more}})()

    def download_pdf(self, path):
        self.files.append(path)
        page = pymupdf.open()
        page.new_page().insert_text((72, 72), "Case 5:21-cr-00001  Document 1  Filed 03/09/21  Page 1 of 1")
        return page.tobytes()

    def free_filings(self, court, docket_number):
        self.asked.append((court, docket_number))
        return self.rest


def run(client, tmp_path, cases=10):
    return R.sweep(client, R.release_index(INDEX), tmp_path, cases=cases, filed_after="01/01/2020")


@pytest.mark.parametrize("court, district", [("txwd", TEXAS), ("mdd", "District of Maryland"), ("flmd", "Middle District of Florida"), ("med", "District of Maine"),
                                             ("ca5", None), ("mdwd", None), ("scotus", None), ("", None)])
def test_a_court_id_names_one_district(court, district):
    assert district_from_court_id(court) == district


def test_only_dockets_about_a_release_are_saved(tmp_path):
    rows = [docket(1, "QUILLON B. MARDEN, Jr."), docket(2, "Percival Stone"), docket(3, "Isolde Farrow", court="txed"), docket(4, "Corwin Vale", court="utd")]
    state = run(Client((rows, None)), tmp_path)
    assert sorted((c["case_id"], c["releases"]) for c in state["cases"].values()) == [
        ("tx_ag_2021_001", ["tx_ag_2021_001", "tx_ag_2021_003"]), ("ut_ag_2021_001", ["ut_ag_2021_001"])]
    assert sorted(p.parent.name for p in tmp_path.rglob("*.pdf")) == ["tx_ag_2021_001"] * 2 + ["ut_ag_2021_001"] * 2


def test_a_case_listed_under_two_docket_ids_is_saved_once(tmp_path):
    first, again, other = docket(1, "Quillon Marden"), docket(2, "Quillon Marden"), docket(3, "Isolde Farrow")
    first["docketNumber"], again["docketNumber"] = "5:21-cr-00417-ABC", "5:21-cr-00417"
    assert [c["case_id"] for c in run(Client(([first, again, other], None)), tmp_path)["cases"].values()] == ["tx_ag_2021_001", "tx_ag_2021_002"]
    third = docket(4, "Quillon Marden")
    third["docketNumber"] = "5:21-cr-417-ABC-1"
    (tmp_path / R.STATE).write_text((tmp_path / R.STATE).read_text().replace('"next": ""', '"next": "more/"'))
    assert len(run(Client(([third], None)), tmp_path)["cases"]) == 2  # a later run knows what was saved


def test_a_case_opened_long_after_the_release_is_not_about_it(tmp_path):
    late = docket(1, "Quillon Marden")
    late["docketNumber"] = "5:25-cr-00417-ABC"
    assert run(Client(([late], None)), tmp_path)["cases"] == {}


def test_file_names_say_which_release_they_belong_to_so_ingest_groups_them(tmp_path):
    from caselinker.processing.document_kinds import kind_of_pdf

    run(Client(([docket(1, "Quillon Marden")], None)), tmp_path)
    files = list(tmp_path.rglob("*.pdf"))
    assert files and all(f.name.startswith("pacer -- tx_ag_2021_001 -- ") and kind_of_pdf(f) == "pacer" for f in files)


def test_it_goes_on_where_the_last_run_stopped(tmp_path):
    first = Client(([docket(1, "Quillon Marden")], "https://next/2"), R.RecapLimitReached(9.0, "125/day"))
    with pytest.raises(R.RecapLimitReached):
        run(first, tmp_path)
    second = Client(([docket(1, "Quillon Marden"), docket(2, "Isolde Farrow")], None))
    state = run(second, tmp_path)
    assert second.asked == [("https://next/2", None)] and state["requests"] == 2
    assert [c["case_id"] for c in state["cases"].values()] == ["tx_ag_2021_001", "tx_ag_2021_002"]
    third = Client()
    assert run(third, tmp_path)["cases"] and not third.asked  # the list has ended


def test_it_stops_at_the_number_asked_for(tmp_path):
    client = Client(([docket(1, "Quillon Marden"), docket(2, "Isolde Farrow")], "https://next/2"))
    assert len(run(client, tmp_path, cases=1)["cases"]) == 1 and len(client.asked) == 1 and len(client.files) == 2


def test_the_rest_of_a_page_is_not_lost_when_it_stops(tmp_path):
    page = ([docket(1, "Quillon Marden"), docket(2, "Isolde Farrow")], None)
    run(Client(page), tmp_path, cases=1)
    assert [c["case_id"] for c in run(Client(page), tmp_path)["cases"].values()] == ["tx_ag_2021_001", "tx_ag_2021_002"]


def test_a_docket_about_no_release_is_no_match():
    assert R.matches([docket(1, "Percival Stone")], R.release_index(INDEX)) == []


def test_two_dockets_never_share_a_case_id(tmp_path):
    rows = [docket(n, "Quillon Marden") for n in (1, 2, 3)]
    assert [c["case_id"] for c in run(Client((rows, None)), tmp_path)["cases"].values()] == ["tx_ag_2021_001", "tx_ag_2021_003"]


def test_long_files_and_missing_files_are_left_out(tmp_path):
    rows = [docket(1, "Quillon Marden", pages=900), docket(2, "Isolde Farrow", files=0)]
    client = Client((rows, None))
    assert not run(client, tmp_path)["cases"] and not client.files


def test_complete_asks_once_for_each_case_that_has_more(tmp_path):
    run(Client(([docket(1, "Quillon Marden", more=True), docket(2, "Isolde Farrow")], None)), tmp_path)
    client = Client(rest=docket(1, "x", files=5)["recap_documents"])
    R.complete(client, tmp_path)
    assert client.asked == [("txwd", "5:21-cr-00001")] and len(client.files) == 3  # two of the five are on disk already
    R.complete(client, tmp_path)
    assert len(client.asked) == 1


def test_the_list_of_cases_names_nobody(tmp_path):
    run(Client(([docket(1, "Quillon Marden")], None)), tmp_path)
    assert "marden" not in (tmp_path / R.STATE).read_text().lower() and json.loads((tmp_path / R.STATE).read_text())["cases"]
