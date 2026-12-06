"""Handoff records keep required keys and keep every extra key."""

from __future__ import annotations

import pandas as pd
import pytest

from caselinker.contracts import (
    ContractError,
    require_analysis,
    require_graph_case,
    require_graph_result,
    require_ingestion_frame,
    require_stored_case,
)


def test_ingestion_frame_keeps_extra_columns_and_rejects_a_missing_one():
    frame = pd.DataFrame({"extracted_text": ["a"], "source": ["s"], "source_file": ["f.pdf"], "note": ["extra"]})
    same = require_ingestion_frame(frame)
    assert same is frame
    assert list(same["note"]) == ["extra"]
    broken = frame.drop(columns=["source_file"])
    with pytest.raises(ContractError, match="source_file"):
        require_ingestion_frame(broken)


def test_stored_case_keeps_extra_keys_and_rejects_a_missing_one():
    case = {"id": "aa_2020_001", "source": "fixture", "note": "extra"}
    assert require_stored_case(case) is case
    with pytest.raises(ContractError, match="source"):
        require_stored_case({"id": "aa_2020_001"})


def test_graph_case_and_result_and_analysis():
    case = {"id": "aa_2020_001", "platforms_used": ["Kik"]}
    assert require_graph_case(case)["platforms_used"] == ["Kik"]
    with pytest.raises(ContractError, match="id"):
        require_graph_case({"source": "fixture"})
    result = {"generated": [], "skipped": [], "failed": [], "out_dir": "/tmp/graphs", "shacl_ok": []}
    assert require_graph_result(result)["shacl_ok"] == []
    with pytest.raises(ContractError, match="out_dir"):
        require_graph_result({"generated": [], "skipped": [], "failed": []})
    payload = {"case_groups": [], "triaged_cases": [], "insights": {}, "summary": {}, "semantic_keywords": []}
    assert require_analysis(payload)["semantic_keywords"] == []
    with pytest.raises(ContractError, match="summary"):
        require_analysis({"case_groups": [], "triaged_cases": [], "insights": {}})
