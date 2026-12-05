"""The caselinker command calls the layer functions."""

from __future__ import annotations

from pathlib import Path

import pytest


def test_graph_command_calls_graph_and_not_main(monkeypatch):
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
    assert cli.main(["graph", "--db", "/tmp/cases.db", "--out-dir", "/tmp/graphs", "aa_2020_001"]) == 0
    assert seen["ids"] == ["aa_2020_001"]
    assert seen["out"] == Path("/tmp/graphs")
    assert seen["db"] == Path("/tmp/cases.db")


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
