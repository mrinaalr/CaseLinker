"""The caselinker command calls the layer functions."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_process_writes_the_json_store_reads(monkeypatch, tmp_path, capsys):
    import json

    import caselinker.cli as cli
    import caselinker.pipeline as pipeline

    pdf = tmp_path / "release.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    def process(path, fingerprint_index=None):
        assert path == str(pdf)
        return [{"id": "aa_2020_001", "source": "EXAMPLE"}]

    monkeypatch.setattr(pipeline, "process", process)
    out = tmp_path / "cases.json"
    code = cli.main(["process", str(pdf), "--out", str(out)])
    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8")) == [{"id": "aa_2020_001", "source": "EXAMPLE"}]
    assert "aa_2020_001" in captured.out
    assert str(out) in captured.out


def test_graph_command_prints_the_nquads_path(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {
            "generated": ["aa_2020_001"],
            "skipped": [],
            "failed": [],
            "out_dir": str(out_dir),
            "nquads": str(out_dir / "caselinker.nq"),
        }

    monkeypatch.setattr(generate, "graph", graph)
    monkeypatch.setattr(generate, "main", lambda: (_ for _ in ()).throw(AssertionError("main")))
    code = cli.main(["graph", "--db", str(db), "--out-dir", "/tmp/graphs", "aa_2020_001"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.splitlines() == ["1", "/tmp/graphs/caselinker.nq"]


def test_graph_command_calls_graph_and_not_main(monkeypatch, tmp_path):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")
    seen = {}

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        seen["ids"] = list(case_ids)
        seen["out"] = Path(out_dir)
        seen["db"] = Path(db_path)
        return {"generated": ["aa_2020_001"], "skipped": [], "failed": [], "out_dir": str(out_dir)}

    def main():
        raise AssertionError("graph_generate.main was called")

    monkeypatch.setattr(generate, "graph", graph)
    monkeypatch.setattr(generate, "main", main)
    assert cli.main(["graph", "--db", str(db), "--out-dir", "/tmp/graphs", "aa_2020_001"]) == 0
    assert seen["ids"] == ["aa_2020_001"]
    assert seen["out"] == Path("/tmp/graphs")
    assert seen["db"] == Path(db)


def test_graph_command_exits_1_when_a_case_fails(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {
            "generated": ["aa_2020_001"],
            "skipped": [],
            "failed": [{"case_id": "bb_2020_002", "reason": "case SHACL failed: example"}],
            "out_dir": str(out_dir),
        }

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(
        ["graph", "--db", str(db), "--out-dir", "/tmp/graphs", "aa_2020_001", "bb_2020_002"]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.splitlines()[0] == "1"
    assert "FAIL bb_2020_002" in captured.out


def test_graph_command_prints_every_failed_id(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {
            "generated": ["aa_2020_001"],
            "skipped": [],
            "failed": [
                {"case_id": "bb_2020_002", "reason": "case SHACL failed: example"},
                {"case_id": "cc_2020_003", "reason": "case SHACL failed: example"},
            ],
            "out_dir": str(out_dir),
        }

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(
        ["graph", "--db", str(db), "--out-dir", "/tmp/graphs", "aa_2020_001", "bb_2020_002", "cc_2020_003"]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.splitlines() == ["1", "FAIL bb_2020_002", "FAIL cc_2020_003"]


def test_graph_command_exits_0_and_prints_no_failures_when_all_cases_pass(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {"generated": ["aa_2020_001"], "skipped": [], "failed": [], "out_dir": str(out_dir)}

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(["graph", "--db", str(db), "--out-dir", "/tmp/graphs", "aa_2020_001"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "1\n"


def test_graph_load_refuses_an_empty_url():
    from caselinker.graphs.oxigraph_rebuild import graph_load

    with pytest.raises(ValueError, match="Oxigraph URL"):
        graph_load("", [])


def test_paid_pacer_stays_off_unless_requested():
    from caselinker.collector.pacer.cases2records import build_parser

    quiet = build_parser().parse_args(["--batch", "recommended"])
    paid = build_parser().parse_args(["--batch", "recommended", "--charge-pacer", "--max-spend", "1"])
    assert quiet.charge_pacer is False
    assert paid.charge_pacer is True


def test_propose_says_when_the_server_is_not_open(monkeypatch, capsys):
    import httpx

    import caselinker.cli as cli
    from caselinker.gate import Attestation

    attestation = Attestation(
        subject="https://www.justice.gov/example",
        source_digest="a" * 64,
        graph_digest="b" * 64,
        caselinker_version="0.5.0",
        model_versions={},
        python="3.12",
        signature="c" * 64,
    )

    def attest(url, corpus_db=None, signer=None):
        return attestation

    class Response:
        status_code = 404

    monkeypatch.setattr("caselinker.gate.attest", attest)
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: Response())
    code = cli.main(["propose", "https://www.justice.gov/example"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == "Proposals are not open on this server yet.\n"
    assert captured.err == ""


def test_aggregate_command_does_not_name_pacer(monkeypatch, tmp_path):
    import caselinker.cli as cli
    import caselinker.pipeline as pipeline

    seen = {}

    def collect(url_file, out_dir, *, out_name="collected.pdf", limit=None):
        seen["url_file"] = url_file
        seen["out_dir"] = out_dir
        seen["out_name"] = out_name
        return {"pdf": str(tmp_path / out_name), "sidecar": None}

    monkeypatch.setattr(pipeline, "collect", collect)
    url_file = tmp_path / "urls.txt"
    url_file.write_text("https://example.test/one\n")
    assert cli.main(["aggregate", "--url-file", str(url_file), "--out-dir", str(tmp_path)]) == 0
    assert seen["out_name"] == "collected.pdf"


def test_process_missing_file_exits_cleanly(capsys):
    import caselinker.cli as cli

    code = cli.main(["process", "nope.pdf"])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err.strip().splitlines() == [captured.err.strip()]
    assert "nope.pdf" in captured.err


def test_process_bad_pdf_exits_cleanly(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.pipeline as pipeline

    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")

    def process(pdf, fingerprint_index=None):
        raise ValueError("not a PDF")

    monkeypatch.setattr(pipeline, "process", process)
    code = cli.main(["process", str(bad)])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err.strip().splitlines() == ["not a PDF"]


def test_store_missing_json_exits_cleanly(tmp_path, capsys):
    import caselinker.cli as cli

    code = cli.main(["store", str(tmp_path / "nope.json"), "--db", str(tmp_path / "cases.db")])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    err = captured.err.strip()
    assert err.splitlines() == [err]
    assert "nope.json" in err


def test_graph_missing_db_exits_cleanly(tmp_path, capsys):
    import caselinker.cli as cli

    missing = tmp_path / "nope.db"
    code = cli.main(["graph", "--db", str(missing), "--out-dir", str(tmp_path / "graphs"), "some_id"])
    captured = capsys.readouterr()
    assert code == 1
    assert not missing.exists()
    assert captured.out == ""
    err = captured.err.strip()
    assert err.splitlines() == [err]
    assert "nope.db" in err


def test_graph_missing_case_id_exits_1(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    db = tmp_path / "cases.db"
    db.write_text("")

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {
            "generated": [],
            "skipped": [{"case_id": "wrong_id", "reason": "not in DB"}],
            "failed": [],
            "out_dir": str(out_dir),
        }

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(["graph", "--db", str(db), "--out-dir", str(tmp_path / "graphs"), "wrong_id"])
    captured = capsys.readouterr()
    assert code == 1
    assert "wrong_id" in captured.out
