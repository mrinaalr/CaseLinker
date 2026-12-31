"""What the Graph, Explore and Audit pages ask the server for a court case. All made up."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "storage"))
from test_document_store import CAPTION, INDICTMENT, JUDGMENT, STAMP, pdf, press_case  # noqa: E402

from caselinker.graphs.graph_generate import generate_graphs, load_all_case_ids  # noqa: E402
from caselinker.processing.document_kinds import cases_of_kind  # noqa: E402
from caselinker.storage.storage import CaseStorage  # noqa: E402

COURT, PRESS = "pacer_x_case_001", "tx_ag_2021_001"
KEY = {"CaseLinker-Key": "k-test"}
AFFIDAVIT = STAMP.format(2, "03/10/21") + CAPTION + "STATEMENT OF FACTS\nQuillon Marden wrote to Minor Victim 1 on Snapchat.\nHe drove to El Paso to meet Minor Victim 1.\n"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import config

    folder = tmp_path_factory.mktemp("views")
    files = [pdf(folder / f"{COURT}_{name}.pdf", text) for name, text in {"indictment": INDICTMENT, "statement_of_facts": AFFIDAVIT, "judgment": JUDGMENT}.items()]
    storage = CaseStorage(str(folder / "t.db"))
    storage.store_cases([press_case(), {**press_case("tx_ag_2021_002"), "person_spans": []}])
    storage.store_document_cases(cases_of_kind("pacer", files))
    generate_graphs(load_all_case_ids(folder / "t.db"), folder / "out", db_path=folder / "t.db")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "DATABASE_PATH", str(folder / "t.db"))
        for name in ("DATABASE_URL", "OXIGRAPH_URL"):
            patch.delenv(name, raising=False)
        patch.setenv("REDIS_URL", "")  # unset means the Redis of this machine
        patch.setenv("PYTHON_DOTENV_DISABLED", "1")
        patch.setenv("CASELINKER_NO_WARMUP", "1")
        spec = importlib.util.spec_from_file_location("caselinker_court_views_app", ROOT / "run" / "main.py")
        main = importlib.util.module_from_spec(spec)
        patch.setitem(sys.modules, spec.name, main)
        spec.loader.exec_module(main)
        patch.setattr(main, "_graph_output", folder / "out")
        patch.setattr(main, "CASELINKER_TRUSTED_KEYS", {"k-test"})
        yield TestClient(main.app)


def ids(response, key="cases", field="case_id"):
    assert response.status_code == 200
    return sorted(row[field] for row in response.json()[key])


@pytest.mark.parametrize("scope, expected", [("all", [COURT, PRESS, "tx_ag_2021_002"]), ("press", [PRESS, "tx_ag_2021_002"]), ("pacer", [COURT])])
def test_graph_lookup_keeps_to_the_chosen_corpus(client, scope, expected):
    assert ids(client.get(f"/api/ontology/lookup?scope={scope}")) == expected


def test_lookup_finds_a_court_case_by_what_its_filings_say(client):
    assert ids(client.get("/api/ontology/lookup?scope=pacer&platform=snapchat")) == [COURT]
    assert client.get("/api/ontology/lookup?scope=other").status_code == 422


def test_summaries_list_press_cases_unless_court_cases_are_asked_for(client):
    assert ids(client.get("/api/cases-summaries-chunk"), "summaries", "id") == [PRESS, "tx_ag_2021_002"]
    assert ids(client.get("/api/cases-summaries-chunk?scope=pacer"), "summaries", "id") == [COURT]
    assert ids(client.get("/api/cases-summaries-chunk?scope=pacer&offset=1"), "summaries", "id") == []


def test_the_graph_page_can_open_a_court_case(client):
    row, = [r for r in client.get("/api/ontology/pacer").json()["investigations"] if r["kind"] == "court case"]
    assert row["id"] == COURT and {"CACInvestigation", "Indictment", "PrisonSentence"} <= set(row["classes"])
    assert "western district of texas" in row["search_text"]


def test_the_audit_page_gets_passages_and_no_filing_text(client):
    case = client.get(f"/api/cases/{COURT}").json()
    assert [link["case_id"] for link in case["linked_cases"]] == [PRESS]
    assert {"filing_id", "page", "snippet", "standing", "field", "value"} <= set(case["facts"][0]) and case["filings"]
    assert not {"case_text", "raw_data", "comment"} & {k for k, v in case.items() if v}
    assert [link["case_id"] for link in client.get(f"/api/cases/{PRESS}").json()["linked_cases"]] == [COURT]


def test_a_court_case_is_federal_and_says_which_court(client):
    case = client.get(f"/api/cases/{COURT}").json()
    assert (case["jurisdiction"], case["jurisdiction_basis"]) == ("federal", ["federal:us_district_court (Western District of Texas)"])


def test_the_graph_page_lists_court_cases_when_no_coded_release_is_installed(client, monkeypatch):
    import state_machines.trajectories.payload as payload

    monkeypatch.setattr(payload, "release_dir", lambda: None)
    answer = client.get("/api/ontology/pacer").json()
    assert answer["release"] is None and [row["id"] for row in answer["investigations"]] == [COURT]


def test_the_state_machines_page_carries_stages_and_offenses_and_no_name_or_label(client):
    page = client.get("/lifecycle")
    embedded = json.loads(re.search(r'<script id="court-payload"[^>]*>(.*?)</script>', page.text, re.S)[1])
    assert embedded == client.get("/api/lifecycle/cases?source=court", headers=KEY).json()
    (row,) = embedded["cases"]
    assert (row["case_id"], row["releases"]) == (COURT, [PRESS])
    assert [s["stage"] for s in row["stages"]] == ["indicted", "sentenced"] and row["offenses"]
    assert not re.search(r"marden|quillon|victim|snippet", json.dumps(embedded), re.I)


def test_the_afh_release_stays_what_the_state_machines_api_gives_by_default(client):
    afh = client.get("/api/lifecycle/cases", headers=KEY).json()
    assert afh == client.get("/api/lifecycle/cases?source=afh", headers=KEY).json() and afh["release"]
    assert client.get("/api/lifecycle/cases?source=other", headers=KEY).status_code == 422
    assert client.get("/api/lifecycle/cases?source=court").status_code == 403
