"""A mistyped page URL in a browser gets the menu; programs still get JSON."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "run"

_spec = importlib.util.spec_from_file_location("caselinker_run_main_browser_404", RUN / "main.py")
main = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
sys.modules["caselinker_run_main_browser_404"] = main
_spec.loader.exec_module(main)


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


def test_browser_gets_html_404_with_menu_and_search_link(client):
    r = client.get("/serach", headers={"Accept": "text/html"})
    assert r.status_code == 404
    assert "text/html" in r.headers["content-type"]
    assert "Page not found" in r.text
    assert "/serach" in r.text
    assert '<a href="/search">Go to Search</a>' in r.text
    for href in ("/", "/analysis", "/explore", "/sources", "/audit"):
        assert f'href="{href}"' in r.text


def test_non_html_client_keeps_json_404(client):
    r = client.get("/serach", headers={"Accept": "application/json"})
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}


def test_api_paths_keep_json_404_even_in_a_browser(client):
    r = client.get("/api/nothing-here", headers={"Accept": "text/html"})
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}


def test_path_is_escaped_as_text_only(client):
    r = client.get("/<script>alert(1)</script>", headers={"Accept": "text/html"})
    assert r.status_code == 404
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text
