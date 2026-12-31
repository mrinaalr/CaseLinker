"""A release that states no date is stored without one, whatever year it is read in (#303)."""

from __future__ import annotations

import datetime as dt
import importlib.util
import re
import sys
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from rdflib.namespace import DCTERMS

from caselinker.graphs.features_to_cac import CaseToCAC, flatten_dataset
from caselinker.processing import batching, processing
from caselinker.processing.batching import _resolve_doj_archives_batch_year, case_batching
from caselinker.processing.case_fingerprint import FingerprintIndex
from caselinker.processing.pattern import assertion_patterns, pattern_processing, temporal_tags

ROOT = Path(__file__).resolve().parents[2]
BODY = "Officers arrested a resident after a CyberTip reported files traded on Kik. The investigation is ongoing. " * 3
UNDATED = f"""
Resident arrested after CyberTip
Source: https://agency.example.gov/newsroom/resident-arrested
{BODY}
"""
MIXED = f"""
Resident arrested after CyberTip
Source: https://agency.example.gov/newsroom/resident-arrested
{BODY}
Second resident sentenced
Publication date: 2021-03-04
Source: https://agency.example.gov/newsroom/second-resident-sentenced
The court heard that files were traded on Discord. The resident pleaded guilty and was sentenced to five years in prison.
"""
# One text without any year for every splitter in case_batching, and for its "nothing to split on" branch.
SPLITTERS = {
    "news": ("CBP", "CBP_CHILD_ALL.pdf", UNDATED),
    "news without a Source line": ("CBP", "CBP_CHILD_ALL.pdf", BODY),
    "month sections": ("AZICAC", "azicac.pdf", f"In March, detectives served a warrant. {BODY}"),
    "month sections, none found": ("AZICAC", "azicac.pdf", BODY),
    "numbered cases": ("Other", "external.pdf", f"Case 1 : {BODY}\nCase 2 : {BODY}"),
    "numbered cases, none found": ("Other", "external.pdf", BODY),
    "gbi": ("GBI", "GBI.pdf", BODY),
    "idaho": ("Idaho ICAC", "Idaho_ICAC_All.pdf", f"Newsroom\n{BODY}\n« PREVIOUS NEXT »"),
    "idaho, no end marker": ("Idaho ICAC", "Idaho_ICAC_All.pdf", BODY),
    "texas": ("Texas AG", "texas_ag.pdf", f"{BODY}\nBack to Top\n{BODY}"),
    "ncmec": ("NCMEC", "NCMEC.pdf", f"{BODY}\nhttps://news.example.com/resident-arrested\n"),
    "ncmec, no links": ("NCMEC", "NCMEC.pdf", BODY),
}


def set_clock(monkeypatch, year):
    real = dt.datetime

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            return real(year, 3, 1, 12, tzinfo=tz)

    monkeypatch.setattr(dt, "datetime", Clock)
    monkeypatch.setattr(batching, "datetime", Clock, raising=False)


def split(source, source_file, text):
    return case_batching(text, org_name=source.lower(), source=source, source_file=source_file)


@pytest.mark.parametrize("name", SPLITTERS)
def test_undated_text_gives_the_same_case_in_any_year(name, monkeypatch):
    read = {}
    for year in (2026, 2031):
        with monkeypatch.context() as patch:
            set_clock(patch, year)
            read[year] = split(*SPLITTERS[name])
    assert read[2026] and read[2026] == read[2031]
    for case in read[2026]:
        assert case.get("year") is None
        assert not re.search(r"\d{4}", case["month_year"] or "")
        assert re.fullmatch(r"[a-z_]+_0000_\d{3}", case["case_id"])


def test_dated_release_beside_an_undated_one_keeps_its_year_and_number():
    undated, dated = split("CBP", "CBP_CHILD_ALL.pdf", MIXED)
    assert (undated["year"], undated["case_id"]) == (None, "cbp_0000_001")
    assert (dated["year"], dated["case_id"]) == ("2021", "cbp_2021_001")


def test_undated_archive_release_does_not_take_the_last_archive_year():
    page = "https://www.justice.gov/archive/criminal/ceos/example.html"
    assert _resolve_doj_archives_batch_year(page, None) is None
    assert _resolve_doj_archives_batch_year("https://www.justice.gov/archive/usao/nv/pr/example.html", None) is None
    assert _resolve_doj_archives_batch_year("https://www.justice.gov/archive/criminal/ceos/2007/doc.pdf", None) == "2007"
    assert _resolve_doj_archives_batch_year(page, "2015") == "2008"  # dated later than the archive: capped as before


def test_stored_id_stays_when_its_made_up_year_goes():
    index = FingerprintIndex()
    text = split("CBP", "CBP_CHILD_ALL.pdf", UNDATED)[0]["case_text"]
    index.remember("cbp_2026_042", text, source_file="CBP_CHILD_ALL.pdf")
    cases = case_batching(UNDATED, org_name="cbp", source="CBP", source_file="CBP_CHILD_ALL.pdf", fingerprint_index=index)
    assert [(c["case_id"], c["year"]) for c in cases] == [("cbp_2026_042", None)]


def test_id_of_an_undated_case_fits_every_reader():
    sys.path.insert(0, str(ROOT / "run"))
    from corpus_cache import _CASE_ID

    assert _CASE_ID.match("cbp_0000_001")
    page = (ROOT / "visualization" / "assets" / "patterns-graph.js").read_text(encoding="utf-8")
    shape = re.search(r"/(\^\[a-z\]\+[^/]*\\d\{3,4\}\$)/", page).group(1)
    assert re.match(shape, "cbp_0000_001") and re.match(shape, "cbp_2026_001")


# --- comparisons that used the release year -----------------------------------------

def test_old_conviction_is_still_an_earlier_case_without_a_release_year():
    text = "The resident was convicted in 2004 of a similar offense. Officers searched the home in 2019."
    assert pattern_processing._states_prior_conviction(text, None)
    roles = [a["role"] for a in assertion_patterns.prior_history_assertions(text, None)]
    assert roles == ["prior_conviction"]


def test_conviction_in_the_latest_year_named_is_not_an_earlier_case():
    text = "The resident was convicted in 2019 after a trial."
    assert not pattern_processing._states_prior_conviction(text, None)
    assert "prior_conviction" not in [a["role"] for a in assertion_patterns.prior_history_assertions(text, None)]


def test_latest_year_named_is_not_recorded_as_the_publication_year():
    dates = [a for a in temporal_tags.temporal_assertions("Officers searched the home in 2019.", []) if a["field"] == "date"]
    assert dates and all(a["extras"]["publication_year"] is None for a in dates)


# --- one undated and one dated release through storage, the API and the graph --------

@pytest.fixture(scope="module")
def stored(tmp_path_factory):
    import config

    patch = pytest.MonkeyPatch()
    patch.setattr(config, "DATABASE_PATH", str(tmp_path_factory.mktemp("undated") / "undated.db"))
    patch.delenv("DATABASE_URL", raising=False)
    patch.setenv("REDIS_URL", "")  # unset means the Redis of this machine
    patch.setenv("PYTHON_DOTENV_DISABLED", "1")
    patch.setenv("CASELINKER_NO_WARMUP", "1")
    name = "caselinker_undated_app"
    spec = importlib.util.spec_from_file_location(name, ROOT / "run" / "main.py")
    main = importlib.util.module_from_spec(spec)
    patch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)
    index = FingerprintIndex()  # the undated release already has an id from the year it was first read in
    index.remember("cbp_2026_042", split("CBP", "CBP_CHILD_ALL.pdf", MIXED)[0]["case_text"], source_file="CBP_CHILD_ALL.pdf")
    patch.setattr(processing, "create_primary_ner_extractor", lambda: None)  # the models say nothing about dates
    patch.setattr(processing, "SemanticConcepts", lambda: None)
    frame = pd.DataFrame([{"extracted_text": MIXED, "source": "CBP", "source_file": "CBP_CHILD_ALL.pdf", "source_url": None}])
    for case in processing.process_cases(frame, fingerprint_index=index):
        assert main.storage.store_case(case)
    with TestClient(main.app) as client:
        yield main, client
    patch.undo()


def test_undated_case_is_stored_without_a_date(stored):
    main, _ = stored
    undated, dated = main.storage.get_case("cbp_2026_042"), main.storage.get_case("cbp_2021_001")
    assert (undated["date_start"], undated["date_end"], undated["raw_data"]["year"]) == (None, None, None)
    assert dated["date_start"].startswith("2021-03-04")


def test_year_filters_and_trends_leave_the_undated_case_out(stored):
    _, client = stored
    assert client.get("/api/case-ids-by-filter", params={"year": "2026"}).json()["case_ids"] == []
    assert client.get("/api/case-ids-by-filter", params={"year": "2021"}).json()["case_ids"] == ["cbp_2021_001"]
    trends = client.get("/api/stats-detailed").json()["platform_trends"]
    assert (trends["years"], trends["platforms"]) == (["2021"], ["Discord"])
    source = client.get("/api/sources-stats").json()["sources"]["CBP"]
    assert (source["count"], source["min_year"], source["max_year"], source["years_by_id"]) == (2, 2021, 2021, {"2021": 1})
    stats = client.get("/api/stats").json()
    assert (stats["total_cases"], stats["date_range"]) == (2, {"start": "2021-03-04", "end": "2021-03-04"})


def test_graph_of_the_undated_case_has_no_date(stored):
    main, _ = stored
    dates = {}
    for case_id in ("cbp_2026_042", "cbp_2021_001"):
        graph = flatten_dataset(CaseToCAC().map_case(main.storage.get_case(case_id))[0])
        dates[case_id] = [str(o) for o in graph.objects(None, DCTERMS.date)]
    assert dates == {"cbp_2026_042": [], "cbp_2021_001": ["2021-03-04"]}
