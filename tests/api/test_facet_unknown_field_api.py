"""Unknown or malformed facet filters are a 400 from the API, never a silent no-filter (#193)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def facet_api(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "facets.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")

    name = "caselinker_facet_unknown_field_test_app"
    main_path = Path(__file__).resolve().parents[2] / "run" / "main.py"
    spec = importlib.util.spec_from_file_location(name, main_path)
    assert spec is not None and spec.loader is not None
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)

    with TestClient(main.app) as client:
        yield client


def test_facet_tree_unknown_constraint_field_is_400(facet_api):
    response = facet_api.get(
        "/api/facet-tree",
        params={"facet_constraints": '{"platform":["Snapchat"]}'},
    )
    assert response.status_code == 400
    assert "platform" in response.json()["detail"]["unknown"]


def test_facet_tree_malformed_constraints_is_400(facet_api):
    response = facet_api.get("/api/facet-tree", params={"facet_constraints": "notjson"})
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "facet_constraints must be a JSON object"


def test_facet_tree_unknown_include_facet_is_400(facet_api):
    response = facet_api.get("/api/facet-tree", params={"include_facets": "platform"})
    assert response.status_code == 400
    assert "platform" in response.json()["detail"]["unknown"]


def test_facet_cohort_members_unknown_constraint_field_is_400(facet_api):
    response = facet_api.post(
        "/api/facet-cohort-members",
        json={"facet_constraints": {"platform": ["Snapchat"]}},
    )
    assert response.status_code == 400
    assert "platform" in response.json()["detail"]["unknown"]
