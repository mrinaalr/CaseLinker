"""MCP tag category resolver — fail closed for unknown topics (#22)."""

from __future__ import annotations

import pytest

from caselinker_mcp.tag_categories import (
    UnknownTagError,
    clear_live_tag_categories,
    infer_tag_category,
    ingest_unique_tags,
    normalize_tag,
    resolve_tags,
    unknown_tag_error_payload,
)


@pytest.fixture(autouse=True)
def _reset_live_cache():
    clear_live_tag_categories()
    yield
    clear_live_tag_categories()


def test_sextortion_is_case_topic_not_platform():
    assert infer_tag_category("sextortion") == "case_topics"
    assert infer_tag_category("Sextortion") == "case_topics"


def test_missing_topics_resolve_as_case_topics():
    for tag in (
        "distribution",
        "trafficking",
        "ai_csam",
        "project_safe_childhood",
    ):
        assert infer_tag_category(tag) == "case_topics"


def test_cybertipline_aliases_to_cybertip():
    assert normalize_tag("cybertipline") == "cybertip"
    assert normalize_tag("CyberTipline") == "cybertip"
    payload = resolve_tags(["cybertipline", "snapchat"])
    assert payload == [
        {"tag": "cybertip", "category": "investigation_type"},
        {"tag": "snapchat", "category": "platforms_used"},
    ]


def test_unknown_tag_fails_closed():
    with pytest.raises(UnknownTagError) as exc:
        resolve_tags(["sextortion", "not_a_real_tag_xyz"])
    assert "not_a_real_tag_xyz" in exc.value.unknown
    err = unknown_tag_error_payload(exc.value)
    assert err["cases"] == []
    assert err["count"] == 0
    assert "not_a_real_tag_xyz" in err["unknown_tags"]


def test_sextortion_snapchat_payload():
    assert resolve_tags(["sextortion", "snapchat"]) == [
        {"tag": "sextortion", "category": "case_topics"},
        {"tag": "snapchat", "category": "platforms_used"},
    ]


def test_live_tags_fill_platform_gaps():
    ingest_unique_tags(
        {
            "case_topics": ["sextortion"],
            "platforms_used": ["WhatsApp", "Wizard 101"],
            "investigation_types": ["cybertip"],
            "severity_indicators": [],
            "relationships": [],
            "status": [],
        }
    )
    assert infer_tag_category("whatsapp") == "platforms_used"
    assert infer_tag_category("wizard 101") == "platforms_used"


def test_live_priority_keeps_online_as_investigation():
    ingest_unique_tags(
        {
            "case_topics": [],
            "severity_indicators": [],
            "investigation_types": ["online"],
            "relationships": [],
            "status": [],
            "platforms_used": ["online"],
        }
    )
    # Static map already prefers investigation_type; live must not flip it.
    assert infer_tag_category("online") == "investigation_type"


def test_severity_and_relationship_static():
    assert infer_tag_category("grooming") == "severity_indicators"
    assert infer_tag_category("sexual_abuse") == "severity_indicators"
    assert infer_tag_category("father") == "relationship_to_victim"


def test_twitter_aliases_to_stored_label():
    """Stored platform is 'Twitter / X'; bare 'twitter' must not query as 'twitter'."""
    assert normalize_tag("twitter") == "twitter / x"
    assert resolve_tags(["twitter"]) == [
        {"tag": "twitter / x", "category": "platforms_used"}
    ]


def test_only_stored_severity_tags_are_listed():
    from caselinker_mcp.tag_categories import _TAG_CATEGORIES

    listed = {
        tag for tag, cat in _TAG_CATEGORIES.items() if cat == "severity_indicators"
    }
    stored = {
        "infant",
        "very_young",
        "under_12",
        "sexual_abuse",
        "grooming",
        "multiple_perpetrators",
    }
    assert listed == stored


def test_removed_severity_tags_fail_closed():
    for stale in ("under_10", "rape", "physical_abuse"):
        with pytest.raises(UnknownTagError) as exc:
            resolve_tags([stale])
        assert stale in exc.value.unknown


def test_under_12_case_is_in_severe_group():
    from caselinker.analysis.analysis import find_severe_cases

    cases = [
        {"id": "c1", "severity_indicators": ["under_12"]},
        {"id": "c2", "severity_indicators": []},
    ]
    severe = find_severe_cases(cases)
    assert [c["id"] for c in severe] == ["c1"]


def test_severity_insight_counts_cases_not_tags():
    from caselinker.analysis.analysis import generate_automated_insights

    cases = [
        {"id": "c1", "severity_indicators": ["under_12", "infant"]},
        {"id": "c2", "severity_indicators": ["under_12"]},
        {"id": "c3", "severity_indicators": ["grooming"]},
    ]
    found = generate_automated_insights(cases)
    [insight] = [i for i in found.get("insights", []) if i["type"] == "severity_analysis"]
    assert insight["cases"] == ["c1", "c2"]
    assert insight["description"].startswith("2 cases") and "under 12" in insight["description"]
