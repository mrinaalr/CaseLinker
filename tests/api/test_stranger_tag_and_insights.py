"""Regression tests for stranger tag matching and automated insights (#260)."""

from __future__ import annotations

from src.analysis.analysis import generate_automated_insights, return_tagged_cases


def _case(case_id: str, relationship: str | None, topics: list[str] | None = None) -> dict:
    return {
        "id": case_id,
        "case_topics": list(topics or []),
        "relationship_to_victim": relationship,
        "severity_indicators": [],
        "platforms_used": [],
        "agencies_involved": [],
        "extracted_features": {},
    }


def test_stranger_tag_matches_only_stranger_not_unknown():
    cases = [
        _case("c_stranger", "stranger", ["stranger"]),
        _case("c_family", "father", ["family"]),
        _case("c_unknown", "unknown", []),
        _case("c_empty", "", []),
        _case("c_none", None, []),
    ]

    by_rel = return_tagged_cases(
        cases, [{"tag": "stranger", "category": "relationship_to_victim"}]
    )
    assert [c["id"] for c in by_rel] == ["c_stranger"]

    by_topic = return_tagged_cases(
        cases, [{"tag": "stranger", "category": "case_topics"}]
    )
    assert [c["id"] for c in by_topic] == ["c_stranger"]


def test_automated_insights_omits_relationship_pattern_when_most_unknown():
    cases = [
        _case("c_stranger", "stranger", []),
        _case("c_family", "father", ["family"]),
        _case("c_u1", "unknown", []),
        _case("c_u2", "unknown", []),
        _case("c_u3", None, []),
    ]
    result = generate_automated_insights(cases)
    rel_patterns = [
        p for p in result["patterns"] if p["pattern"] == "relationship_pattern"
    ]
    assert rel_patterns == []


def test_automated_insights_counts_only_explicit_stranger_relationships():
    stranger_heavy = [
        _case("s1", "stranger", []),
        _case("s2", "stranger", []),
        _case("s3", "stranger", []),
        _case("f1", "father", ["family"]),
        _case("u1", "unknown", []),
    ]
    result = generate_automated_insights(stranger_heavy)
    rel_patterns = [
        p for p in result["patterns"] if p["pattern"] == "relationship_pattern"
    ]
    assert len(rel_patterns) == 1
    assert rel_patterns[0]["count"] == 3
    assert rel_patterns[0]["description"] == (
        "Stranger cases (3) outnumber family-related cases (1)"
    )

    family_heavy = [
        _case("f1", "father", ["family"]),
        _case("f2", "mother", ["family"]),
        _case("f3", "uncle", ["family"]),
        _case("s1", "stranger", []),
        _case("u1", "unknown", []),
    ]
    result2 = generate_automated_insights(family_heavy)
    rel_patterns2 = [
        p for p in result2["patterns"] if p["pattern"] == "relationship_pattern"
    ]
    assert len(rel_patterns2) == 1
    assert rel_patterns2[0]["count"] == 3
    assert rel_patterns2[0]["description"] == (
        "Family-related cases (3) outnumber stranger cases (1)"
    )
