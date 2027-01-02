"""Routes, request schemas, and response schemas stay as OpenAPI publishes them."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import pytest

from tests.api.openapi_surface import api_surface

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "api_surface.json"
_APP_NAME = "caselinker_run_main_surface"


def load_app():
    """Load the API against an empty SQLite file, not the corpus database."""
    if _APP_NAME in sys.modules:
        return sys.modules[_APP_NAME]
    import config

    scratch = Path(tempfile.mkdtemp(prefix="caselinker-api-surface-")) / "empty.db"
    previous = config.DATABASE_PATH
    config.DATABASE_PATH = str(scratch)
    try:
        spec = importlib.util.spec_from_file_location(_APP_NAME, ROOT / "run" / "main.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        sys.modules[_APP_NAME] = module
        spec.loader.exec_module(module)
    finally:
        config.DATABASE_PATH = previous
    assert Path(module.db_path).resolve() == scratch.resolve()
    assert Path(module.db_path).resolve() != (ROOT / "caselinker.db").resolve()
    return module


def test_api_surface_matches_the_fixture():
    if not FIXTURE.is_file():
        pytest.fail(f"missing {FIXTURE.name}")
    got = api_surface(load_app().app.openapi())
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert got == expected


def test_api_surface_comparison_catches_a_new_route():
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))
    changed = json.loads(FIXTURE.read_text(encoding="utf-8"))
    changed["paths"]["/api/not-a-route"] = {
        "get": {"parameters": [], "requestBody": None, "responses": {}}
    }
    assert changed != expected


def test_surface_records_methods_parameters_and_response_codes():
    surface = json.loads(FIXTURE.read_text(encoding="utf-8"))
    sparql = surface["paths"]["/sparql"]
    assert set(sparql) == {"get", "post"}
    assert sparql["post"]["responses"]
    cases = surface["paths"]["/api/cases/{case_id}"]["get"]
    names = [param["name"] for param in cases["parameters"]]
    assert "case_id" in names
    again = json.loads(json.dumps(surface, indent=2, sort_keys=True, ensure_ascii=False))
    assert again == surface


def test_version_matches_pyproject_across_all_surfaces(monkeypatch):
    import importlib.metadata
    import tomllib

    import caselinker
    import caselinker.cli as cli

    expected = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    app_module = load_app()

    assert getattr(caselinker, "__version__", None) == expected
    assert cli._version() == expected
    assert app_module.app.version == expected
    assert app_module.app.openapi()["info"]["version"] == expected
    assert app_module.api_root()["version"] == expected

    def _not_found(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", _not_found)
    assert caselinker.get_version() == expected
