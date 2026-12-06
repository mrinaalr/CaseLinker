"""Facet membership for investigation type uses every label, not only the primary."""

from __future__ import annotations

from caselinker.storage.facet_tree import (
    build_facet_tree,
    case_has_field_value,
    cohort_members_for_path,
    primary_bucket,
)


def test_a_secondary_cybertip_stays_on_its_primary_branch_and_counts_as_cybertip():
    case = {
        "id": "ncmec_2023_055",
        "investigation_type": "undercover",
        "investigation_types": ["cybertip", "undercover"],
    }
    only = {
        "id": "only_tip",
        "investigation_type": "cybertip",
        "investigation_types": ["cybertip"],
    }
    assert primary_bucket(case, "investigation_type") == "undercover"
    assert case_has_field_value(case, "investigation_type", "cybertip")
    assert case_has_field_value(case, "investigation_type", "undercover")

    cases = [case, only]
    tree = build_facet_tree(cases, facet_order=[("investigation_type", "Inv. type")], max_depth=1)
    counts = {child.facet_value: child.case_count for child in tree.children}
    assert counts["undercover"] == 1
    assert counts["cybertip"] == 2
    members = {item["id"] for item in cohort_members_for_path(cases, [("investigation_type", "cybertip")])}
    assert members == {"ncmec_2023_055", "only_tip"}
