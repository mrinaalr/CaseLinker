"""GET/POST platform transitions read the release and mask people (#25)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "Storage Layer"))

from storage import CaseStorage  # noqa: E402

MOVE = (
    "He met people on Snapchat, and Corin Ashcombe, 41, moved the conversations to Telegram."
)
COUSE = "The accounts named were Instagram, Snapchat, and Discord."


@pytest.fixture
def api(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    store = CaseStorage(str(path))
    store.store_case({
        "id": "move",
        "source": "DOJ SAFE CHILDHOOD",
        "platforms_used": ["Telegram", "Snapchat"],
        "raw_data": {"source_file": "t.pdf", "case_text": MOVE, "case_id": "move"},
    })
    store.store_case({
        "id": "couse",
        "source": "DOJ SAFE CHILDHOOD",
        "platforms_used": ["Discord", "Instagram", "Snapchat"],
        "raw_data": {"source_file": "t.pdf", "case_text": COUSE, "case_id": "couse"},
    })
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("SKIP_STARTUP_WARMUP", "1")
    spec = importlib.util.spec_from_file_location("caselinker_run_main_pathways", ROOT / "run" / "main.py")
    main = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["caselinker_run_main_pathways"] = main
    spec.loader.exec_module(main)
    monkeypatch.setattr(main, "storage", store)
    return main


def test_one_case_keeps_the_stored_set_and_masks_the_excerpt(api):
    body = TestClient(api.app).get("/api/cases/move/platform-transitions").json()
    dumped = json.dumps(body)
    assert "Ashcombe" not in dumped and "Corin" not in dumped
    assert "case_text" not in body and "raw_data" not in body
    assert body["platforms_used"] == ["Telegram", "Snapchat"]
    assert [row["platform"] for row in body["platform_events"]] == ["Snapchat", "Telegram"]
    assert body["transitions"][0]["from"] == "Snapchat"
    assert body["transitions"][0]["to"] == "Telegram"
    assert body["transitions"][0]["basis"] == "stated"
    assert body["co_occurrence_is_not_a_transition"] is True
    assert body["computed_from"] == "case_text"


def test_missing_case_is_404(api):
    got = TestClient(api.app).get("/api/cases/missing/platform-transitions")
    assert got.status_code == 404


def test_mcp_tool_refuses_a_corpus_scan():
    import asyncio

    from caselinker_mcp import server

    fn = getattr(server.get_platform_transitions, "fn", server.get_platform_transitions)
    out = asyncio.run(fn())
    assert out["interpretation_kind"] == "stated_platform_transitions"
    assert "does not scan" in out["error"]


def test_cohort_returns_the_stated_edge_only(api):
    got = TestClient(api.app).post(
        "/api/platform-transitions",
        json={"case_ids": ["couse", "move", "missing", "move"]},
    )
    assert got.status_code == 200
    body = got.json()
    assert body["n_requested"] == 3
    assert body["missing"] == ["missing"]
    assert body["n_with_stated_transition"] == 1
    assert body["n_without_stated_transition"] == 1
    assert [(row["from"], row["to"], row["case_ids"]) for row in body["edges"]] == [
        ("Snapchat", "Telegram", ["move"])
    ]
    assert "Ashcombe" not in json.dumps(body)
