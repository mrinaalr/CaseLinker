"""Opt-in check against justice.gov. Deselected from the default suite."""

from __future__ import annotations

import os

import pytest

from caselinker.gate import Attestation, attest, verify

NOVEL = "https://www.justice.gov/usao-ndny/pr/cayuga-county-man-sentenced-10-years-federal-prison-accessing-child-pornography"
CORPUS = "https://www.justice.gov/usao-wdva/pr/alabama-man-sentenced-enticement-minor"
CORPUS_DB = os.environ.get(
    "CASELINKER_CORPUS_DB",
    "/Users/mrinaalramachandran/Projects/CaseLinker/caselinker.db",
)


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("CASELINKER_LIVE") != "1", reason="set CASELINKER_LIVE=1")
def test_novel_url_verifies_and_corpus_url_is_a_duplicate():
    signed = attest(NOVEL, corpus_db=CORPUS_DB)
    assert isinstance(signed, Attestation)
    assert verify(signed, corpus_db=CORPUS_DB) == "verified"
    duplicate = attest(CORPUS, corpus_db=CORPUS_DB)
    assert not isinstance(duplicate, Attestation)
    assert duplicate.reason == "duplicate"
