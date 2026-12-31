"""A cache keyed by case count serves the previous ids after a renumber."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("corpus_cache", ROOT / "run" / "corpus_cache.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


def test_same_count_different_ids_is_a_different_corpus():
    old = [f"ncmec_2025_{i:04d}" for i in range(3)]
    new = ["cspd_2026_001", "ncmec_2025_0001", "ncmec_2025_0002"]
    assert len(old) == len(new)
    assert cc.corpus_fingerprint(old) != cc.corpus_fingerprint(new)


def test_stale_group_is_refused():
    current = {"cspd_2026_001", "ncmec_2025_0001"}
    stale = {"case_groups": [{"size": 2, "cases": ["ncmec_2025_1028", "ncmec_2025_0001"]}]}
    fresh = {"case_groups": [{"size": 2, "cases": ["cspd_2026_001", "ncmec_2025_0001"]}]}
    assert cc.payload_matches_corpus(stale, current) is False
    assert cc.payload_matches_corpus(fresh, current) is True


def test_unknown_is_not_coverage():
    assert cc.is_stated("unknown") is False
    assert cc.is_stated("Unknown") is False
    assert cc.is_stated("") is False
    assert cc.is_stated(None) is False
    assert cc.is_stated("mother") is True
    assert cc.is_stated("cybertip") is True


def test_a_court_case_with_no_year_in_its_id_is_a_cited_case():
    payload = {"case_groups": [{"size": 2, "cases": ["pacer_kiosk", "pacer_harbor_2"]}]}
    assert cc.payload_matches_corpus(payload, {"pacer_kiosk", "pacer_harbor_2"}) is True
    assert cc.payload_matches_corpus(payload, {"pacer_kiosk"}) is False


def test_a_release_may_cite_its_court_case_and_a_group_may_not_count_it_again():
    ids, linked = {"tx_ag_2021_001"}, {"pacer_harbor_2"}
    cites = {"triaged_cases": [{"id": "tx_ag_2021_001", "court_case_ids": ["pacer_harbor_2"]}]}
    assert cc.payload_matches_corpus(cites, ids, linked) is True
    assert cc.payload_matches_corpus(cites, ids) is False
    assert cc.payload_matches_corpus(cites, ids, {"pacer_kiosk"}) is False
    twice = {"case_groups": [{"size": 2, "cases": ["tx_ag_2021_001", "pacer_harbor_2"]}]}
    assert cc.payload_matches_corpus(twice, ids, linked) is False
