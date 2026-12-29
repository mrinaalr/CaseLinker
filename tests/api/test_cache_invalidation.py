"""Cached API answers refresh when stored cases change in place (#251)."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def _make_case(case_id: str, platform: str, text: str) -> dict:
    return {
        "id": case_id,
        "source": "TEST",
        "source_url": f"https://example.test/{case_id}",
        "date_range": {"start": "2024-06-01", "end": "2024-06-01"},
        "platforms_used": [platform],
        "case_topics": ["possession"],
        "severity_indicators": [],
        "tags": [],
        "raw_data": {"source_file": f"{case_id}.pdf", "case_text": text},
    }


@pytest.fixture
def api(tmp_path, monkeypatch):
    """Fresh FastAPI app backed by a temporary SQLite DB and a dict-backed cache."""
    import config

    db_path = tmp_path / "cache_invalidation.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")
    monkeypatch.setenv("CACHE_CLEAR_TOKEN", "test-clear-token")

    name = "caselinker_cache_invalidation_app"
    spec = importlib.util.spec_from_file_location(name, ROOT / "run" / "main.py")
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)

    cache: dict = {}

    def _dict_cache_key(endpoint: str, **kwargs) -> str:
        params = "_".join(f"{k}:{v}" for k, v in sorted(kwargs.items()))
        return f"caselinker:{endpoint}:{params}" if params else f"caselinker:{endpoint}"

    def _clear_dict_cache() -> int:
        n = len(cache)
        cache.clear()
        return n

    monkeypatch.setattr(main, "REDIS_AVAILABLE", True)
    monkeypatch.setattr(main, "get_cache_key", _dict_cache_key)
    monkeypatch.setattr(main, "get_cached", lambda key: cache.get(key))
    monkeypatch.setattr(main, "set_cached", lambda key, value, ttl=0: cache.update({key: value}) or True)
    monkeypatch.setattr(main, "clear_all_cache", _clear_dict_cache, raising=False)

    for idx in range(1, 4):
        assert main.storage.store_case(
            _make_case(f"test_2024_00{idx}", "Kik", f"Case {idx} involved child pornography on Kik.")
        )
    # Reset startup count cache (seeded at 0 during import) so warm-up caches under count=3.
    main._case_count_cache = None
    main._case_count_cache_time = 0.0

    with TestClient(main.app) as client:
        client.cache = cache
        client.main = main
        yield client


def _update_all_cases_to_discord(storage) -> None:
    for idx in range(1, 4):
        assert storage.store_case(
            _make_case(f"test_2024_00{idx}", "Discord", f"Case {idx} involved CSAM on Discord.")
        )


def test_updating_cases_in_place_invalidates_cached_routes(api, monkeypatch):
    # Warm all cached routes with the initial Kik corpus (count=3).
    tags_before = api.get("/api/tags").json()
    assert tags_before["platforms_used"] == ["Kik"]

    tree_before = api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json()
    assert "Kik" in json.dumps(tree_before)

    distinct_before = api.get("/api/facet-distinct").json()
    assert distinct_before["facets"]["platforms_used"]["values"] == ["Kik"]

    kik_before = api.get("/api/case-ids-by-filter?platform=Kik").json()
    assert kik_before["count"] == 3

    wording_before = api.get("/api/wording").json()
    assert wording_before["press"]["wording"]["child_pornography"]["documents"] == 3

    # Update the exact same 3 case ids from Kik -> Discord (count stays 3, ids unchanged).
    _update_all_cases_to_discord(api.main.storage)

    # Simulate the case-count/version TTL elapsing so the API checks DB metadata again.
    monkeypatch.setattr(api.main, "_CASE_COUNT_TTL", 0)

    tags_after = api.get("/api/tags").json()
    assert tags_after["platforms_used"] == ["Discord"]

    tree_after = api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json()
    assert "Discord" in json.dumps(tree_after)
    assert "Kik" not in json.dumps(tree_after)

    distinct_after = api.get("/api/facet-distinct").json()
    assert distinct_after["facets"]["platforms_used"]["values"] == ["Discord"]

    kik_after = api.get("/api/case-ids-by-filter?platform=Kik")
    assert kik_after.status_code == 400
    discord_after = api.get("/api/case-ids-by-filter?platform=Discord").json()
    assert discord_after["count"] == 3

    wording_after = api.get("/api/wording").json()
    assert wording_after["press"]["wording"]["csam"]["documents"] == 3


def test_cache_clear_clears_redis_and_in_memory_answers(api):
    # Warm in-memory + Redis caches with the initial Kik corpus.
    assert api.get("/api/tags").json()["platforms_used"] == ["Kik"]
    assert "Kik" in json.dumps(api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json())
    assert api.get("/api/facet-distinct").json()["facets"]["platforms_used"]["values"] == ["Kik"]
    assert api.get("/api/case-ids-by-filter?platform=Kik").json()["count"] == 3
    assert api.get("/api/wording").json()["press"]["wording"]["child_pornography"]["documents"] == 3

    # Mutate stored cases while _CASE_COUNT_TTL (30s) has NOT expired.
    _update_all_cases_to_discord(api.main.storage)

    # Clear caches explicitly via POST /api/cache/clear.
    resp = api.post("/api/cache/clear?token=test-clear-token")
    assert resp.status_code == 200
    assert resp.json().get("success") is True
    assert api.cache == {}

    # Every route must immediately return the updated Discord corpus.
    assert api.get("/api/tags").json()["platforms_used"] == ["Discord"]
    tree_after = api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json()
    assert "Discord" in json.dumps(tree_after)
    assert "Kik" not in json.dumps(tree_after)
    assert api.get("/api/facet-distinct").json()["facets"]["platforms_used"]["values"] == ["Discord"]
    assert api.get("/api/case-ids-by-filter?platform=Kik").status_code == 400
    assert api.get("/api/case-ids-by-filter?platform=Discord").json()["count"] == 3
    assert api.get("/api/wording").json()["press"]["wording"]["csam"]["documents"] == 3


def test_unchanged_corpus_is_served_from_cache(api, monkeypatch):
    # Populate caches once.
    assert api.get("/api/tags").json()["platforms_used"] == ["Kik"]
    assert "Kik" in json.dumps(api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json())
    assert api.get("/api/facet-distinct").json()["facets"]["platforms_used"]["values"] == ["Kik"]
    assert api.get("/api/case-ids-by-filter?platform=Kik").json()["count"] == 3
    assert api.get("/api/stats").json()["total_cases"] == 3

    def fail_db(*_args, **_kwargs):
        raise AssertionError("Unchanged corpus should have been served from cache")

    monkeypatch.setattr(api.main.storage, "get_all_cases", fail_db)
    monkeypatch.setattr(api.main.storage, "get_cases_slim_chunk", fail_db)

    assert api.get("/api/tags").json()["platforms_used"] == ["Kik"]
    assert "Kik" in json.dumps(api.get("/api/facet-tree?include_facets=platforms_used&max_depth=1").json())
    assert api.get("/api/facet-distinct").json()["facets"]["platforms_used"]["values"] == ["Kik"]
    assert api.get("/api/case-ids-by-filter?platform=Kik").json()["count"] == 3
    assert api.get("/api/stats").json()["total_cases"] == 3


def test_backfill_stored_locations_updates_updated_at(tmp_path):
    from caselinker.storage.storage import CaseStorage

    db_path = tmp_path / "backfill.db"
    storage = CaseStorage(str(db_path))
    assert storage.store_case({
        "id": "loc_2024_001",
        "source": "TEST",
        "raw_data": {
            "source_file": "loc.pdf",
            "case_text": "The charge was filed in the Southern District of Texas.",
        },
        "locations": ["the Southern District"],
        "created_at": "2020-01-01T00:00:00",
        "updated_at": "2020-01-01T00:00:00",
    })
    before = sqlite3.connect(db_path).execute(
        "SELECT updated_at FROM cases WHERE id = 'loc_2024_001'"
    ).fetchone()[0]

    script = ROOT / "scripts" / "run" / "backfill_stored_locations.py"
    spec = importlib.util.spec_from_file_location("backfill_locations_test", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    report = mod.apply_backfill(db_path)

    assert report["changed_cases"] == ["loc_2024_001"]
    after = sqlite3.connect(db_path).execute(
        "SELECT updated_at FROM cases WHERE id = 'loc_2024_001'"
    ).fetchone()[0]
    assert after != before
