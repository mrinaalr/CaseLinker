"""A failed database read answers 503. It is not an empty corpus, and it is not kept in a cache (#213)."""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from caselinker.storage import storage as sqlite_storage

ROUTES = [
    "/api/stats", "/api/location-stats", "/api/facet-distinct", "/api/facet-tree", "/api/technology-revolver",
    "/api/tags", "/api/stats-detailed", "/api/case-ids-by-filter?platform=kik", "/api/cluster-groups", "/api/automated-analysis",
]
SECRET = "connection to db.internal lost"


@pytest.fixture
def api(tmp_path, monkeypatch):
    """The API on a database with one case, and a cache that keeps whatever it is given."""
    import config

    db_path = tmp_path / "failed_reads.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "")  # unset means the Redis of this machine
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")

    name = "caselinker_failed_reads_app"
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / "run" / "main.py")
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)
    cache = {}
    monkeypatch.setattr(main, "get_cached", cache.get)
    monkeypatch.setattr(main, "set_cached", lambda key, value, ttl=0: cache.update({key: value}))
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("INSERT INTO cases (id, source) VALUES (?, ?)", ("synthetic_case", "TEST"))
        conn.commit()
    with TestClient(main.app) as client:
        client.cache, client.main = cache, main
        yield client


def lost(*_args, **_kwargs):
    raise sqlite3.OperationalError(SECRET)


def check(answer, cache):
    assert answer.status_code == 503
    assert SECRET not in answer.text and "Traceback" not in answer.text
    assert not cache


@pytest.mark.parametrize("scope", ["all", "press", "pacer"])
@pytest.mark.parametrize("route", ROUTES)
def test_no_connection_answers_503(api, monkeypatch, route, scope):
    monkeypatch.setattr(sqlite_storage, "get_connection", lost)
    check(api.get(f"{route}{'&' if '?' in route else '?'}scope={scope}"), api.cache)


@pytest.mark.parametrize("scope", ["all", "press"])
@pytest.mark.parametrize("route", ROUTES)
def test_a_connection_lost_while_running_answers_503(api, monkeypatch, route, scope):
    api.main.get_case_count(), api.main._court_cases()  # both are kept for a while, so only the cases themselves are read again
    monkeypatch.setattr(sqlite_storage, "get_connection", lost)
    check(api.get(f"{route}{'&' if '?' in route else '?'}scope={scope}"), api.cache)


@pytest.mark.parametrize("scope", ["all", "press"])
def test_stats_counts_the_cases_as_soon_as_the_database_is_back(api, monkeypatch, scope):
    api.main.get_case_count(), api.main._court_cases()
    with monkeypatch.context() as down:
        down.setattr(sqlite_storage, "get_connection", lost)
        assert api.get("/api/stats", params={"scope": scope}).status_code == 503
    back = api.get("/api/stats", params={"scope": scope})
    assert back.status_code == 200 and back.json()["total_cases"] == 1


def test_a_failed_read_keeps_the_court_cases_read_before(api, monkeypatch):
    before = [{"id": "pacer_synthetic", "linked_cases": []}]
    monkeypatch.setattr(api.main, "_court_cache", (1.0, before, "v"))
    monkeypatch.setattr(sqlite_storage, "get_connection", lost)
    assert api.main._court_cases() == before
