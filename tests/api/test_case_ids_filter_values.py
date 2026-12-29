"""A filter value with a capital or a typo is never a silent count of 0 (#207)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

CASES = {
    "case_a": {
        "relationship": "father",
        "platforms": ["Snapchat"],
        "severity": ["infant", "very_young"],
        "features": {
            "agencies_involved": ["FBI", "DeKalb County Sheriff's Office"],
            "investigation_types": ["cybertip"],
        },
        "status": "sentenced",
    },
    "case_b": {
        "relationship": None,
        "platforms": ["Kik"],
        "severity": [],
        "features": {
            "agencies_involved": ["Dekalb County Sheriff's Office"],
            "investigation_types": ["undercover"],
        },
        "status": "pleaded_guilty",
    },
}


@pytest.fixture
def filter_api(tmp_path, monkeypatch):
    import config

    db_path = tmp_path / "filters.db"
    monkeypatch.setattr(config, "DATABASE_PATH", str(db_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")

    name = "caselinker_filter_values_test_app"
    main_path = Path(__file__).resolve().parents[2] / "run" / "main.py"
    spec = importlib.util.spec_from_file_location(name, main_path)
    assert spec is not None and spec.loader is not None
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)

    with TestClient(main.app) as client:
        client.db_path = db_path
        yield client


@pytest.fixture
def filled_api(filter_api):
    with closing(sqlite3.connect(filter_api.db_path)) as conn:
        for case_id, case in CASES.items():
            conn.execute(
                "INSERT INTO cases (id, source, date_start, relationship_to_victim, platforms_used, "
                "severity_indicators, extracted_features) VALUES (?, 'TEST', '2024-05-01', ?, ?, ?, ?)",
                (case_id, case["relationship"], json.dumps(case["platforms"]),
                 json.dumps(case["severity"]), json.dumps(case["features"])),
            )
            conn.execute(
                "INSERT INTO prosecution_outcomes (case_id, status, charges, sentences) VALUES (?, ?, '[]', '[]')",
                (case_id, case["status"]),
            )
        conn.commit()
    return filter_api


def _get(client, **params):
    return client.get("/api/case-ids-by-filter", params=params)


@pytest.mark.parametrize(
    "field, value, expected",
    [
        ("severity_indicator", "Infant", ["case_a"]),
        ("severity_indicator", "very young", ["case_a"]),
        ("prosecution_status", "Sentenced", ["case_a"]),
        ("prosecution_status", "Pleaded Guilty", ["case_b"]),
        ("relationship", "Father", ["case_a"]),
        ("organization", "fbi", ["case_a"]),
        ("organization", "Dekalb County Sheriff's Office", ["case_a", "case_b"]),
        ("platform", "snapchat", ["case_a"]),
        ("investigation_type", "CyberTip", ["case_a"]),
    ],
)
def test_capitals_and_underscores_do_not_matter(filled_api, field, value, expected):
    response = _get(filled_api, **{field: value})
    assert response.status_code == 200
    assert sorted(response.json()["case_ids"]) == expected


@pytest.mark.parametrize(
    "field, value, closest",
    [
        ("platform", "Snapchatt", ["Snapchat"]),
        ("prosecution_status", "guilty", ["pleaded_guilty"]),
        ("severity_indicator", "infnt", ["infant"]),
        ("organization", "zzzz", []),
    ],
)
def test_unknown_value_is_400_with_the_closest_stored_values(filled_api, field, value, closest):
    response = _get(filled_api, **{field: value})
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["unknown"] == {field: value}
    assert detail["suggestions"] == {field: closest}


def test_unknown_value_is_reported_when_another_filter_is_valid(filled_api):
    response = _get(filled_api, platform="Kik", severity_indicator="infnt")
    assert response.status_code == 400
    assert response.json()["detail"]["unknown"] == {"severity_indicator": "infnt"}


@pytest.mark.parametrize(
    "params",
    [{"platform": "Kik", "severity_indicator": "infant"}, {"year": "1999"}, {"age_range": "90-95"}],
)
def test_valid_filters_that_match_no_case_stay_zero(filled_api, params):
    response = _get(filled_api, **params)
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_empty_corpus_is_zero_not_an_unknown_value(filter_api):
    response = _get(filter_api, platform="Snapchat")
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_mcp_tools_pass_on_the_suggestions(filled_api, monkeypatch):
    from caselinker_mcp import server

    async def api_get(path, params=None, **_kwargs):
        from caselinker_mcp.client import _http_error_payload

        response = filled_api.get(path, params=params)
        if response.status_code >= 400:
            request = httpx.Request("GET", "http://test" + path)
            exc = httpx.HTTPStatusError("bad", request=request, response=httpx.Response(
                response.status_code, content=response.content, request=request))
            raise RuntimeError(_http_error_payload(exc)["error"])
        return response.json()

    monkeypatch.setattr(server, "api_get", api_get)
    out = asyncio.run(server.get_case_ids_by_filter(platform="Snapchatt"))
    assert "No case has this value: platform=Snapchatt" in out["error"]
    assert '"Snapchat"' in out["error"]

    cohort = asyncio.run(server.build_conduct_cohort(platform="Snapchatt"))
    assert cohort["failed_step"] == "platform"
    assert '"Snapchat"' in cohort["error"]
