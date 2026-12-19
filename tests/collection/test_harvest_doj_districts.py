"""--district keeps only the named U.S. Attorney's Office districts.

The DOJ News API ignores its component filter, so the harvester must drop other
districts itself, from the release URL, before any other check.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "harvest_doj_press_under_test", ROOT / "collector" / "harvest_doj_press.py"
)
harvest = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(harvest)

BODY = (
    "<p>A man was sentenced today to 10 years in federal prison for possession of child "
    "pornography. The case was brought as part of Project Safe Childhood.</p>"
)


def _rec(uid: str, district: str) -> dict:
    return {
        "uuid": uid,
        "title": f"Local Man Sentenced for Possession of Child Pornography {uid}",
        "body": BODY,
        "url": f"https://www.justice.gov/{district}/pr/local-man-sentenced-{uid}",
        "date": "1730000000",
        "component": [{"name": district}],
    }


def test_district_of_and_parse():
    assert harvest.district_of("https://www.justice.gov/usao-sdca/pr/x") == "usao-sdca"
    assert harvest.district_of("https://www.justice.gov/opa/pr/x") == ""
    assert harvest.parse_districts(["sdca, usao-CDCA", "ndil"]) == {
        "usao-sdca",
        "usao-cdca",
        "usao-ndil",
    }


def _run(tmp_path, monkeypatch, extra: list[str]) -> list[dict]:
    page = {
        "results": [_rec("a1", "usao-sdca"), _rec("b2", "usao-ndny"), _rec("c3", "usao-cdca")],
        "metadata": {"resultset": {"count": 3}},
    }
    monkeypatch.setattr(harvest, "api_get", lambda params: page)
    monkeypatch.setattr(harvest, "existing_doj_urls", lambda extra=None: set())
    monkeypatch.setattr(harvest, "justice_gov_in_other_corpus_pdfs", lambda: {})
    argv = [
        "harvest_doj_press.py",
        "--skip-cac",
        "--title-term",
        "child pornography",
        "--max-keep",
        "0",
        "--out-dir",
        str(tmp_path),
        "--slug",
        "t",
        *extra,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    harvest.main()
    return json.loads((tmp_path / "t_resolved.json").read_text())


def test_without_district_keeps_every_district(tmp_path, monkeypatch):
    kept = _run(tmp_path, monkeypatch, [])
    assert sorted(r["district"] for r in kept) == ["usao-cdca", "usao-ndny", "usao-sdca"]


def test_district_filter_drops_other_districts(tmp_path, monkeypatch):
    kept = _run(tmp_path, monkeypatch, ["--district", "sdca,usao-cdca"])
    assert sorted(r["district"] for r in kept) == ["usao-cdca", "usao-sdca"]
    summary = json.loads((tmp_path / "t_harvest_summary.json").read_text())
    assert summary["stats"]["drop_district"] == 1
    assert summary["districts"] == ["usao-cdca", "usao-sdca"]
