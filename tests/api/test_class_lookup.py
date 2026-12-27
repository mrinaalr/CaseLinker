"""Exercise the full-pool class query against a union of synthetic case graphs."""

import importlib.util
import sys
from pathlib import Path

import pytest
import requests
from rdflib import RDF, Dataset, Literal, Namespace
from rdflib.namespace import DCTERMS


@pytest.fixture
def lookup(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "cases.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")

    name = "caselinker_lookup_test_app"
    main_path = Path(__file__).resolve().parents[2] / "run" / "main.py"
    spec = importlib.util.spec_from_file_location(name, main_path)
    assert spec is not None and spec.loader is not None
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)

    return main._ontology_class_case_ids_via_sparql


def test_class_lookup_scopes_type_to_case_graph(lookup, monkeypatch):
    store = Dataset(default_union=True)
    cac = Namespace("https://cacontology.projectvic.org#")
    cases = Namespace("https://w3id.org/caselinker/resource/case/")
    for case_id in ("case_a", "case_b"):
        graph = store.graph(cases[case_id])
        investigation = cases[case_id + "/investigation"]
        graph.add((investigation, RDF.type, cac.CACInvestigation))
        graph.add((investigation, DCTERMS.identifier, Literal(case_id)))
    store.graph(cases.case_a).add((cases["case_a/role"], RDF.type, cac.VictimRole))

    def post(url, *, data, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = store.query(data["query"]).serialize(format="json")
        return response

    monkeypatch.setenv("OXIGRAPH_URL", "https://example.invalid")
    monkeypatch.setattr(requests, "post", post)
    assert lookup("VictimRole") == ({"case_a"}, False)
    assert lookup("CACInvestigation") == ({"case_a", "case_b"}, False)


def test_class_lookup_without_store_uses_index(lookup, monkeypatch):
    monkeypatch.delenv("OXIGRAPH_URL", raising=False)
    assert lookup("VictimRole") == (None, False)


def test_class_lookup_returns_more_than_5000_cases(lookup, monkeypatch):
    store = Dataset(default_union=True)
    cac = Namespace("https://cacontology.projectvic.org#")
    cases = Namespace("https://w3id.org/caselinker/resource/case/")
    ids = {f"case_{i}" for i in range(5100)}
    for case_id in ids:
        graph = store.graph(cases[case_id])
        investigation = cases[case_id + "/investigation"]
        graph.add((investigation, RDF.type, cac.CACInvestigation))
        graph.add((investigation, DCTERMS.identifier, Literal(case_id)))

    def post(url, *, data, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response._content = store.query(data["query"]).serialize(format="json")
        return response

    monkeypatch.setenv("OXIGRAPH_URL", "https://example.invalid")
    monkeypatch.setattr(requests, "post", post)
    assert lookup("CACInvestigation") == (ids, False)
