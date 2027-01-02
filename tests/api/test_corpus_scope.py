"""Every analysis route reads press releases, court cases, or both with a prosecution counted once. All made up."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_court_views import COURT, PRESS, client  # noqa: E402,F401

OTHER = "tx_ag_2021_002"
GET = [
    "/api/stats", "/api/stats-detailed", "/api/tags", "/api/facet-distinct", "/api/facet-tree?max_depth=2", "/api/location-stats",
    "/api/case-ids-by-filter?platform=Snapchat", "/api/technology-revolver", "/api/automated-analysis", "/api/cluster-groups",
]


def get(client, path, scope):
    return client.get(f"{path}{'&' if '?' in path else '?'}scope={scope}")


@pytest.mark.parametrize("path", GET)
def test_an_unknown_scope_is_refused(client, path):
    assert get(client, path, "court").status_code == 422


@pytest.mark.parametrize("scope, total, sources, counted", [("all", 2, ["TX_AG"], 2), ("press", 2, ["TX_AG"], 1), ("pacer", 1, ["PACER"], 1)])
def test_stats_count_a_prosecution_once_and_court_filings_as_one_source(client, scope, total, sources, counted):
    stats = get(client, "/api/stats", scope).json()
    assert (stats["total_cases"], stats["scope"], stats["sources"], stats["source_count"]) == (total, scope, sources, counted)
    assert stats["corpus"] == {"press": 2, "pacer": 1, "linked": 1}


def test_stats_count_agencies_by_register_number_and_task_forces_apart(client, monkeypatch):
    main = sys.modules["caselinker_court_views_app"]
    name, task_force = "Madison County Sheriff's Office", "North Texas Fugitive Task Force"
    cases = [{"id": f"made_up_{state}", "source": "TX_AG", "agencies_involved": [name, task_force],
              "agency_grounds": [{"mention": name, "status": "grounded", "ori": f"{state}0600000", "state_hint": state}]}
             for state in ("IL", "NY")]
    monkeypatch.setattr(main, "join", lambda press, court: cases)
    stats = get(client, "/api/stats", "press").json()
    assert (stats["unique_organizations"], stats["unique_task_forces"]) == (2, 1)
    assert stats["unique_organizations_by"] == {"register_number": 2, "federal": 0, "name_and_state": 0, "name_only": 0}


def test_a_court_case_without_a_release_is_a_case_and_not_a_release(client, monkeypatch):
    main = sys.modules["caselinker_court_views_app"]
    alone = [{**case, "linked_cases": []} for case in main._court_cases()]
    monkeypatch.setattr(main, "_court_cases", lambda: alone)
    stats = get(client, "/api/stats", "all").json()
    assert (stats["total_cases"], stats["corpus"]["press"], sorted(stats["sources"]), stats["source_count"]) == (3, 2, ["PACER", "TX_AG"], 2)
    assert get(client, "/api/stats", "pacer").json()["source_count"] == 1


def test_features_of_both_documents_are_counted_and_a_repeated_value_once(client):
    count = {scope: get(client, "/api/stats", scope).json()["unique_features"] for scope in ("all", "press", "pacer")}
    facts = client.get(f"/api/cases/{COURT}").json()["facts"]
    assert "conduct" in {fact["field"] for fact in facts}  # kept as evidence, and not counted
    distinct = {(fact["field"], json.dumps(fact["value"], sort_keys=True)) for fact in facts if fact["field"] != "conduct"}
    assert count["pacer"] == len(distinct)
    assert len(distinct) < sum(fact["field"] != "conduct" for fact in facts)
    assert count["all"] == count["press"] + count["pacer"]


def test_the_default_is_both(client):
    for path in GET:
        default, both = (r.json() for r in (client.get(path), get(client, path, "all")))
        assert {**default, "cached": 0} == {**both, "cached": 0} if isinstance(both, dict) else default == both, path


@pytest.mark.parametrize("scope, expected", [("all", [PRESS]), ("pacer", [COURT])])
def test_what_only_the_filings_say_finds_the_release(client, scope, expected):
    assert get(client, "/api/case-ids-by-filter?platform=Snapchat", scope).json()["case_ids"] == expected
    members = client.post("/api/facet-cohort-members", json={"facet_constraints": {"platforms_used": ["Snapchat"]}, "facet_path": [], "scope": scope})
    assert members.json()["count"] == 1
    tagged = client.post(f"/api/return-tagged-cases?scope={scope}", json=[{"category": "platforms_used", "tag": "Snapchat"}]).json()
    assert [c["id"] for c in tagged["cases"]] == expected
    assert client.post(f"/api/tag-threader?scope={scope}", json=[{"category": "platforms_used", "tag": "Snapchat"}]).status_code == 200


def test_press_alone_does_not_know_what_the_filings_say(client):
    assert "Snapchat" not in get(client, "/api/tags", "press").json()["platforms_used"]
    assert "Snapchat" in client.get("/api/tags").json()["platforms_used"]
    refused = get(client, "/api/case-ids-by-filter?platform=Snapchat", "press")
    assert refused.status_code == 400


def test_a_court_case_is_placed_in_the_state_of_its_district(client):
    states = {row["location"]: row for row in get(client, "/api/location-stats", "pacer").json()}
    assert "Texas" in states


def test_summaries_by_id_find_court_cases(client):
    answer = client.post("/api/cases-summaries-by-ids", json={"ids": [PRESS, COURT, "no_such_2020_001"]}).json()
    assert sorted(row["id"] for row in answer["summaries"]) == [COURT, PRESS] and answer["not_found"] == ["no_such_2020_001"]


def test_the_analysis_of_court_cases_runs_on_request_and_the_large_ones_wait_for_the_precompute_script(client, monkeypatch):
    monkeypatch.delenv("ALLOW_RUNTIME_CLUSTER_COMPUTE", raising=False)
    for path in ("/api/automated-analysis", "/api/cluster-groups", "/api/technology-revolver"):
        assert get(client, path, "pacer").status_code == 200, path
        assert get(client, path, "all").status_code == get(client, path, "press").status_code == 503, path


@pytest.mark.parametrize("sql", ["SELECT COUNT(*) FROM document_cases", "SELECT source, COUNT(*) FROM document_cases GROUP BY source"])
def test_the_question_box_may_count_court_cases(client, sql):
    import caselinker_court_views_app as main

    assert main._nl_validate_select_sql(sql).startswith(sql)


@pytest.mark.parametrize("sql", ["SELECT snippet FROM document_facts", "SELECT id FROM cases, document_filings", "SELECT extracted_features FROM document_cases", "SELECT * FROM document_cases"])
def test_the_question_box_may_not_read_passages_or_filings(client, sql):
    import caselinker_court_views_app as main

    with pytest.raises(ValueError):
        main._nl_validate_select_sql(sql)


# --- MCP tools and the command line read the same scopes ---


@pytest.fixture
def mcp(client, monkeypatch):
    import caselinker_court_views_app as main
    from caselinker_mcp import server

    async def api_get(path, params=None, **_):
        return client.get(path, params=params).json()

    async def api_post(path, body, params=None, **_):
        return client.post(path, params=params, json=body).json()

    monkeypatch.setattr(server, "api_get", api_get)
    monkeypatch.setattr(server, "api_post", api_post)
    monkeypatch.setenv("CASELINKER_DB", main.storage.db_path)
    return server


def run(call):
    return asyncio.run(call)


@pytest.mark.parametrize("scope, expected", [("all", [PRESS]), ("pacer", [COURT])])
def test_mcp_filters_follow_the_scope(mcp, scope, expected):
    assert run(mcp.get_case_ids_by_filter(platform="Snapchat", scope=scope))["case_ids"] == expected
    assert run(mcp.build_conduct_cohort(platform="Snapchat", scope=scope))["case_ids"] == expected
    assert run(mcp.get_corpus_stats(scope=scope))["scope"] == scope
    assert run(mcp.get_facet_tree(case_ids=expected, scope=scope))["total_cases"] == 1


def test_mcp_local_tools_read_a_court_case_by_its_own_id_unless_only_press_is_asked(mcp):
    assert run(mcp.get_facet_tree(case_ids=[COURT, PRESS]))["total_cases"] == 2
    assert run(mcp.get_facet_tree(case_ids=[COURT, PRESS], scope="press"))["total_cases"] == 1
    assert run(mcp.filter_cases_by_jurisdiction([COURT, "no_such_2020_001"]))["counts"]["federal"] == 1


def test_a_sentence_the_release_does_not_give_is_taken_from_the_judgment(mcp):
    both = run(mcp.get_sentencing_stats([PRESS, OTHER]))
    case = {row["case_id"]: row for row in both["cases"]}
    assert (case[PRESS]["outcome"], case[PRESS]["months"], case[PRESS]["court_case_ids"]) == ("custodial", 120, [COURT])
    assert case[OTHER]["outcome"] is None and both["from_court_filings"] == both["n_used"] == 1
    assert run(mcp.get_sentencing_stats([PRESS, OTHER], scope="press"))["n_used"] == 0
    court = run(mcp.get_sentencing_stats([PRESS, COURT, OTHER], scope="pacer"))
    assert [(row["outcome"], row["reason"]) for row in court["cases"]] == [("custodial", None), (None, "judgment_already_counted"), (None, "not_found")]
    assert "error" in run(mcp.get_sentencing_stats([PRESS], scope="court"))


@pytest.fixture
def link(client):
    """Links the court case to a second release for one test."""
    import caselinker_court_views_app as main

    def add(method):
        with sqlite3.connect(main.storage.db_path) as db:
            db.execute("INSERT INTO document_case_links VALUES (?, ?, ?)", (COURT, OTHER, method))

    yield add
    with sqlite3.connect(main.storage.db_path) as db:
        db.execute("DELETE FROM document_case_links WHERE press_case_id = ?", (OTHER,))


def test_one_judgment_is_one_sentence_however_many_releases_are_about_it(mcp, link):
    link("defendant")
    got = run(mcp.get_sentencing_stats([PRESS, OTHER]))
    assert (got["n_used"], got["custodial_months"]["n"], got["dropped"]["judgment_already_counted"]) == (1, 1, 1)


def test_a_release_about_a_co_defendant_takes_no_sentence(mcp, link):
    import caselinker_court_views_app as main
    from caselinker.analysis.scope import cases_in_scope

    link("codefendant")
    assert run(mcp.get_sentencing_stats([OTHER]))["n_used"] == 0
    case = {c["id"]: c for c in cases_in_scope(main.storage)}
    assert "120 months" in case[PRESS]["prosecution_outcome"]["sentences"]
    assert "120 months" not in str(case[OTHER]["prosecution_outcome"]) and case[OTHER]["court_case_ids"] == [COURT]


@pytest.mark.parametrize("terms, expected", [
    ([{"months": 120}, {"defendant": 1, "months": 120}], ("custodial", None)),
    ([{"defendant": 1, "months": 120}, {"defendant": 2, "months": 60}], (None, "multi_defendant_suspected")),
    ([{"life": True}], ("life", None)),
    ([{"unknown_total": True}], (None, "unparseable_term")),
    ([], (None, "no_sentence")),
])
def test_judgments_that_do_not_state_one_term_are_not_used(terms, expected):
    from caselinker_mcp.sentencing_stats import classify_judgments

    got = classify_judgments(["pacer_x"], {"pacer_x": terms})
    assert (got["outcome"], got["reason"]) == expected


@pytest.mark.parametrize("scope, expected", [("all", PRESS), ("pacer", COURT)])
def test_the_command_line_follows_the_scope(mcp, scope, expected, capsys):
    import caselinker_court_views_app as main
    from caselinker.cli import main as cli

    assert cli(["analyze", "auto", "--db", main.storage.db_path, "--scope", scope, "--tags", "platforms_used:Snapchat"]) == 0
    assert expected in capsys.readouterr().out
    assert sqlite3.connect(main.storage.db_path).execute("SELECT COUNT(*) FROM cases").fetchone() == (2,)


def test_the_precompute_script_stores_a_row_the_api_finds_for_press_and_for_both(client, monkeypatch):
    from types import SimpleNamespace

    import caselinker_court_views_app as main
    from caselinker.storage import storage_postgres

    rows = {}
    warmed = {}

    def _cache_key(endpoint, **kwargs):
        params = "_".join(f"{k}:{v}" for k, v in sorted(kwargs.items()))
        return f"caselinker:{endpoint}:{params}" if params else f"caselinker:{endpoint}"

    class Recorder:
        def get_cases_last_updated(self):
            return main.storage.get_cases_last_updated()

        def store_automated_analysis_slim(self, analysis, row):
            rows[row] = analysis["summary"]["total_cases"]
            return True

        def store_precomputed_clusters(self, analysis, row):
            return row in rows

        def get_cluster_groups_slim(self, row):
            return []

    monkeypatch.setattr(storage_postgres, "CaseStorage", Recorder)
    monkeypatch.setitem(
        sys.modules,
        "redis_cache",
        SimpleNamespace(
            get_cache_key=_cache_key,
            set_cached=lambda key, value, ttl=0: warmed.update({key: value}) or True,
        ),
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere.invalid/none")
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["precompute_clusters.py", "--db", main.storage.db_path, "--skip-revolver"])
    spec = importlib.util.spec_from_file_location("precompute_clusters_scopes", ROOT / "scripts" / "run" / "precompute_clusters.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert main.storage.get_cases_last_updated()
    assert script.main() == 0
    asked = {scope: main.scoped_corpus(scope)[:2] for scope in ("press", "all")}
    assert rows == {asked["press"][0]: 2, asked["all"][0]: 2} and asked["press"][0] == 2
    assert set(warmed) == {
        _cache_key(endpoint, version=asked[scope][1])
        for scope in ("press", "all")
        for endpoint in ("automated-analysis", "cluster-groups")
    }

    # Advancing updated_at changes the cache version (fp) written by precompute_clusters.py to match the API.
    warmed.clear()
    monkeypatch.setattr(main.storage, "get_cases_last_updated", lambda: "2099-01-01T00:00:00")
    monkeypatch.setattr(main, "_case_updated_cache", None)
    monkeypatch.setattr(main, "_case_updated_cache_time", 0.0)
    monkeypatch.setattr(main, "_CASE_COUNT_TTL", 0)
    assert script.main() == 0
    asked_after = {scope: main.scoped_corpus(scope)[:2] for scope in ("press", "all")}
    assert asked_after["press"][1] != asked["press"][1] and asked_after["all"][1] != asked["all"][1]
    assert set(warmed) == {
        _cache_key(endpoint, version=asked_after[scope][1])
        for scope in ("press", "all")
        for endpoint in ("automated-analysis", "cluster-groups")
    }


def test_a_stored_analysis_that_names_a_releases_court_case_is_served(client, monkeypatch):
    main = sys.modules["caselinker_court_views_app"]
    row = main.scoped_corpus("all")[0]
    analysis = {"case_groups": [], "triaged_cases": [{"id": PRESS, "court_case_ids": [COURT]}], "summary": {"total_cases": 2}}
    monkeypatch.setattr(main, "_automated_analysis_mem_cache", None)
    monkeypatch.setattr(main.storage, "get_automated_analysis_slim", lambda asked: analysis if asked == row else None, raising=False)
    served = get(client, "/api/automated-analysis", "all")
    assert (served.status_code, served.json().get("source")) == (200, "database")


def test_an_analysis_of_both_leaves_the_kept_court_cases_as_they_are():
    from caselinker.analysis.scope import join

    court = [{"id": "pacer_x_case_009", "linked_cases": [], "locations": ["Texas"]}]
    join([{"id": PRESS}], court)[-1]["locations"] = ["changed"]
    assert court[0]["locations"] == ["Texas"]


def test_what_documents_call_the_material_is_counted_from_each_kind(client, mcp, tmp_path, monkeypatch, capsys):
    from caselinker.cli import main as cli
    from caselinker.storage.storage import CaseStorage

    main = sys.modules["caselinker_court_views_app"]
    shutil.copy(main.storage.db_path, tmp_path / "said.db")
    with sqlite3.connect(tmp_path / "said.db") as db:
        db.execute("UPDATE cases SET raw_data = ? WHERE id = ?", (json.dumps({"case_text": "He had child pornography. The child porn was CSAM."}), PRESS))
        features = json.loads(db.execute("SELECT extracted_features FROM document_cases").fetchone()[0])
        assert features["wording"] == {}
        features["wording"] = {"child_pornography": {"filings": 1, "mentions": 4}}
        db.execute("UPDATE document_cases SET extracted_features = ?", (json.dumps(features),))
    monkeypatch.setattr(main, "storage", CaseStorage(str(tmp_path / "said.db")))
    monkeypatch.setattr(main, "_wording", (None, {}))
    counts = client.get("/api/wording").json()
    assert (counts["press"]["documents"], counts["pacer"]["documents"]) == (2, 3)
    said = {kind: {name: n for name, n in counts[kind]["wording"].items() if n["documents"]} for kind in counts}
    assert said == {
        "press": {"child_pornography": {"documents": 1, "mentions": 2}, "csam": {"documents": 1, "mentions": 1}},
        "pacer": {"child_pornography": {"documents": 1, "mentions": 4}},
    }
    assert run(mcp.get_wording_counts()) == counts
    capsys.readouterr()
    assert cli(["analyze", "wording", "--db", str(tmp_path / "said.db")]) == 0
    assert json.loads(capsys.readouterr().out) == counts
