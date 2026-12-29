"""Building a case graph again gives the same file when the case did not change (#200)."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest
from rdflib import Graph, Literal, Namespace, URIRef

import caselinker.graphs.features_to_cac as features_to_cac
from caselinker.graphs.features_to_cac import AZICAC_2011_006_FIXTURE, CaseToCAC, _write_serialized, flatten_dataset

FORMATS = {"turtle": "case.ttl", "json-ld": "case.jsonld"}
BUILD = """
import sys
from pathlib import Path
from caselinker.graphs.features_to_cac import AZICAC_2011_006_FIXTURE, CaseToCAC, _write_serialized, flatten_dataset

graph = flatten_dataset(CaseToCAC().map_case(AZICAC_2011_006_FIXTURE)[0])
_write_serialized(graph, Path(sys.argv[1]) / "case.ttl", "turtle")
_write_serialized(graph, Path(sys.argv[1]) / "case.jsonld", "json-ld")
"""


@pytest.fixture(scope="module")
def builds(tmp_path_factory):
    """The same case built in two processes. Each hash seed gives Python's sets another order."""
    folders = []
    for seed in ("1", "2"):
        out = tmp_path_factory.mktemp(f"seed_{seed}")
        env = dict(os.environ, PYTHONHASHSEED=seed, DATABASE_URL="")
        subprocess.run([sys.executable, "-c", BUILD, str(out)], env=env, check=True, capture_output=True)
        folders.append(out)
    return folders


@pytest.mark.parametrize("name", FORMATS.values())
def test_two_processes_write_the_same_bytes(builds, name):
    first, second = builds
    assert (first / name).read_bytes() == (second / name).read_bytes()


@pytest.mark.parametrize("fmt, name", FORMATS.items())
def test_only_the_order_changes(tmp_path, fmt, name):
    """The file holds the same triples as the one rdflib writes on its own."""
    graph = flatten_dataset(CaseToCAC().map_case(AZICAC_2011_006_FIXTURE)[0])
    _write_serialized(graph, tmp_path / name, fmt)
    ours = Graph().parse(tmp_path / name, format=fmt)
    assert set(ours) == set(Graph().parse(data=graph.serialize(format=fmt), format=fmt))
    assert len(ours) == len(graph)


@pytest.mark.parametrize("fmt, name", FORMATS.items())
def test_equal_numbers_keep_one_order(tmp_path, fmt, name):
    """5 and 5.0 compare as equal, so sorting by value alone would leave their order to chance."""
    case, term = URIRef("https://example.org/case"), URIRef("https://example.org/terms#term")
    values = [Literal(5), Literal(5.0)]
    written = set()
    for order in (values, values[::-1]):
        graph = Graph()
        for value in order:
            graph.add((case, term, value))
        _write_serialized(graph, tmp_path / name, fmt)
        written.add((tmp_path / name).read_bytes())
    assert len(written) == 1


def test_every_vocabulary_of_the_mapper_has_a_name(tmp_path):
    """An unnamed one is numbered, so a case that starts to use it would renumber the others."""
    graph = Graph()
    CaseToCAC._bind_namespaces(graph)
    for vocabulary in {v for v in vars(features_to_cac).values() if isinstance(v, Namespace)}:
        graph.add((URIRef("https://example.org/case"), vocabulary["term"], Literal("value")))
    _write_serialized(graph, tmp_path / "case.ttl", "turtle")
    assert "@prefix ns" not in (tmp_path / "case.ttl").read_text()


def test_a_case_file_names_its_vocabularies(builds):
    turtle = (builds[0] / "case.ttl").read_text()
    assert "@prefix ns" not in turtle
    assert "a cacontology:CACInvestigation" in turtle
