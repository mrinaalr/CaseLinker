"""SHACL does its shared work once, and still finds exactly what pyshacl finds (#203, #208)."""
from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest
from rdflib import RDF, BNode, Graph

pytest.importorskip("pyshacl")

import caselinker.graphs.shacl_validation as shacl_validation  # noqa: E402
from caselinker.graphs.features_to_cac import (  # noqa: E402
    AZICAC_2011_006_FIXTURE,
    CaseToCAC,
    flatten_dataset,
    get_core_shapes_path,
)
from caselinker.graphs.shacl_validation import SH, check_shapes, read_shapes  # noqa: E402

SHAPE = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
<urn:shape> a sh:NodeShape ; sh:targetNode <urn:a> ; sh:property [ sh:path <urn:p> ; sh:minCount %d ] .
"""


@pytest.fixture(scope="module")
def graphs():
    """One case, and copies of it with a different part of the triples left out of each."""
    case, _warnings = CaseToCAC().map_case(AZICAC_2011_006_FIXTURE)
    triples = sorted(flatten_dataset(case))
    return [triples] + [[t for i, t in enumerate(triples) if i % 7 != part] for part in range(7)]


def _violations(report):
    fields = (SH.focusNode, SH.resultPath, SH.resultMessage, SH.resultSeverity, SH.sourceConstraintComponent, SH.value)
    values = [[report.value(result, field) for field in fields] for result in report.subjects(RDF.type, SH.ValidationResult)]
    return sorted(["_" if isinstance(value, BNode) else str(value) for value in row] for row in values)


def _found(triples):
    conforms, report, _text = check_shapes(triples, read_shapes(get_core_shapes_path()))
    return conforms, _violations(report)


def test_the_violations_are_the_ones_pyshacl_finds(graphs):
    from pyshacl import validate

    found = 0
    for triples in graphs:
        data = Graph()
        for triple in triples:
            data.add(triple)
        shapes = Graph().parse(get_core_shapes_path(), format="turtle")
        conforms, report, _text = validate(data, shacl_graph=shapes, inference="none", allow_infos=True)
        assert _found(triples) == (conforms, _violations(report))
        found += len(_violations(report))
    assert found > len(graphs)   # the copies break shapes, so there was something to compare


def test_a_second_case_does_not_read_queries_or_shapes_again(graphs, monkeypatch):
    for triples in graphs:
        _found(triples)
    monkeypatch.setattr(shacl_validation, "prepareQuery", None)
    shapes = read_shapes(get_core_shapes_path())
    size = len(shapes)
    for triples in graphs:
        _found(triples)
    assert read_shapes(get_core_shapes_path()) is shapes
    assert len(shapes) == size


def test_an_edited_shapes_file_is_read_again(tmp_path):
    path = tmp_path / "shapes.ttl"
    path.write_text(SHAPE % 1)
    os.utime(path, (1, 1))
    assert check_shapes([], read_shapes(path))[0] is False
    path.write_text(SHAPE % 0)
    os.utime(path, (2, 2))
    assert check_shapes([], read_shapes(path))[0] is True


def test_threads_do_not_change_each_others_answers(graphs):
    alone = [_found(triples) for triples in graphs]
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        with ThreadPoolExecutor(8) as threads:
            together = list(threads.map(_found, graphs * 4))
    finally:
        sys.setswitchinterval(interval)
    assert together == alone * 4


SCHEMA = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix : <urn:> .
:Tablet rdfs:subClassOf :Device . :Device rdfs:subClassOf :Thing . :Officer rdfs:subClassOf :Person .
:seized rdfs:subPropertyOf :took ; rdfs:domain :Officer . :took rdfs:range :Thing ; rdfs:domain :Actor .
:Class a rdfs:Class .
"""
DATA = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix : <urn:> .
:officer :seized :ipad . :ipad a :Tablet ; :label "iPad" . :note a :Class .
:Phone rdfs:subClassOf :Device . :phone a :Phone . :Item a rdfs:Class . :Thing rdfs:subClassOf :Item .
:grabbed rdfs:subPropertyOf :seized . :other :grabbed :phone . :took rdfs:domain :Agent . :label rdfs:range :Text .
"""


def test_adding_a_case_infers_what_owlrl_infers_from_everything():
    from owlrl import DeductiveClosure
    from pyshacl.inference import CustomRDFSSemantics

    def closure(graph):
        DeductiveClosure(CustomRDFSSemantics).expand(graph)
        return graph

    schema, data = Graph().parse(data=SCHEMA), Graph().parse(data=DATA)
    expected = set(closure(schema + data))
    graph = closure(Graph().parse(data=SCHEMA))
    before = set(graph)
    added = shacl_validation._infer(graph, data)
    assert set(graph) == expected
    assert len(added) == len(set(added)) == len(expected - before) > 60


def test_the_full_check_finds_what_pyshacl_finds_and_forgets_the_case(graphs):
    from pyshacl import validate

    shapes, _removed = shacl_validation.load_shapes()
    ontologies = shacl_validation._inferred_ontologies()
    before = set(ontologies)
    found = []
    for triples in (graphs[0], graphs[3], graphs[0]):
        case = Graph()
        for triple in triples:
            case.add(triple)
        found.append(shacl_validation.full_validate(case))
        assert set(ontologies) == before
    assert found[0] == found[2] != found[1]

    case = Graph()
    for triple in graphs[3]:
        case.add(triple)
    _conforms, report, _text = validate(
        case, shacl_graph=shapes, ont_graph=shacl_validation.load_ontologies(), inference="rdfs", allow_warnings=True
    )
    assert found[1] == shacl_validation.classify_report(report)


def test_a_check_that_fails_leaves_nothing_behind_for_the_next_case(graphs, monkeypatch):
    import pyshacl

    def stopped(*_args, **_kwargs):
        raise KeyboardInterrupt

    case = Graph()
    for triple in graphs[0]:
        case.add(triple)
    before = set(shacl_validation._inferred_ontologies())
    only_in_case = set(case) - before
    with monkeypatch.context() as patch:
        patch.setattr(pyshacl, "validate", stopped)
        with pytest.raises(KeyboardInterrupt):
            shacl_validation.full_validate(case)
    after = set(shacl_validation._inferred_ontologies())
    assert only_in_case and not only_in_case & after
    assert len(after) == len(before)
