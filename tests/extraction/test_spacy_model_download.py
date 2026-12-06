"""A missing spaCy model is downloaded once, then loaded."""

from __future__ import annotations

import caselinker.processing.ml.spacy_patterns as spacy_patterns


def test_load_spacy_downloads_the_model_when_it_is_missing(monkeypatch):
    monkeypatch.setattr(spacy_patterns, "_nlp", None)
    monkeypatch.setattr(spacy_patterns, "_nlp_error", None)
    monkeypatch.setattr(spacy_patterns, "DEFAULT_MODEL", "en_core_web_sm")

    downloaded = []
    loaded = []

    class _Model:
        meta = {"lang": "en", "name": "core_web_sm", "version": "3.8.0"}

    def load(name, **kwargs):
        loaded.append((name, kwargs))
        if len(loaded) == 1:
            raise OSError("Can't find model 'en_core_web_sm'")
        return _Model()

    def download(name):
        downloaded.append(name)

    import spacy
    import spacy.cli

    monkeypatch.setattr(spacy, "load", load)
    monkeypatch.setattr(spacy.cli, "download", download)

    got = spacy_patterns.load_spacy()

    assert downloaded == ["en_core_web_sm"]
    assert [name for name, _kwargs in loaded] == ["en_core_web_sm", "en_core_web_sm"]
    assert got is not None
    assert loaded[0][1] == {"exclude": ["ner"]}
