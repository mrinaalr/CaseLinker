"""A failed semantic-model import is an error, not an empty score."""

from __future__ import annotations

import sys
import types

import pytest


def test_a_failed_import_is_not_stored_as_no_concepts(monkeypatch):
    import caselinker.processing.ml.ml_models as ml_models
    from caselinker.processing.ml.semantic_concepts import SemanticConcepts, SemanticModelError

    def manager_down(**kwargs):
        raise RuntimeError("manager down")

    fake = types.ModuleType("sentence_transformers")

    def SentenceTransformer(*args, **kwargs):
        raise ValueError("Either a revision or a version must be specified.")

    fake.SentenceTransformer = SentenceTransformer
    monkeypatch.setattr(ml_models, "get_global_ml_manager", manager_down)
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)

    with pytest.raises(SemanticModelError, match="revision or a version"):
        SemanticConcepts()


def test_semantic_scoring_can_be_turned_off():
    from caselinker.processing.ml.semantic_concepts import SemanticConcepts

    detector = SemanticConcepts(enable_ml=False)
    assert detector.is_available() is False
