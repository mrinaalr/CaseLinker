"""`caselinker process` prints the count and the ids, and nothing else (#201)."""

from importlib.metadata import version

import pandas as pd
import pytest

import caselinker.cli as cli
import caselinker.ingestion.ingestion as ingestion
import caselinker.processing.processing as processing

TEXT = "A 34-year-old Columbus man was arrested and charged with possession of child sexual abuse material."


class FakeNER:
    backend = active_backend = "stanza"
    _stanza_use_bulk, _stanza_batch_size = True, 8

    class stanza_pipeline:
        model = "fake"

    def is_available(self):
        return True

    def extract_entities_bulk(self, texts, on_progress=None, cache=None):
        on_progress(len(texts))
        return [{"locations": [], "dates": [], "ages": [], "organizations": []} for _ in texts]


class FakeConcepts:
    def is_available(self):
        return True

    def enhance_cases_with_concepts(self, cases):
        return [{"ml_features": {"semantic_severity": None}} for _ in cases]


def test_process_prints_only_the_count_and_the_ids(monkeypatch, tmp_path, capsys):
    def ingest_file(path, file_type=None, source_url=None):
        text = ingestion._prepare_international_text(TEXT, "EUROPOL")
        return pd.DataFrame([{"extracted_text": text, "source": "EUROPOL", "source_file": "release.pdf"}])

    monkeypatch.setenv("CASELINKER_STANZA_CACHE", str(tmp_path / "saved.db"))
    monkeypatch.setattr(ingestion, "ingest_file", ingest_file)
    monkeypatch.setattr(processing, "create_primary_ner_extractor", FakeNER)
    monkeypatch.setattr(processing, "SemanticConcepts", FakeConcepts)
    pdf = tmp_path / "release.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    assert cli.main(["process", str(pdf)]) == 0

    printed = capsys.readouterr()
    count, *ids = printed.out.splitlines()
    assert (count, len(ids)) == ("1", 1)
    assert ids[0].startswith("europol_")
    for message in ("International source", "NER backend", "Semantic concepts"):
        assert message in printed.err


def test_version(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out.strip() == f"caselinker {version('caselinker')}"
