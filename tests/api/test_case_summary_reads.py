"""Summary reads distinguish database failures from successful empty pages."""

from __future__ import annotations

import asyncio
import importlib.util
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from caselinker.storage import storage as sqlite_storage


@pytest.fixture
def summary_api(tmp_path, monkeypatch):
    import config

    db_path = tmp_path / "summaries.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "")  # unset means the Redis of this machine
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")

    name = "caselinker_summary_test_app"
    main_path = Path(__file__).resolve().parents[2] / "run" / "main.py"
    spec = importlib.util.spec_from_file_location(name, main_path)
    assert spec is not None and spec.loader is not None
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("INSERT INTO cases (id, source) VALUES (?, ?)", ("synthetic_case", "TEST"))
        conn.commit()
    with TestClient(main.app) as client:
        yield client


@pytest.mark.parametrize("by_ids", [False, True], ids=["chunk", "by-ids"])
def test_summary_reads_keep_successful_empty_results(summary_api, by_ids):
    client = summary_api
    if by_ids:
        found = client.post("/api/cases-summaries-by-ids", json={"ids": ["synthetic_case"]})
        empty = client.post("/api/cases-summaries-by-ids", json={"ids": ["absent_case"]})
    else:
        found = client.get("/api/cases-summaries-chunk", params={"offset": 0, "limit": 10})
        empty = client.get("/api/cases-summaries-chunk", params={"offset": 1, "limit": 10})
        assert empty.json()["count"] == 0

    assert found.status_code == empty.status_code == 200
    assert [case["id"] for case in found.json()["summaries"]] == ["synthetic_case"]
    assert empty.json()["summaries"] == []


def test_by_ids_lists_the_ids_that_match_no_case(summary_api):
    ids = ["no_such_case", "synthetic_case", "no_such_case", "another_missing"]
    response = summary_api.post("/api/cases-summaries-by-ids", json={"ids": ids})
    assert response.status_code == 200
    assert [case["id"] for case in response.json()["summaries"]] == ["synthetic_case"]
    assert response.json()["not_found"] == ["no_such_case", "another_missing"]


def test_by_ids_refuses_more_than_500_instead_of_shortening_the_answer(summary_api):
    ids = [f"case_{n}" for n in range(500)]
    at_limit = summary_api.post("/api/cases-summaries-by-ids", json={"ids": ids + ids})
    assert at_limit.status_code == 200
    assert at_limit.json()["not_found"] == ids

    over = summary_api.post("/api/cases-summaries-by-ids", json={"ids": ids + ["synthetic_case"]})
    assert over.status_code == 400
    assert over.json()["detail"] == {"error": "Too many case ids in one request", "sent": 501, "limit": 500}


def test_mcp_tool_sends_every_id_and_shows_what_is_missing(summary_api, monkeypatch):
    from caselinker_mcp import server

    async def api_post(path, body, **_kwargs):
        response = summary_api.post(path, json=body)
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text}")
        return response.json()

    monkeypatch.setattr(server, "api_post", api_post)
    out = asyncio.run(server.get_cases_by_ids(["synthetic_case", " no_such_case "]))
    assert out["not_found"] == ["no_such_case"]
    too_many = asyncio.run(server.get_cases_by_ids([f"case_{n}" for n in range(501)]))
    assert '"sent":501' in too_many["error"] and '"limit":500' in too_many["error"]
    assert "not_found" in server.get_cases_by_ids.__doc__


@pytest.mark.parametrize("by_ids", [False, True], ids=["chunk", "by-ids"])
def test_summary_read_failure_returns_503_and_closes_sqlite(summary_api, monkeypatch, by_ids):
    client = summary_api
    connections = []

    def open_database_without_schema(_path):
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        connections.append(conn)
        return conn

    monkeypatch.setattr(sqlite_storage, "get_connection", open_database_without_schema)
    try:
        if by_ids:
            response = client.post("/api/cases-summaries-by-ids", json={"ids": ["synthetic_case"]})
        else:
            response = client.get("/api/cases-summaries-chunk", params={"offset": 0, "limit": 10})

        assert response.status_code == 503
        assert response.json() == {"detail": "Case summaries unavailable"}
        assert len(connections) == 1
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connections[0].execute("SELECT 1")
    finally:
        for conn in connections:
            conn.close()


def test_case_count_failure_returns_503_and_closes_connection(summary_api, monkeypatch):
    client = summary_api
    assert client.get("/api/case-count").json() == {"count": 1, "press": 1, "pacer": 0, "linked": 0}

    connections = []

    def open_database_without_schema(_path):
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        connections.append(conn)
        return conn

    monkeypatch.setattr(sqlite_storage, "get_connection", open_database_without_schema)
    try:
        response = client.get("/api/case-count")
        assert response.status_code == 503
        assert response.json() == {"detail": "Case count unavailable"}
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            connections[0].execute("SELECT 1")
    finally:
        for conn in connections:
            conn.close()
