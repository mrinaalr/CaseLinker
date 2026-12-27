"""Unknown facet field names and bad JSON are errors, not 'no filter' (#193)."""

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from caselinker_mcp.facet_local import _parse_constraints, _parse_include_facets


@pytest.fixture
def main(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "cases.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")
    name = "caselinker_facet_validation_app"
    path = Path(__file__).resolve().parents[2] / "run" / "main.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, mod)
    spec.loader.exec_module(mod)
    return mod


def test_api_rejects_bad_constraints_and_include_facets(main):
    for raw in ('{"platform":["Snapchat"]}', "notjson", "[1]"):
        with pytest.raises(HTTPException) as e:
            main._parse_facet_constraints_param(raw)
        assert e.value.status_code == 400
    with pytest.raises(HTTPException) as e:
        main._parse_include_facets_param("platform")
    assert e.value.status_code == 400 and "platforms_used" in e.value.detail


def test_api_routes_answer_400(main):
    from fastapi.testclient import TestClient

    c = TestClient(main.app)
    bad = '{"platform":["Snapchat"]}'
    assert c.get("/api/facet-tree", params={"facet_constraints": bad}).status_code == 400
    assert c.get("/api/facet-tree", params={"facet_constraints": "notjson"}).status_code == 400
    assert c.get("/api/facet-tree", params={"include_facets": "platform"}).status_code == 400
    r = c.post("/api/facet-cohort-members", json={"facet_constraints": {"platform": ["Snapchat"]}})
    assert r.status_code == 400


def test_api_valid_filters_unchanged(main):
    assert main._parse_facet_constraints_param('{"platforms_used":["Snapchat"]}') == {"platforms_used": ["Snapchat"]}
    assert main._parse_facet_constraints_param("") == {}
    assert main._parse_include_facets_param("") == []
    assert main._parse_include_facets_param("platforms_used") == ["platforms_used"]


@pytest.mark.parametrize("raw", ['{"platform":["Snapchat"]}', "notjson", {"platform": ["Snapchat"]}])
def test_mcp_rejects_bad_constraints(raw):
    with pytest.raises(ValueError):
        _parse_constraints(raw)


def test_mcp_rejects_unknown_include_facets_but_keeps_valid():
    with pytest.raises(ValueError):
        _parse_include_facets("platform")
    assert _parse_constraints('{"platforms_used":["Snapchat"]}') == {"platforms_used": ["Snapchat"]}
    assert _parse_include_facets("platforms_used") == ["platforms_used"]
    assert _parse_include_facets("") is None
