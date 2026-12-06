"""Proposal signatures. Offline. The live URL check is marked live."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from caselinker.gate import attest_parts, compare, export_case, screen_url
from caselinker.graph_canonical import canonical_graph, sha256_text, signing_canonical
from caselinker.pipeline import process, store
from caselinker.graphs.graph_generate import graph

PSC_PDF = Path("/tmp/psc-article.pdf")
KNOWN_GRAPH = "dc414166b4f5ee42deb1901450c3b7368f4063bdf68119c51c8a553ef5b32f7b"
URL = "https://www.justice.gov/usao-ndia/pr/fictional-ashcombe-sentenced"


def _turtle(case_id: str, extra: str = "") -> str:
    return (
        f"@prefix ex: <https://w3id.org/caselinker/resource/case/{case_id}/> .\n"
        f"<https://w3id.org/caselinker/resource/case/{case_id}> "
        f"<http://www.w3.org/1999/02/22-rdf-syntax-ns#type> "
        f"<https://cacontology.projectvic.org/core#Event> .\n"
        f"{extra}"
    )


def test_screen_rejects_non_public_and_unknown_hosts():
    assert screen_url("http://www.justice.gov/usao-ndia/pr/x") == "not_public"
    assert screen_url("https://example.com/pr/x") == "not_allowlisted"


def test_every_bounce_reason(monkeypatch, tmp_path):
    from caselinker.gate import Verdict, bounce_gate

    monkeypatch.setattr("caselinker.gate.host_is_public", lambda host: host != "127.0.0.1")
    assert bounce_gate("http://www.justice.gov/usao-ndia/pr/x").reason == "not_public"
    assert bounce_gate("https://example.com/pr/x").reason == "not_allowlisted"
    monkeypatch.setattr("caselinker.gate.allowlisted", lambda url: True)
    assert bounce_gate("https://127.0.0.1/pr/x").reason == "not_public"
    monkeypatch.setattr("caselinker.gate.allowlisted", lambda url: "justice.gov" in url)

    def thin(url, dest):
        return None

    monkeypatch.setattr("caselinker.gate.acquire", thin)
    assert bounce_gate("https://www.justice.gov/usao-ndia/pr/x").reason == "unreachable"

    def policy(url, dest):
        return {"germane": False, "title": "Awareness month", "body": "tips for parents"}

    monkeypatch.setattr("caselinker.gate.acquire", policy)
    assert bounce_gate("https://www.justice.gov/usao-ndia/pr/x").reason == "not_germane"

    def ok_pdf(url, dest):
        pdf = dest / "proposal.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        return {"pdf": pdf, "title": "t", "body": "b", "germane": True}

    monkeypatch.setattr("caselinker.gate.acquire", ok_pdf)
    monkeypatch.setattr("caselinker.pipeline.process", lambda path: [{}])
    assert bounce_gate("https://www.justice.gov/usao-ndia/pr/x").reason == "invalid_record"

    monkeypatch.setattr(
        "caselinker.pipeline.process",
        lambda path: [{"id": "doj_ceos_2026_001", "source": "DOJ CEOS", "case_text": "sentenced"}],
    )
    monkeypatch.setattr(
        "caselinker.graphs.graph_generate.graph",
        lambda ids, out, db_path: {"generated": [], "skipped": [], "failed": [{"case_id": ids[0]}], "out_dir": str(out)},
    )
    monkeypatch.setattr("caselinker.pipeline.store", lambda cases, db: 1)
    assert bounce_gate("https://www.justice.gov/usao-ndia/pr/x").reason == "invalid_graph"

    corpus = tmp_path / "corpus.db"
    import sqlite3
    conn = sqlite3.connect(corpus)
    conn.execute("create table cases (id text, source_url text)")
    conn.execute(
        "insert into cases values (?, ?)",
        ("doj_safe_childhood_2026_410", "https://www.justice.gov/usao-ndia/pr/x"),
    )
    conn.execute(
        "create table case_fingerprints (case_id text, fingerprint text, normalization_version text)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        "caselinker.graphs.graph_generate.graph",
        lambda ids, out, db_path: {"generated": list(ids), "skipped": [], "failed": [], "out_dir": str(out)},
    )
    # graph is patched to succeed, but duplicate is checked before graph.
    assert bounce_gate("https://www.justice.gov/usao-ndia/pr/x", corpus_db=str(corpus)).reason == "duplicate"


def test_signature_changes_when_a_triple_or_the_source_changes_and_version_is_separate():
    base = attest_parts(URL, source_text="Ashcombe was sentenced for child pornography.", turtle=_turtle("doj_ceos_2026_001"), case_id="doj_ceos_2026_001", python="3.12")
    again = attest_parts(URL, source_text="Ashcombe was sentenced for child pornography.", turtle=_turtle("doj_ceos_2026_001"), case_id="doj_ceos_2026_001", python="3.12")
    assert again.signature == base.signature
    edited = attest_parts(
        URL,
        source_text="Ashcombe was sentenced for child pornography.",
        turtle=_turtle("doj_ceos_2026_001", '<https://example.test/a> <https://example.test/b> "no" .\n'),
        case_id="doj_ceos_2026_001",
        python="3.12",
    )
    assert compare(edited, base) == "signature_mismatch"
    changed_source = attest_parts(
        URL,
        source_text="Ashcombe was sentenced for a different offense.",
        turtle=_turtle("doj_ceos_2026_001"),
        case_id="doj_ceos_2026_001",
        python="3.12",
    )
    assert compare(changed_source, base) == "source_changed"
    other_python = attest_parts(
        URL,
        source_text="Ashcombe was sentenced for child pornography.",
        turtle=_turtle("doj_ceos_2026_001"),
        case_id="doj_ceos_2026_001",
        python="3.13",
    )
    assert compare(other_python, base) == "version_mismatch"


def test_model_stack_drift_is_a_version_mismatch():
    base = attest_parts(
        URL,
        source_text="Ashcombe was sentenced for child pornography.",
        turtle=_turtle("doj_ceos_2026_001"),
        case_id="doj_ceos_2026_001",
        python="3.12",
    )
    for name in ("spacy", "stanza", "torch", "transformers", "sentence-transformers"):
        assert base.model_versions[name] not in ("", "missing")
    drifted = dict(base.model_versions)
    drifted["torch"] = "0"
    other = attest_parts(
        URL,
        source_text="Ashcombe was sentenced for child pornography.",
        turtle=_turtle("doj_ceos_2026_001"),
        case_id="doj_ceos_2026_001",
        python="3.12",
        model_versions=drifted,
    )
    assert compare(other, base) == "version_mismatch"
    assert other.signature != base.signature


def test_signing_digest_ignores_the_case_id():
    first = signing_canonical(_turtle("doj_ceos_2026_001"), "doj_ceos_2026_001")
    second = signing_canonical(_turtle("doj_ceos_2026_002"), "doj_ceos_2026_002")
    assert sha256_text(first) == sha256_text(second)
    assert "doj_ceos_2026_001" not in first


def test_export_uses_the_safe_childhood_prefix():
    case = {"id": "doj_ceos_2026_001", "source": "DOJ CEOS", "case_text": "Project Safe Childhood sentenced."}
    turtle = _turtle("doj_ceos_2026_001")
    exported, text = export_case(case, turtle, "https://www.justice.gov/usao-ndny/pr/example")
    assert exported["id"] == "doj_safe_childhood_2026_001"
    assert exported["source"] == "DOJ SAFE CHILDHOOD"
    assert "doj_safe_childhood_2026_001" in text
    assert "doj_ceos_2026_001" not in text


@pytest.mark.skipif(not PSC_PDF.is_file(), reason="API-built release PDF is local to this check")
def test_known_release_digest_holds_when_the_database_already_has_cases(tmp_path):
    cases = process(str(PSC_PDF))
    assert len(cases) == 1
    empty = tmp_path / "empty.db"
    occupied = tmp_path / "occupied.db"
    store([{"id": "other_2020_001", "source": "OTHER"}], str(occupied))
    store(cases, str(empty))
    store(cases, str(occupied))
    digests = []
    signing = []
    for db in (empty, occupied):
        out = tmp_path / db.stem
        result = graph([cases[0]["id"]], out, db_path=db)
        assert result["failed"] == []
        turtle = (out / f"{cases[0]['id']}.ttl").read_text(encoding="utf-8")
        digests.append(sha256_text(canonical_graph(turtle)))
        signing.append(sha256_text(signing_canonical(turtle, cases[0]["id"])))
        assert cases[0]["id"] in turtle
    assert digests == [KNOWN_GRAPH, KNOWN_GRAPH]
    assert signing[0] == signing[1]
    swapped = (tmp_path / "empty" / f"{cases[0]['id']}.ttl").read_text(encoding="utf-8")
    swapped = swapped.replace(cases[0]["id"], "doj_ceos_2026_099")
    assert sha256_text(signing_canonical(swapped, "doj_ceos_2026_099")) == signing[0]
