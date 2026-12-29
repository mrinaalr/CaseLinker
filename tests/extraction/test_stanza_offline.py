"""Stanza starts from the models on disk, and a run without it says what is missing (#212)."""

import sys
from types import SimpleNamespace

import pytest

from caselinker.processing.ml import ner_extraction, stanza_batches

REUSE = object()


@pytest.fixture
def fake_stanza(monkeypatch):
    """A stand-in for the stanza package that records how the pipeline is built."""
    built = []

    def pipeline(*args, **kwargs):
        built.append(kwargs)
        return SimpleNamespace(processors={"tokenize": object(), "ner": object()})

    stanza = SimpleNamespace(
        Pipeline=pipeline,
        DownloadMethod=SimpleNamespace(REUSE_RESOURCES=REUSE),
        built=built,
    )
    monkeypatch.setitem(sys.modules, "stanza", stanza)
    monkeypatch.setitem(sys.modules, "transformers", None)  # no fallback, and no download
    monkeypatch.setattr(stanza_batches, "device", lambda: "cpu")  # needs no PyTorch
    monkeypatch.setattr(ner_extraction, "_primary_ner_extractor", None)
    monkeypatch.setattr(ner_extraction, "_primary_ner_extractor_probed", False)
    return stanza


def test_stanza_reuses_the_model_list_on_disk(fake_stanza, capsys):
    assert ner_extraction.create_primary_ner_extractor() is not None
    assert fake_stanza.built[0]["download_method"] is REUSE
    assert "Stanza did not load" not in capsys.readouterr().err


def test_a_run_without_stanza_says_which_fields_are_missing(fake_stanza, monkeypatch, capsys):
    def offline(*args, **kwargs):
        raise ConnectionError("no connection")

    monkeypatch.setattr(fake_stanza, "Pipeline", offline)
    with pytest.warns(UserWarning, match="Error loading stanza model"):
        assert ner_extraction.create_primary_ner_extractor() is None
    printed = capsys.readouterr()
    lines = [line for line in printed.err.splitlines() if "Stanza did not load" in line]
    assert len(lines) == 1
    for field in ("organizations", "person_spans", "locations"):
        assert field in lines[0]
    assert printed.out == ""
