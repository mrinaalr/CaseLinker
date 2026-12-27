"""caselinker serve and caselinker-mcp stay on localhost and an empty database."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from caselinker.cli import main


def test_serve_binds_localhost_and_ignores_a_hosted_database(monkeypatch, tmp_path):
    seen = {}

    def run_app(app, port):
        seen["app"] = app
        seen["port"] = port
        seen["db"] = os.environ["CASELINKER_SERVE_DB"]
        seen["flag"] = os.environ["CASELINKER_SERVE"]
        seen["database_url"] = os.environ.get("DATABASE_URL")

    monkeypatch.setenv("DATABASE_URL", "postgres://hosted.example/corpus")
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9999")
    monkeypatch.setattr("caselinker.serve.load_app", lambda: "app")
    monkeypatch.setattr("caselinker.serve.run_app", run_app)
    db = tmp_path / "empty.db"
    assert main(["serve", "--db", str(db), "--port", "8000"]) == 0
    assert seen["app"] == "app"
    assert seen["port"] == 8000
    assert seen["flag"] == "1"
    assert seen["database_url"] is None
    assert Path(seen["db"]) == db.resolve()
    assert "caselinker.db" not in seen["db"]
    assert os.environ.get("CASELINKER_SERVE") != "1"
    assert os.environ.get("DATABASE_URL") == "postgres://hosted.example/corpus"


def test_serve_default_database_is_outside_the_checkout(monkeypatch, tmp_path):
    seen = {}

    def run_app(app, port):
        seen["db"] = os.environ["CASELINKER_SERVE_DB"]
        seen["flag"] = os.environ["CASELINKER_SERVE"]

    monkeypatch.delenv("CASELINKER_SERVE_DB", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr("caselinker.serve.load_app", lambda: "app")
    monkeypatch.setattr("caselinker.serve.run_app", run_app)
    assert main(["serve"]) == 0
    db = Path(seen["db"])
    assert db == (tmp_path / ".caselinker" / "serve.db").resolve()
    assert seen["flag"] == "1"
    assert "CASELINKER_SERVE" not in os.environ


def test_run_app_ignores_host_and_port_env(monkeypatch):
    import uvicorn

    called = {}

    def run(app, host, port, reload):
        called["app"] = app
        called["host"] = host
        called["port"] = port
        called["reload"] = reload

    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "9999")
    monkeypatch.setattr(uvicorn, "run", run)
    from caselinker.serve import run_app

    run_app("app", 8000)
    assert called == {"app": "app", "host": "127.0.0.1", "port": 8000, "reload": False}


def test_mcp_command_defaults_to_the_local_api(monkeypatch):
    import caselinker_mcp.client as client
    from caselinker_mcp.command import LOCAL_API, apply_local_default

    monkeypatch.delenv("CASELINKER_API_URL", raising=False)
    client.BASE_URL = "https://caselinker.up.railway.app"
    assert apply_local_default() == LOCAL_API
    assert client.BASE_URL == LOCAL_API

    monkeypatch.setenv("CASELINKER_API_URL", "https://caselinker.up.railway.app")
    assert apply_local_default() == "https://caselinker.up.railway.app"
    assert client.BASE_URL == "https://caselinker.up.railway.app"


def test_serve_database_path_reads_the_env(monkeypatch, tmp_path):
    from caselinker.serve import serve_database_path

    target = tmp_path / "named" / "cases.db"
    monkeypatch.setenv("CASELINKER_SERVE_DB", str(target))
    assert serve_database_path() == target.resolve()
    assert target.parent.is_dir()
