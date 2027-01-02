"""data/FIELDS.md has a row for every field that `caselinker process` and `caselinker store` write (#308)."""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

import caselinker.ingestion.ingestion as ingestion
import caselinker.processing.processing as processing
from caselinker.pipeline import process, store
from caselinker.processing.court.case import settle
from caselinker.storage.case_storage_utils import EXTRACTED_FEATURE_FIELDS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "run"))

import feature_count  # noqa: E402

TEXT = """Columbus man sentenced after CyberTip from Dropbox. March 4, 2024.
COLUMBUS, Ohio - A 34-year-old man from Columbus, a registered sex offender, was sentenced to 120 months in prison and 10 years of
supervised release for possession of child sexual abuse material, in violation of 18 U.S.C. 2252A, in the Southern District of Ohio.
He was previously convicted in 2011 of possession of child pornography.
The investigation began when Dropbox reported the files to the CyberTipline of the National Center for Missing & Exploited Children.
The man contacted a 13-year-old girl over the internet on Instagram and asked her to move to Snapchat. He was her coach.
The girl's mother found the messages and called the police.
He used LimeWire and the dark web and admitted to investigators that he was attracted to minors. He victimized 12 children.
Agents of the FBI executed a search warrant at his home and seized a laptop. A forensic examination found 600 images and 12 videos.
Source: https://www.justice.gov/usao-sdoh/pr/made-up-release
"""


class FakeNER:
    backend = active_backend = "stanza"
    _stanza_use_bulk, _stanza_batch_size = True, 8

    class stanza_pipeline:
        model = "fake"

    def is_available(self):
        return True

    def extract_entities_bulk(self, texts, on_progress=None, cache=None):
        on_progress(len(texts))
        return [{"locations": ["Columbus", "Ohio"], "dates": [], "ages": [], "organizations": ["FBI"]} for _ in texts]


class FakeConcepts:
    def is_available(self):
        return True

    def enhance_cases_with_concepts(self, cases):
        return [{"ml_features": {"semantic_severity": None}} for _ in cases]


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    """Names of the fields one made-up release gets, in the record and in the database."""
    folder = tmp_path_factory.mktemp("fields")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CASELINKER_STANZA_CACHE", str(folder / "saved.db"))
        patch.setattr(ingestion, "ingest_file", lambda path, file_type=None, source_url=None: pd.DataFrame(
            [{"extracted_text": TEXT, "source": "DOJ", "source_file": "release.pdf"}]))
        patch.setattr(processing, "create_primary_ner_extractor", FakeNER)
        patch.setattr(processing, "SemanticConcepts", FakeConcepts)
        cases = process(str(folder / "release.pdf"))
    record = dict(cases[0])
    store(cases, str(folder / "cases.db"))
    with sqlite3.connect(folder / "cases.db") as db:
        db.row_factory = sqlite3.Row
        row = dict(db.execute("SELECT * FROM cases").fetchone())
    return record, row, json.loads(row["extracted_features"])


def _tables() -> dict[str, str]:
    """Every field that has a row, with the heading it stands under."""
    found, heading, in_table = {}, "", False
    for line in (ROOT / "data" / "FIELDS.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            heading = line[3:]
        elif line.startswith("| Field |"):
            in_table = True
        elif not line.startswith("|"):
            in_table = False
        elif in_table:
            found.update({name: heading for name in re.findall(r"`(\w+)`", line.split(" | ")[0])})
    return found


def _court_case() -> dict:
    return settle({"id": "pacer_0000_001", "source": "PACER", "filings": []}, [])


def test_every_field_of_a_release_has_a_row(written):
    record, row, features = written
    assert sorted({*record, *row, *features} - set(_tables())) == []


def test_every_field_of_a_court_case_has_a_row():
    case = _court_case()
    assert sorted({*case, *case["extracted_features"]} - set(_tables())) == []


def test_every_field_the_code_lists_has_a_row():
    listed = {*EXTRACTED_FEATURE_FIELDS, *feature_count.COUNTED, *feature_count.EXCLUDED}
    assert sorted(listed - {"victim_demographics"} - set(_tables())) == []  # the old name of case_demographics


def test_no_row_describes_a_field_that_is_gone(written):
    record, row, features = written
    case = _court_case()
    assert sorted(set(_tables()) - {*record, *row, *features, *case, *case["extracted_features"]}) == []


def test_fields_for_the_program_are_marked_as_internal():
    tables = _tables()
    for name in ("extraction_run_id", "document_version_id", "comparison_values", "ml_features", "person_spans"):
        assert tables[name] == "Internal fields", name
