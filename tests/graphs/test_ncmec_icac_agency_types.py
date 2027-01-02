"""Regression tests for NCMEC and ICAC task force graph typing and scoping (#382)."""

import json
import hashlib
from pathlib import Path

from rdflib import Graph, RDF, URIRef

from caselinker.processing.agency_context_gate import (
    _PATHWAY_FEDERAL_AGENCY_RE,
    build_pathway_agency_lists,
    pathway_bucket_for_label,
)
from ontology.pipeline.features_to_cac import (
    CAC_HOTLINES,
    CAC_MULTI,
    CAC_TASKFORCE,
    CaseToCAC,
)

ROOT = Path(__file__).resolve().parents[2]


def _make_case(case_id: str, source: str, agencies: list, grounds: list) -> dict:
    return {
        "id": case_id,
        "source": source,
        "agencies_involved": agencies,
        "agency_grounds": grounds,
    }


def _inv(case_id: str) -> URIRef:
    return URIRef(f"https://w3id.org/caselinker/resource/investigation/{case_id}")


def test_manifest_and_registry_mark_ncmec_nonprofit() -> None:
    fed_path = ROOT / "data" / "agency_registry" / "federal_agencies.json"
    manifest_path = ROOT / "data" / "agency_registry" / "MANIFEST.json"
    raw = fed_path.read_bytes()
    fed = json.loads(raw.decode("utf-8"))
    ncmec = next(a for a in fed["agencies"] if a["code"] == "NCMEC")
    assert ncmec["kind"] == "nonprofit"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["files"]["federal_agencies.json"]
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
    assert entry["bytes"] == len(raw)


def test_ncmec_removed_from_pathway_federal_regex() -> None:
    assert _PATHWAY_FEDERAL_AGENCY_RE.search("NCMEC") is None
    assert _PATHWAY_FEDERAL_AGENCY_RE.search("National Center for Missing and Exploited Children") is None
    assert _PATHWAY_FEDERAL_AGENCY_RE.search("FBI") is not None


def test_case_with_ncmec_icac_fbi_has_single_federal_agency() -> None:
    mapper = CaseToCAC()
    g = Graph()
    case = _make_case(
        "test_382_1",
        "SCAG ICAC",
        ["NCMEC", "ICAC", "FBI"],
        [
            {
                "mention": "NCMEC",
                "status": "grounded",
                "slug": "ncmec",
                "agency_name": "National Center for Missing and Exploited Children",
                "agency_kind": "nonprofit",
                "hint_source": "federal",
            },
            {
                "mention": "ICAC",
                "status": "grounded",
                "slug": "icac",
                "agency_name": "ICAC Task Force",
                "agency_kind": "task_force",
                "hint_source": "federal",
            },
            {
                "mention": "FBI",
                "status": "grounded",
                "slug": "fbi",
                "agency_name": "Federal Bureau of Investigation",
                "agency_kind": "federal",
                "hint_source": "federal",
            },
        ],
    )
    mapper.map_agencies(g, case, _inv("test_382_1"), [])
    federal_nodes = list(g.subjects(RDF.type, CAC_MULTI.FederalAgency))
    hotline_nodes = list(g.subjects(RDF.type, CAC_HOTLINES.HotlineOrganization))
    icac_nodes = list(g.subjects(RDF.type, CAC_TASKFORCE.ICACtaskForce))
    assert len(federal_nodes) == 1
    assert str(federal_nodes[0]).endswith("/agency/fbi")
    assert len(hotline_nodes) == 1
    assert len(icac_nodes) == 1


def test_icac_nodes_are_scoped_per_state_or_case() -> None:
    mapper = CaseToCAC()
    sc_case = _make_case(
        "sc_case",
        "SCAG ICAC",
        ["ICAC"],
        [
            {
                "mention": "ICAC",
                "status": "grounded",
                "slug": "icac",
                "agency_name": "ICAC Task Force",
                "agency_kind": "task_force",
                "hint_source": "federal",
            }
        ],
    )
    az_case = _make_case(
        "az_case",
        "AZICAC",
        ["ICAC"],
        [
            {
                "mention": "ICAC",
                "status": "grounded",
                "slug": "icac",
                "agency_name": "ICAC Task Force",
                "agency_kind": "task_force",
                "hint_source": "federal",
            }
        ],
    )
    no_state_case = _make_case(
        "unknown_case",
        "DOJ SAFE CHILDHOOD",
        ["ICAC"],
        [
            {
                "mention": "ICAC",
                "status": "grounded",
                "slug": "icac",
                "agency_name": "ICAC Task Force",
                "agency_kind": "task_force",
                "hint_source": "federal",
            }
        ],
    )

    g1, g2, g3 = Graph(), Graph(), Graph()
    u1 = mapper.map_agencies(g1, sc_case, _inv("sc_case"), [])
    u2 = mapper.map_agencies(g2, az_case, _inv("az_case"), [])
    u3 = mapper.map_agencies(g3, no_state_case, _inv("unknown_case"), [])

    assert str(u1[0]).endswith("/agency/icac-sc")
    assert str(u2[0]).endswith("/agency/icac-az")
    assert "/case/unknown_case/agency/" in str(u3[0])


def test_ncmec_excluded_from_federal_and_state_local_pathway_lists() -> None:
    assert pathway_bucket_for_label("NCMEC", "SCAG ICAC", "") == ("exclude", "nonprofit")
    assert pathway_bucket_for_label(
        "National Center for Missing and Exploited Children", "SCAG ICAC", ""
    ) == ("exclude", "nonprofit")

    pathway = build_pathway_agency_lists(
        "",
        ["NCMEC", "National Center for Missing and Exploited Children", "FBI", "ICAC"],
        "SCAG ICAC",
        [],
    )
    assert pathway["federal"] == ["FBI"]
    assert pathway["state_local"] == ["ICAC"]
