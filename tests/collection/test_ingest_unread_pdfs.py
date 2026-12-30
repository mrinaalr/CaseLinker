"""Unread PDFs: damaged, missing and text-less files are reported, not stored as cases."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas

from caselinker.ingestion.ingestion import ingest_file, ingest_multiple_pdfs

ROOT = Path(__file__).resolve().parents[2]


def _good_pdf(path: Path) -> str:
    sheet = canvas.Canvas(str(path))
    sheet.drawString(72, 720, "FOR IMMEDIATE RELEASE")
    sheet.drawString(72, 700, "U.S. Attorney announces an arrest in a cyber case. " * 3)
    sheet.showPage()
    sheet.save()
    return str(path)


def _scan_pdf(path: Path) -> str:
    sheet = canvas.Canvas(str(path))
    sheet.rect(40, 40, 100, 100)
    sheet.showPage()
    sheet.save()
    return str(path)


def _damaged_pdf(path: Path) -> str:
    path.write_bytes(b"%PDF-1.4\nthis is not a pdf\n")
    return str(path)


def _load_main(monkeypatch):
    import caselinker.processing

    stored = []

    def process_cases(frame, fingerprint_index=None, workers=1):
        return [
            {"id": f"press_{i}", "source": "Other", "source_url": None, "source_file": row.source_file}
            for i, row in enumerate(frame.itertuples())
        ]

    processing = types.ModuleType("caselinker.processing.processing")
    processing.process_cases = process_cases
    monkeypatch.setitem(sys.modules, "caselinker.processing.processing", processing)
    monkeypatch.setattr(caselinker.processing, "processing", processing, raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SKIP_PRECOMPUTE_CLUSTERS", "1")

    path = ROOT / "src" / "main.py"
    spec = importlib.util.spec_from_file_location("caselinker_main_unread_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    class _Index:
        pending_duplicates = []

    class _Storage:
        def __init__(self, *_args, **_kwargs):
            pass

        def load_fingerprint_index(self):
            return _Index()

    def store_cases(cases, db_path, *, ingest_paths=None, counts=None):
        stored.extend(cases)
        if counts is not None:
            counts["attempted"] = len(cases)
            counts["stored"] = len(cases)
        return len(cases)

    monkeypatch.setattr(module, "CaseStorage", _Storage)
    monkeypatch.setattr(module, "get_database_path", lambda: "fixture.db")
    monkeypatch.setattr(module, "get_all_stored_cases", lambda _db_path: [])
    monkeypatch.setattr(module, "store_cases", store_cases)
    return module, stored


def _run_main(monkeypatch, capsys, *paths):
    module, stored = _load_main(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["src/main.py", *paths])
    with pytest.raises(SystemExit) as caught:
        module.main()
    out, err = capsys.readouterr()
    return caught.value.code, out, err, stored


def test_ingest_file_rejects_a_scan_with_no_text(tmp_path):
    with pytest.raises(ValueError, match="OCR"):
        ingest_file(_scan_pdf(tmp_path / "scan_release.pdf"), file_type="pdf")


def test_a_missing_pdf_exits_nonzero_and_is_named(monkeypatch, capsys, tmp_path):
    missing = str(tmp_path / "missing.pdf")
    code, out, err, stored = _run_main(monkeypatch, capsys, missing)
    assert code == 1
    assert missing in err
    assert stored == []


def test_a_damaged_pdf_exits_nonzero_and_is_named(monkeypatch, capsys, tmp_path):
    damaged = _damaged_pdf(tmp_path / "damaged.pdf")
    code, out, err, stored = _run_main(monkeypatch, capsys, damaged)
    assert code == 1
    assert damaged in err
    assert stored == []


def test_one_good_and_one_damaged_pdf_stores_the_good_one_and_exits_nonzero(monkeypatch, capsys, tmp_path):
    good = _good_pdf(tmp_path / "good.pdf")
    damaged = _damaged_pdf(tmp_path / "damaged.pdf")
    code, out, err, stored = _run_main(monkeypatch, capsys, good, damaged)
    assert code == 1
    assert damaged in err
    assert good not in err
    assert [case["source_file"] for case in stored] == ["good.pdf"]


def test_one_good_pdf_and_one_scan_stores_only_the_good_one(monkeypatch, capsys, tmp_path):
    good = _good_pdf(tmp_path / "good.pdf")
    scan = _scan_pdf(tmp_path / "scan.pdf")
    code, out, err, stored = _run_main(monkeypatch, capsys, good, scan)
    assert code == 1
    assert scan in err
    assert "OCR" in out
    assert [case["source_file"] for case in stored] == ["good.pdf"]


def test_a_run_where_every_pdf_is_read_exits_zero(monkeypatch, capsys, tmp_path):
    good = _good_pdf(tmp_path / "good.pdf")
    other = _good_pdf(tmp_path / "other.pdf")
    module, stored = _load_main(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["src/main.py", good, other])
    module.main()
    out, err = capsys.readouterr()
    assert "could not be read" not in err
    assert sorted(case["source_file"] for case in stored) == ["good.pdf", "other.pdf"]


def test_ingest_multiple_pdfs_reports_unread_paths(tmp_path):
    good = _good_pdf(tmp_path / "good.pdf")
    damaged = _damaged_pdf(tmp_path / "damaged.pdf")
    unread = []
    frame = ingest_multiple_pdfs([good, damaged], unread=unread)
    assert list(frame["source_file"]) == ["good.pdf"]
    assert unread == [damaged]


def _load_grouped_script():
    path = ROOT / "scripts" / "run" / "ingest_grouped.py"
    spec = importlib.util.spec_from_file_location("ingest_grouped_unread_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_ingest_grouped_leaves_unread_pdfs_out_of_the_done_file(monkeypatch, tmp_path, capsys):
    good = str(tmp_path / "good.pdf")
    damaged = str(tmp_path / "damaged.pdf")
    list_file = tmp_path / "pdfs.txt"
    list_file.write_text(f"{good}\n{damaged}\n", encoding="utf-8")
    done_file = tmp_path / "done.txt"
    seen = []

    def run_pipeline(group, workers):
        seen.extend(group)
        return {"parsed": 1, "attempted": 1, "stored": 1, "unread": 1, "unread_files": [damaged]}

    monkeypatch.setitem(sys.modules, "main", types.SimpleNamespace(run_pipeline=run_pipeline))
    monkeypatch.setattr(sys, "argv", ["ingest_grouped.py", "--list", str(list_file), "--group-size", "2", "--done-file", str(done_file)])
    monkeypatch.chdir(tmp_path)
    module = _load_grouped_script()
    monkeypatch.setattr(module.os, "chdir", lambda _p: None)

    assert module.main() == 1
    assert seen == [good, damaged]
    assert done_file.read_text(encoding="utf-8").split() == [good]
    captured = capsys.readouterr()
    assert "not marked done" in captured.out
    assert "1 PDF(s) could not be read" in captured.err
    assert damaged in captured.err
    assert good not in captured.err
