"""Stored case facts that reach the graph, and the ones that stay off it.

Every person in the fixture is made up. Severity is CaseLinker's own rank and is
not added here. A multi-defendant flag is not a conspiracy charge.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import DCTERMS, PROV, RDF, RDFS, SKOS, XSD

REPO = Path(__file__).resolve().parents[2]
for sub in ("tests", "tests/graphs", "ontology/pipeline"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import ontology_fixtures as FX  # noqa: E402
from caselinker.graphs.features_to_cac import (  # noqa: E402
    BASE, CAC, CAC_CORE, CAC_CUSTODIAL, CAC_LEGAL, CAC_PLATFORMS, CAC_UNDERCOVER, PLATFORM_MAP, UCO_CORE, CaseToCAC,
)
from caselinker.graphs.shacl_validation import full_validate  # noqa: E402
from caselinker.graphs.term_resolution import undeclared_terms  # noqa: E402


def _graph(case_id: str, **updates) -> Graph:
    case = FX.case("fixture_full_001")
    case["id"] = case_id
    case.update(updates)
    dataset, _warnings = CaseToCAC().map_case(case)
    graph = Graph()
    for s_, p_, o_, _c in dataset.quads((None, None, None, None)):
        graph.add((s_, p_, o_))
    return graph


def _annotation(g: Graph, suffix: str):
    ann = next(s for s in g.subjects(RDF.type, UCO_CORE.Annotation) if str(s).endswith(suffix))
    return {
        "object": str(g.value(ann, UCO_CORE.object)),
        "tags": sorted(str(t) for t in g.objects(ann, UCO_CORE.tag)),
        "statement": str(g.value(ann, UCO_CORE.statement)),
    }


def test_a_multi_defendant_case_is_an_annotation_and_not_a_conspiracy():
    g = _graph(
        "md_2024_001",
        multi_defendant_operation=True,
        severity_indicators=["multiple_perpetrators", "sexual_abuse"],
    )
    ann = _annotation(g, "/multi-defendant")
    assert ann["tags"] == ["multi_defendant"]
    assert ann["statement"] == "multi_defendant=true"
    assert ann["object"].endswith("/md_2024_001")
    assert not list(g.subjects(RDF.type, CAC.ConspiracyToCommitCSA))


def test_a_conspiracy_charge_is_an_event_and_the_charge_stays_a_charge():
    g = _graph(
        "cy_2024_001",
        multi_defendant_operation=False,
        prosecution_outcome={
            "booking_status": "indicted",
            "charges": [
                {"count": 1, "charge": "conspiracy to produce child pornography"},
                {"count": 1, "charge": "sexual exploitation of a minor"},
            ],
            "sentences": [],
        },
    )
    events = list(g.subjects(RDF.type, CAC.ConspiracyToCommitCSA))
    assert len(events) == 1
    charge_labels = [str(g.value(c, RDFS.label)) for c in g.subjects(RDF.type, CAC_LEGAL.CriminalCharge)]
    assert "conspiracy to produce CSAM" in charge_labels
    assert Literal("conspiracy to produce child pornography") in set(g.objects(None, SKOS.altLabel))  # the words of the release
    assert "sexual exploitation of a minor" in charge_labels


def test_co_defendants_without_a_conspiracy_count_do_not_become_one():
    g = _graph(
        "cy_2024_002",
        multi_defendant_operation=True,
        prosecution_outcome={
            "booking_status": "indicted",
            "charges": [{"count": 1, "charge": "possession of child pornography"}],
            "sentences": [],
        },
    )
    assert not list(g.subjects(RDF.type, CAC.ConspiracyToCommitCSA))
    assert _annotation(g, "/multi-defendant")["tags"] == ["multi_defendant"]


def test_evidence_counts_are_an_annotation_and_free_text_is_dropped():
    g = _graph(
        "ev_2024_001",
        evidence_volume={"images": 12, "videos": 2, "messages": None, "storage_size": "1.5TB",
                         "note": "Wren Halloway's phone"},
    )
    ann = _annotation(g, "/evidence-volume")
    assert ann["tags"] == ["evidence_volume"]
    assert ann["statement"] == "images=12; videos=2; storage_size=1.5TB"
    assert "Halloway" not in ann["statement"]
    empty = _graph("ev_2024_002", evidence_volume={"images": None, "videos": None, "storage_size": "a folder"})
    assert not any(str(s).endswith("/evidence-volume") for s in empty.subjects(RDF.type, UCO_CORE.Annotation))


def test_admission_themes_are_tags_and_other_is_left_off():
    g = _graph(
        "ad_2024_001",
        perpetrator_admissions=[{
            "quote": "I have a problem",
            "quote_type": "direct",
            "frame": "told_agents",
            "themes": ["recidivism_escalation", "other", "Not A Token"],
            "confidence": "high",
            "context": "A made-up speaker told agents.",
        }],
    )
    statements = list(g.subjects(RDF.type, CAC_UNDERCOVER.IncriminatingStatement))
    assert len(statements) == 1
    assert set(str(t) for t in g.objects(statements[0], UCO_CORE.tag)) == {"recidivism_escalation"}


def test_severity_is_not_copied_onto_every_event():
    g = _graph(
        "sev_2024_001",
        severity_indicators=["infant", "sexual_abuse", "multiple_perpetrators"],
        case_topics=["csam", "production", "sextortion"],
    )
    levels = list(g.objects(None, CAC.severityLevel))
    assert len(levels) <= 1
    assert all(isinstance(level, Literal) for level in levels)


def test_the_new_nodes_use_declared_terms_and_pass_shacl():
    g = _graph(
        "all_2024_001",
        multi_defendant_operation=True,
        evidence_volume={"images": 4, "videos": None, "messages": 10, "storage_size": "2GB"},
        prosecution_outcome={
            "booking_status": "indicted",
            "charges": [{"count": 1, "charge": "conspiracy"}],
            "sentences": [],
        },
    )
    found = undeclared_terms(g)
    assert not any(found.values()), found
    buckets = full_validate(g)
    ours = {m: n for m, n in buckets.get("caselinker", {}).items()}
    assert not ours, ours


@pytest.mark.parametrize("relationship", ["parent", "mother", "father"])
def test_a_parent_is_a_familial_relationship_and_not_a_caregiver(relationship):
    # CAC asks a caregiver for its responsibilities and supervision level. A
    # release that says "parent" states neither.
    g = _graph("rel_2024_001", relationship_to_victim=relationship, perpetrator_count=1, victim_count=1)
    node = g.value(predicate=RDF.type, object=CAC_CUSTODIAL.FamilialRelationship)
    assert node is not None
    assert not list(g.subjects(RDF.type, CAC_CUSTODIAL.CaregiverRelationship))
    assert list(g.objects(node, CAC_CUSTODIAL.relationshipType)) == [Literal("parent")]


def test_platform_values_have_the_datatype_cac_declares():
    ontology = Graph().parse(REPO / "ontology/vendor/cac-3.1.0/cacontology-platforms.ttl")
    checked = 0
    for name, (_cls, props) in PLATFORM_MAP.items():
        for prop, value in props.items():
            if ontology.value(CAC_PLATFORMS[prop], RDFS.range) == XSD.boolean:
                assert Literal(value).datatype == XSD.boolean, f"{name}: {prop}"
                checked += 1
    assert checked


def test_a_parent_case_on_boolean_platforms_passes_every_cac_shape():
    g = _graph(
        "rel_2024_002",
        relationship_to_victim="parent",
        perpetrator_count=1,
        victim_count=1,
        platforms_used=["Omegle", "Roblox", "Webcam platform"],
    )
    for prop, count in (("allowsAnonymousChat", 2), ("guestAccountsAllowed", 1)):
        assert len(list(g.subjects(CAC_PLATFORMS[prop], Literal(True)))) == count
    assert len(list(g.subjects(CAC_PLATFORMS.identityVerificationRequired, Literal(False)))) == 1
    assert not full_validate(g).get("caselinker")


def test_all_referenced_extractors_have_provenance():
    g = _graph("extractor_provenance_001")

    methods = set(g.objects(None, CAC_CORE.usesMethod))

    expected_methods = {
        BASE["extractor/semantic-embedding"],
        BASE["extractor/perpetrator-admissions"],
    }

    assert expected_methods <= methods, (
        f"Missing expected method references: "
        f"{expected_methods - methods}"
    )

    cl = Namespace("https://w3id.org/caselinker/ns/provenance#")

    missing = []

    for method in sorted(methods, key=str):
        if (method, RDF.type, PROV.SoftwareAgent) not in g:
            missing.append(f"{method}: missing SoftwareAgent type")

        for predicate in (
            RDFS.label,
            DCTERMS.identifier,
            cl.evidenceFamily,
        ):
            if (method, predicate, None) not in g:
                missing.append(f"{method}: missing {predicate}")

    assert not missing, (
        "Missing extractor provenance:\n" + "\n".join(missing)
    )
    semantic = BASE["extractor/semantic-embedding"]
    admissions = BASE["extractor/perpetrator-admissions"]

    assert (semantic, cl.evidenceFamily, Literal("embedding")) in g
    assert (admissions, cl.evidenceFamily, Literal("surface_pattern")) in g

    assert (
        semantic,
        DCTERMS.hasVersion,
        Literal("all-MiniLM-L6-v2"),
    ) in g

    assert (admissions, DCTERMS.hasVersion, None) not in g

    for method in ("semantic-embedding", "perpetrator-admissions"):
        node = BASE[f"extractor/{method}"]
        assert (node, RDFS.label, Literal(method)) in g
        assert (node, DCTERMS.identifier, Literal(method)) in g
