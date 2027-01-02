"""Canonical TTL selection and N-Quads named-graph build."""

from __future__ import annotations

import sys

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

from caselinker.graphs.oxigraph_rebuild import CASE_GRAPH_BASE, build_nquads, canonical_ttl_paths, case_graph_iri, pool_label_for_path, provenance_graph_iri


def _write_ttl(path: Path, subject: str, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        f"<{subject}> rdfs:label \"{label}\" .\n",
        encoding="utf-8",
    )


def test_write_load_file_turns_case_turtle_into_nquads(tmp_path: Path):
    from caselinker.graphs.graph_generate import write_load_file
    from caselinker.graphs.oxigraph_rebuild import case_graph_iri

    case_id = "aa_2020_001"
    _write_ttl(
        tmp_path / f"{case_id}.ttl",
        f"https://w3id.org/caselinker/resource/case/{case_id}",
        "case",
    )
    path = write_load_file(tmp_path, [case_id, "missing_2020_001"])
    text = Path(path).read_text(encoding="utf-8")
    assert Path(path).name == "caselinker.nq"
    assert str(case_graph_iri(case_id)) in text
    assert write_load_file(tmp_path, ["missing_2020_001"]) == ""


def test_canonical_priority_universe_over_staging_big_bang_analysis(tmp_path: Path):
    shared = "case_shared"
    _write_ttl(tmp_path / "universe" / f"{shared}.ttl", "http://ex.org/u", "universe")
    _write_ttl(tmp_path / f"{shared}.ttl", "http://ex.org/s", "staging")
    _write_ttl(tmp_path / "big_bang" / f"{shared}.ttl", "http://ex.org/b", "big_bang")
    _write_ttl(tmp_path / "analysis" / f"{shared}.ttl", "http://ex.org/a", "analysis")

    _write_ttl(tmp_path / "only_staging.ttl", "http://ex.org/st", "staging-only")
    _write_ttl(tmp_path / "big_bang" / "only_bang.ttl", "http://ex.org/bb", "bang-only")
    _write_ttl(tmp_path / "analysis" / "only_analysis.ttl", "http://ex.org/an", "analysis-only")

    chosen = canonical_ttl_paths(tmp_path)
    assert chosen[shared] == tmp_path / "universe" / f"{shared}.ttl"
    assert chosen["only_staging"] == tmp_path / "only_staging.ttl"
    assert chosen["only_bang"] == tmp_path / "big_bang" / "only_bang.ttl"
    assert chosen["only_analysis"] == tmp_path / "analysis" / "only_analysis.ttl"
    assert pool_label_for_path(chosen[shared]) == "universe"
    assert pool_label_for_path(chosen["only_staging"], graph_root=tmp_path) == "staging"


def test_legacy_pacer_pool_is_not_a_case_source(tmp_path: Path):
    # PACER graphs come from a release (urn:caselinker:pacer:*), never from graph_output/pacer
    case_id = "ky_sp_2025_038"
    _write_ttl(tmp_path / "universe" / f"{case_id}.ttl", "http://ex.org/pr", "press-release")
    _write_ttl(tmp_path / "pacer" / f"pacer_{case_id}.ttl", "http://ex.org/pacer", "pacer")
    chosen = canonical_ttl_paths(tmp_path)
    assert chosen == {case_id: tmp_path / "universe" / f"{case_id}.ttl"}


def test_build_nquads_uses_per_case_named_graph(tmp_path: Path):
    ttl = tmp_path / "universe" / "nj_ag_2017_001.ttl"
    _write_ttl(
        ttl,
        "https://w3id.org/caselinker/resource/case/nj_ag_2017_001",
        "fixture",
    )
    out = tmp_path / "out.nq"
    result = build_nquads({"nj_ag_2017_001": ttl}, out)
    assert result["cases_loaded"] == 1
    assert result["provenance_loaded"] == 0
    assert result["quads"] == 1
    text = out.read_text(encoding="utf-8")
    graph_iri = str(case_graph_iri("nj_ag_2017_001"))
    assert graph_iri == CASE_GRAPH_BASE + "nj_ag_2017_001"
    assert graph_iri in text
    # Fourth N-Quads slot is the named graph.
    assert text.strip().endswith(f"<{graph_iri}> .")


def test_provenance_sidecar_loads_beside_the_chosen_case_only(tmp_path: Path):
    case_id = "nj_ag_2017_001"
    _write_ttl(
        tmp_path / "universe" / f"{case_id}.ttl",
        f"https://w3id.org/caselinker/resource/case/{case_id}",
        "case",
    )
    _write_ttl(
        tmp_path / "universe" / f"{case_id}.provenance.ttl",
        f"https://w3id.org/caselinker/resource/case/{case_id}/assertion/1",
        "provenance",
    )
    _write_ttl(tmp_path / f"{case_id}.provenance.ttl", "http://ex.org/stale", "stale")
    _write_ttl(tmp_path / "orphan.provenance.ttl", "http://ex.org/orphan", "orphan")

    chosen = canonical_ttl_paths(tmp_path)
    assert list(chosen) == [case_id]
    out = tmp_path / "out.nq"
    result = build_nquads(chosen, out)
    assert result["cases_loaded"] == 1
    assert result["provenance_loaded"] == 1
    assert result["provenance_failed"] == []
    text = out.read_text(encoding="utf-8")
    case_iri = str(case_graph_iri(case_id))
    prov_iri = str(provenance_graph_iri(case_id))
    assert prov_iri == case_iri + "/provenance"
    assert f"<{prov_iri}>" in text
    assert "stale" not in text
    assert "orphan" not in text
    case_lines = [line for line in text.splitlines() if line.endswith(f"<{case_iri}> .")]
    prov_lines = [line for line in text.splitlines() if line.endswith(f"<{prov_iri}> .")]
    assert len(case_lines) == 1
    assert len(prov_lines) == 1
    assert "assertion/1" in prov_lines[0]
    assert "assertion/1" not in case_lines[0]


def test_broken_provenance_sidecar_does_not_drop_the_case(tmp_path: Path):
    case_id = "nj_ag_2017_001"
    _write_ttl(
        tmp_path / f"{case_id}.ttl",
        f"https://w3id.org/caselinker/resource/case/{case_id}",
        "case",
    )
    (tmp_path / f"{case_id}.provenance.ttl").write_text("this is not turtle {\n", encoding="utf-8")
    out = tmp_path / "out.nq"
    result = build_nquads({case_id: tmp_path / f"{case_id}.ttl"}, out)
    assert result["cases_loaded"] == 1
    assert result["provenance_loaded"] == 0
    assert result["provenance_failed"][0]["case_id"] == case_id
    assert str(case_graph_iri(case_id)) in out.read_text(encoding="utf-8")


def test_unusual_line_breaks_stay_inside_their_literal(tmp_path: Path):
    from rdflib import Dataset, Graph, Literal, URIRef

    text = "one\u2028two\u0085three\x0bfour\nfive"
    graph = Graph()
    graph.add((URIRef("http://ex.org/s"), URIRef("http://ex.org/p"), Literal(text)))
    graph.serialize(tmp_path / "nj_ag_2017_001.ttl", format="turtle")
    out = tmp_path / "out.nq"
    build_nquads({"nj_ag_2017_001": tmp_path / "nj_ag_2017_001.ttl"}, out)
    loaded = Dataset()
    loaded.parse(out, format="nquads")
    assert [str(value) for _, _, value, _ in loaded.quads()] == [text]


def test_rebuild_lock_round_trip(monkeypatch, tmp_path: Path):
    run = ROOT / "run"
    if str(run) not in sys.path:
        sys.path.insert(0, str(run))
    import sparql_rebuild_lock as lock

    path = tmp_path / "rebuild.lock"
    monkeypatch.setenv("SPARQL_REBUILD_LOCK", str(path))
    assert lock.rebuild_in_progress() is False
    lock.acquire_rebuild_lock()
    assert path.is_file()
    assert lock.rebuild_in_progress() is True
    lock.release_rebuild_lock()
    assert lock.rebuild_in_progress() is False
    assert not path.exists()


class _FakeOxigraph:
    """Answers COUNT queries and bulk POSTs the way ``oxigraph serve`` does."""

    def __init__(self, start=0, fail_first_posts=0, drop_lines=0):
        self.quads = start
        self.posts = []
        self.fail_first_posts = fail_first_posts
        self.drop_lines = drop_lines

    def handler(self, request):
        import json

        import httpx

        if request.url.path == "/query":
            body = {"results": {"bindings": [{"n": {"value": str(self.quads)}}]}}
            return httpx.Response(200, text=json.dumps(body))
        self.posts.append((str(request.url), request.content))
        if self.fail_first_posts:
            self.fail_first_posts -= 1
            return httpx.Response(500, text="IO error")
        lines = [l for l in request.content.splitlines() if l.strip()]
        self.quads += max(0, len(lines) - self.drop_lines)
        return httpx.Response(204)

    def client(self):
        import httpx

        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _nq(path: Path, n: int, graph: str = "urn:g") -> Path:
    import gzip

    text = "".join(f"<urn:s{i}> <urn:p> \"{i}\" <{graph}> .\n" for i in range(n))
    if path.suffix == ".gz":
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def lock_env(monkeypatch, tmp_path):
    """File lock in tmp_path; the Redis flag is stubbed so no test touches a real Redis."""
    run = ROOT / "run"
    if str(run) not in sys.path:
        sys.path.insert(0, str(run))
    import sparql_rebuild_lock as lock

    monkeypatch.setenv("SPARQL_REBUILD_LOCK", str(tmp_path / "rebuild.lock"))
    monkeypatch.setattr(lock, "_redis_set_flag", lambda: None)
    monkeypatch.setattr(lock, "_redis_clear_flag", lambda: None)
    return tmp_path / "rebuild.lock"


def test_bulk_load_uses_the_no_transaction_bulk_path_in_slices(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    store = _FakeOxigraph()
    cases = _nq(tmp_path / "cases.nq.gz", 25)
    pacer = _nq(tmp_path / "pacer.nq", 4, "urn:caselinker:pacer:fictional_001:evidence")
    out = bulk_load_nquads([cases, pacer], "http://oxigraph:7878", chunk_lines=10,
                           retry_wait_s=0, client=store.client())
    assert out == {"quads_sent": 29, "store_quads": 29}
    assert [url for url, _ in store.posts] == ["http://oxigraph:7878/store?no_transaction"] * 4
    assert [len(body.splitlines()) for _, body in store.posts] == [10, 10, 5, 4]
    assert not lock_env.exists()          # lock released


def test_bulk_load_waits_after_every_slice(tmp_path, lock_env, monkeypatch):
    import time

    from caselinker.graphs.oxigraph_rebuild import graph_load

    waits = []
    monkeypatch.setattr(time, "sleep", waits.append)
    graph_load("http://ox", [_nq(tmp_path / "c.nq", 25)], chunk_lines=10, pause_s=8, client=_FakeOxigraph().client())
    assert waits == [8, 8, 8]


def test_bulk_load_refuses_a_store_that_is_not_empty(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    store = _FakeOxigraph(start=7)
    with pytest.raises(RuntimeError, match="already holds 7 quads"):
        bulk_load_nquads([_nq(tmp_path / "c.nq", 3)], "http://ox", client=store.client())
    assert store.posts == []


def test_bulk_load_reposts_a_failed_slice(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    store = _FakeOxigraph(fail_first_posts=1)
    out = bulk_load_nquads([_nq(tmp_path / "c.nq", 3)], "http://ox", retry_wait_s=0, client=store.client())
    assert out["store_quads"] == 3 and len(store.posts) == 2


def test_bulk_load_fails_loudly_when_the_store_count_does_not_match(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    store = _FakeOxigraph(drop_lines=1)
    with pytest.raises(RuntimeError, match="holds 2 quads after loading 3 lines"):
        bulk_load_nquads([_nq(tmp_path / "c.nq", 3)], "http://ox", client=store.client())
    assert lock_env.exists()              # a partial store stays behind the lock


def test_build_nquads_writes_gzip_when_asked(tmp_path: Path):
    import gzip

    _write_ttl(tmp_path / "graphs" / "case_a.ttl", "http://ex.org/a", "a")
    dest = tmp_path / "out.nq.gz"
    result = build_nquads(canonical_ttl_paths(tmp_path / "graphs"), dest)
    lines = gzip.open(dest, "rt", encoding="utf-8").read().splitlines()
    assert result["quads"] == len(lines) == 1
    assert lines[0].endswith(f"<{CASE_GRAPH_BASE}case_a> .")


def test_cli_skip_build_needs_an_existing_file_and_load_needs_a_url(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts" / "oxigraph"))
    import rebuild_oxigraph

    monkeypatch.delenv("OXIGRAPH_URL", raising=False)
    assert rebuild_oxigraph.main(["--skip-build", "--output", str(tmp_path / "none.nq")]) == 1
    nq = _nq(tmp_path / "c.nq", 2)
    assert rebuild_oxigraph.main(["--skip-build", "--output", str(nq)]) == 1          # no URL
    assert rebuild_oxigraph.main(["--skip-build", "--output", str(nq), "--no-load"]) == 0


def test_every_bulk_post_happens_under_the_rebuild_lock(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    store = _FakeOxigraph()
    seen = []
    inner = store.handler

    def handler(request):
        if request.url.path == "/store":
            seen.append(lock_env.exists())
        return inner(request)

    import httpx

    client = httpx.Client(transport=httpx.MockTransport(handler))
    bulk_load_nquads([_nq(tmp_path / "c.nq", 25)], "http://ox", chunk_lines=10, client=client)
    assert seen == [True, True, True]
    assert not lock_env.exists()


def test_a_failed_load_keeps_the_lock_over_the_partial_store(tmp_path, lock_env):
    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    class FailAfterFirst(_FakeOxigraph):
        def handler(self, request):
            import httpx

            if request.url.path == "/store" and self.posts:
                self.posts.append(("fail", b""))
                return httpx.Response(500, text="IO error")
            return super().handler(request)

    store = FailAfterFirst()
    with pytest.raises(RuntimeError, match="after 2 attempts"):
        bulk_load_nquads([_nq(tmp_path / "c.nq", 20)], "http://ox", chunk_lines=10,
                         retries=2, retry_wait_s=0, client=store.client())
    assert store.quads == 10 and lock_env.exists()


def test_a_rejected_slice_is_not_retried_and_chunk_size_must_be_positive(tmp_path, lock_env):
    import httpx

    from caselinker.graphs.oxigraph_rebuild import bulk_load_nquads

    calls = []

    def handler(request):
        if request.url.path == "/query":
            return httpx.Response(200, json={"results": {"bindings": [{"n": {"value": "0"}}]}})
        calls.append(1)
        return httpx.Response(400, text="Parser error")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match="rejected"):
        bulk_load_nquads([_nq(tmp_path / "c.nq", 3)], "http://ox", retry_wait_s=0, client=client)
    assert calls == [1]
    with pytest.raises(ValueError):
        bulk_load_nquads([_nq(tmp_path / "d.nq", 3)], "http://ox", chunk_lines=0, client=client)


def test_cli_checks_load_arguments_before_building_and_stops_on_a_bad_graph(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts" / "oxigraph"))
    import rebuild_oxigraph

    monkeypatch.delenv("OXIGRAPH_URL", raising=False)
    graphs = tmp_path / "graphs"
    _write_ttl(graphs / "case_a.ttl", "http://ex.org/a", "a")
    out = tmp_path / "out.nq"
    assert rebuild_oxigraph.main(["--graph-root", str(graphs), "--output", str(out)]) == 1
    assert not out.exists()                                    # no URL: nothing built
    (graphs / "case_b.ttl").write_text("not turtle <", encoding="utf-8")
    assert rebuild_oxigraph.main(["--graph-root", str(graphs), "--output", str(out), "--no-load"]) == 1


def _rebuild_script():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "scripts" / "oxigraph" / "rebuild_oxigraph.py"
    spec = importlib.util.spec_from_file_location("rebuild_oxigraph_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("url,local", [
    ("http://localhost:7878", True), ("http://127.0.0.1:7899", True), ("http://[::1]:7878", True),
    ("http://oxigraph.localhost", True), ("http://oxigraph.railway.internal:7878", False),
    ("https://caselinker-oxigraph.up.railway.app", False), ("http://localhost.evil.example:7878", False),
])
def test_preview_loads_only_into_local_stores(url, local, tmp_path, capsys):
    mod = _rebuild_script()
    assert mod.is_local_store(url) is local
    nq = tmp_path / "corpus.nq"
    nq.write_text("", encoding="utf-8")
    code = mod.main(["--skip-build", "--output", str(nq), "--allow-preview", "--oxigraph-url", url,
                     "--pacer-release", "no-such-release"])
    assert code == 1
    refused = "loads only into a local store" in capsys.readouterr().err
    assert refused is (not local)


def test_graph_load_finds_its_lock_without_the_run_folder(tmp_path):
    """The way an installed package runs it: a fresh process with nothing from run/ on the path."""
    import os
    import subprocess

    quads = tmp_path / "one.nq"
    quads.write_text("<http://a> <http://b> <http://c> <http://g> .\n", encoding="utf-8")
    code = f"""
import sys
from caselinker.graphs import oxigraph_rebuild
try:
    oxigraph_rebuild.bulk_load_nquads({str(quads)!r}, "http://127.0.0.1:9")
except Exception as exc:
    assert not isinstance(exc, ImportError), exc
assert not any(p.rstrip("/").endswith("/run") for p in sys.path), sys.path
"""
    env = {**os.environ, "REDIS_URL": "", "SPARQL_REBUILD_LOCK": str(tmp_path / "rebuild.lock")}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
