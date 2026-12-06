"""Proposal intake. The server does not fetch the URL."""

from __future__ import annotations

import json

import pytest

from tests.api.test_api_surface import load_app


@pytest.fixture()
def proposals(monkeypatch, tmp_path):
    monkeypatch.setenv("PROPOSALS_ENABLED", "1")
    monkeypatch.setenv("CASELINKER_PROPOSALS_DB", str(tmp_path / "proposals.db"))
    monkeypatch.setenv("PROPOSALS_ADMIN_TOKEN", "test-token")
    return load_app()


def _body(**overrides):
    payload = {
        "subject": "https://www.justice.gov/usao-ndia/pr/fictional-ashcombe-sentenced",
        "source_digest": "a" * 64,
        "graph_digest": "b" * 64,
        "caselinker_version": "0.5.0",
        "model_versions": {"en_core_web_sm": "3.8.0", "spacy": "3.8.11", "stanza": "1.12.1"},
        "python": "3.12",
        "signature": "c" * 64,
    }
    payload.update(overrides)
    return payload


def test_kill_switch_hides_proposals(monkeypatch, tmp_path):
    monkeypatch.delenv("PROPOSALS_ENABLED", raising=False)
    monkeypatch.setenv("CASELINKER_PROPOSALS_DB", str(tmp_path / "proposals.db"))
    from fastapi.testclient import TestClient

    client = TestClient(load_app().app)
    assert client.post("/api/proposals", json=_body()).status_code == 404


def test_intake_rejects_a_non_allowlisted_url_and_an_oversize_body(proposals):
    from fastapi.testclient import TestClient

    client = TestClient(proposals.app)
    refused = client.post("/api/proposals", json=_body(subject="https://example.com/pr/x"))
    assert refused.status_code == 400
    assert refused.json()["detail"] == "not_allowlisted"
    huge = json.dumps(_body()).encode() + b" " * 9000
    assert client.post("/api/proposals", content=huge, headers={"content-type": "application/json"}).status_code == 413


def test_queue_cap_and_review_does_not_approve_by_listing(proposals):
    from caselinker.proposals import PENDING_CAP, insert_proposal
    from fastapi.testclient import TestClient

    for _ in range(PENDING_CAP):
        insert_proposal(_body(), "203.0.113.8")
    client = TestClient(proposals.app)
    assert client.post("/api/proposals", json=_body()).status_code == 429
    listed = client.get("/api/proposals", headers={"X-Proposals-Token": "test-token"})
    assert listed.status_code == 200
    assert listed.json()
    assert all(item.get("status", "pending") == "pending" for item in listed.json())
    assert client.get("/api/proposals").status_code == 403
