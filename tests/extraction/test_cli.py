"""The caselinker command calls the layer functions."""

from __future__ import annotations

from pathlib import Path

import pytest


def _db(tmp_path):
    db = tmp_path / "cases.db"
    db.touch()
    return db


def test_process_writes_the_json_store_reads(monkeypatch, tmp_path, capsys):
    import json

    import caselinker.cli as cli
    import caselinker.pipeline as pipeline

    def process(pdf, fingerprint_index=None):
        assert pdf == str(pdf_file)
        return [{"id": "aa_2020_001", "source": "EXAMPLE"}]

    monkeypatch.setattr(pipeline, "process", process)
    pdf_file = tmp_path / "release.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")
    out = tmp_path / "cases.json"
    code = cli.main(["process", str(pdf_file), "--out", str(out)])
    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8")) == [{"id": "aa_2020_001", "source": "EXAMPLE"}]
    assert "aa_2020_001" in captured.out
    assert str(out) in captured.out


def test_graph_command_prints_the_nquads_path(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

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
    code = cli.main(["graph", "--db", str(_db(tmp_path)), "--out-dir", "/tmp/graphs", "aa_2020_001"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.splitlines() == ["1", str(Path("/tmp/graphs") / "caselinker.nq")]


def test_graph_command_calls_graph_and_not_main(monkeypatch, tmp_path):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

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
    assert cli.main(["graph", "--db", str(_db(tmp_path)), "--out-dir", "/tmp/graphs", "aa_2020_001"]) == 0
    assert seen["ids"] == ["aa_2020_001"]
    assert seen["out"] == Path("/tmp/graphs")
    assert seen["db"] == _db(tmp_path)


def test_graph_command_exits_1_when_a_case_fails(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {
            "generated": ["aa_2020_001"],
            "skipped": [],
            "failed": [{"case_id": "bb_2020_002", "reason": "case SHACL failed: example"}],
            "out_dir": str(out_dir),
        }

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(
        ["graph", "--db", str(_db(tmp_path)), "--out-dir", "/tmp/graphs", "aa_2020_001", "bb_2020_002"]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.splitlines()[0] == "1"
    assert "FAIL bb_2020_002" in captured.out


def test_graph_command_prints_every_failed_id(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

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
        ["graph", "--db", str(_db(tmp_path)), "--out-dir", "/tmp/graphs", "aa_2020_001", "bb_2020_002", "cc_2020_003"]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.splitlines() == ["1", "FAIL bb_2020_002", "FAIL cc_2020_003"]


def test_graph_command_exits_0_and_prints_no_failures_when_all_cases_pass(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    def graph(case_ids, out_dir, *, db_path, **kwargs):
        return {"generated": ["aa_2020_001"], "skipped": [], "failed": [], "out_dir": str(out_dir)}

    monkeypatch.setattr(generate, "graph", graph)
    code = cli.main(["graph", "--db", str(_db(tmp_path)), "--out-dir", "/tmp/graphs", "aa_2020_001"])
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


def test_process_missing_file_is_one_line(capsys):
    import caselinker.cli as cli

    assert cli.main(["process", "nope.pdf"]) == 1
    err = capsys.readouterr().err
    assert err.splitlines() == ["File not found: nope.pdf"]


def test_process_non_pdf_is_one_line(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.pipeline as pipeline

    bad = tmp_path / "bad.pdf"
    bad.write_text("x")
    monkeypatch.setattr(pipeline, "process", lambda p: (_ for _ in ()).throw(ValueError("not a PDF")))
    assert cli.main(["process", str(bad)]) == 1
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "not a PDF" in err


def test_store_missing_file_is_one_line(capsys):
    import caselinker.cli as cli

    assert cli.main(["store", "nope.json", "--db", "cases.db"]) == 1
    assert capsys.readouterr().err.splitlines() == ["File not found: nope.json"]


def test_graph_missing_db_is_one_line_and_creates_nothing(tmp_path, capsys):
    import caselinker.cli as cli

    db = tmp_path / "nope.db"
    assert cli.main(["graph", "--db", str(db), "--out-dir", str(tmp_path / "g"), "some_id"]) == 1
    assert capsys.readouterr().err.splitlines() == [f"Database not found: {db}"]
    assert not db.exists()


def test_graph_unknown_id_exits_1_but_done_txt_skip_is_success(monkeypatch, tmp_path, capsys):
    import caselinker.cli as cli
    import caselinker.graphs.graph_generate as generate

    skipped = [{"case_id": "wrong_id", "reason": "not in DB"}]
    monkeypatch.setattr(
        generate, "graph", lambda *a, **k: {"generated": [], "skipped": skipped, "failed": []}
    )
    db = _db(tmp_path)
    assert cli.main(["graph", "--db", str(db), "--out-dir", str(tmp_path), "wrong_id"]) == 1
    assert f"Case not found in {db}: wrong_id" in capsys.readouterr().err
    skipped[0]["reason"] = "already in done.txt"
    assert cli.main(["graph", "--db", str(db), "--out-dir", str(tmp_path), "wrong_id"]) == 0
