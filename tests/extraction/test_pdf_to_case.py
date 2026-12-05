"""A real PDF still becomes the same case and the same graph."""

from __future__ import annotations

import json

import pytest

from tests.extraction import pdf_case
from tests.extraction.pdf_case import FIXTURE, diff_paths, missing_sample_pdfs


def _expected():
    if not FIXTURE.is_file():
        pytest.fail(f"missing {FIXTURE.name}")
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_sample_pdfs_are_optional():
    assert missing_sample_pdfs() == [] or all(name.endswith(".pdf") for name in missing_sample_pdfs())


def test_fixture_has_no_person_span_text():
    text = FIXTURE.read_text(encoding="utf-8")
    spans = pdf_case._people_mask().person_spans(text, ())
    assert spans == []


def test_redacted_comparison_catches_a_changed_field():
    expected = _expected()
    changed = json.loads(FIXTURE.read_text(encoding="utf-8"))
    case_id = next(iter(changed["cases"]))
    changed["cases"][case_id]["victim_count"] = (changed["cases"][case_id].get("victim_count") or 0) + 1
    paths = diff_paths(expected["cases"][case_id], changed["cases"][case_id])
    assert paths == ["victim_count"]


def test_pdf_to_case_matches_the_fixture():
    missing = missing_sample_pdfs()
    if missing:
        pytest.skip("sample PDFs are not in this checkout: " + ", ".join(missing))
    got = pdf_case.snapshot()
    expected = _expected()
    assert got["by_pdf"] == expected["by_pdf"]
    for case_id, case in expected["cases"].items():
        paths = diff_paths(case, got["cases"][case_id])
        assert paths == [], (case_id, paths)
    for case_id, graphs in expected["graphs"].items():
        assert got["graphs"][case_id]["case"] == graphs["case"], case_id
        assert got["graphs"][case_id]["provenance"] == graphs["provenance"], case_id
    written = list(got["out"].glob("*.ttl"))
    assert written
    assert all(path.parent == got["out"] for path in written)
    assert got["out"].name.startswith("caselinker-pdf-case-")
