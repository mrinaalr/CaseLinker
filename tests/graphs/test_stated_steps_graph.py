"""Stated investigative steps and imposed supervised release on the case graph.

Search warrant and forensic exam are investigative actions. A device seizure is
an evidence seizure. A supervised-release term already present as a sentence is
not minted twice. Every person in the fixture is made up.
"""

from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS

REPO = Path(__file__).resolve().parents[2]
for sub in ("tests", "ontology/pipeline", "src"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import ontology_fixtures as FX  # noqa: E402
from caselinker.graphs.features_to_cac import (  # noqa: E402
    CAC_CORE, CAC_LEGAL, CAC_PHYSICAL, CaseToCAC,
)
from caselinker.graphs.shacl_validation import full_validate  # noqa: E402
from caselinker.graphs.term_resolution import undeclared_terms  # noqa: E402

BASE = "https://w3id.org/caselinker/resource/case/"


def _graph(case_id: str, **fields):
    case = FX.case("fixture_full_001")
    case["id"] = case_id
    case.update(fields)
    mapper = CaseToCAC()
    dataset, _warnings = mapper.map_case(case)
    graph = Graph()
    for s, p, o, _c in dataset.quads((None, None, None, None)):
        graph.add((s, p, o))
    return mapper, graph


def _typed(graph: Graph, class_uri):
    return list(graph.subjects(RDF.type, class_uri))


def test_each_stated_step_uses_the_class_the_release_supports():
    steps = {
        "search_warrant": True, "device_seizure": True, "forensic_exam": True,
        "devices": ["laptop"],
    }
    mapper, graph = _graph(
        "steps_2024_001",
        investigative_steps=steps,
        supervised_release={"terms": ["3 years"], "life": False},
        prosecution_outcome={"booking_status": "sentenced", "charges": [], "sentences": ["190 Months"]},
    )
    warrant = URIRef(f"{BASE}steps_2024_001/step/search-warrant")
    exam = URIRef(f"{BASE}steps_2024_001/step/forensic-exam")
    device = URIRef(f"{BASE}steps_2024_001/step/device-seizure/laptop")
    term = URIRef(f"{BASE}steps_2024_001/supervised-release/1")
    assert (warrant, RDF.type, CAC_CORE.InvestigativeAction) in graph
    assert (exam, RDF.type, CAC_CORE.InvestigativeAction) in graph
    assert (device, RDF.type, CAC_PHYSICAL.EvidenceSeizure) in graph
    assert (term, RDF.type, CAC_LEGAL.SupervisedRelease) in graph
    assert (term, RDF.type, CAC_LEGAL.CriminalSentence) in graph
    assert graph.value(warrant, RDFS.label) == Literal("search warrant")
    assert graph.value(device, RDFS.label) == Literal("laptop")
    assert graph.value(term, RDFS.label) == Literal("3 years")
    for node in (warrant, exam, device, term):
        assert "Brambleton" not in str(graph.value(node, RDFS.label))
    found = undeclared_terms(graph)
    assert not any(found.values()), found
    buckets = full_validate(graph)
    assert not buckets["caselinker"], dict(buckets["caselinker"])
    evidenced = {(f, r, v) for f, r, v, _n in mapper.evidence_nodes
                 if f in ("investigative_steps", "supervised_release")}
    assert evidenced == {
        ("investigative_steps", "stated", "search_warrant"),
        ("investigative_steps", "stated", "forensic_exam"),
        ("investigative_steps", "device", "laptop"),
        ("supervised_release", "imposed", "3 years"),
    }


def test_a_supervised_release_sentence_is_not_minted_twice():
    _, graph = _graph(
        "steps_2024_002",
        supervised_release={"terms": ["10 years", "3 years"], "life": False},
        prosecution_outcome={
            "booking_status": "sentenced",
            "charges": [],
            "sentences": ["10 years supervised release"],
        },
    )
    nodes = _typed(graph, CAC_LEGAL.SupervisedRelease)
    labels = sorted(str(graph.value(n, RDFS.label)) for n in nodes)
    assert labels == ["10 years supervised release", "3 years"]


def test_lifetime_supervised_release_is_not_a_life_sentence():
    match = CaseToCAC._match_sentence
    assert match("lifetime term supervised release") == CAC_LEGAL.SupervisedRelease
    assert match("life supervised release") == CAC_LEGAL.SupervisedRelease
    assert match("10 years supervised release") == CAC_LEGAL.SupervisedRelease
    assert match("sentenced to life") == CAC_LEGAL.LifeImprisonmentSentence
    assert match("life in prison") == CAC_LEGAL.LifeImprisonmentSentence
    assert match("up to life") == CAC_LEGAL.LifeImprisonmentSentence
    assert match("25 years to life") == match("10-to-life") == CAC_LEGAL.PrisonSentence
    assert match("three years to life supervised release") == CAC_LEGAL.SupervisedRelease
    assert match("120 months") == CAC_LEGAL.PrisonSentence


def test_lifetime_supervised_release_is_one_node_beside_the_prison_term():
    _, graph = _graph(
        "steps_2024_003",
        supervised_release={"terms": ["life"], "life": True},
        prosecution_outcome={
            "booking_status": "sentenced",
            "charges": [],
            "sentences": ["240 months", "lifetime term supervised release"],
        },
    )
    assert not _typed(graph, CAC_LEGAL.LifeImprisonmentSentence)
    assert len(_typed(graph, CAC_LEGAL.PrisonSentence)) == 1
    nodes = _typed(graph, CAC_LEGAL.SupervisedRelease)
    assert [str(graph.value(n, RDFS.label)) for n in nodes] == ["lifetime term supervised release"]
