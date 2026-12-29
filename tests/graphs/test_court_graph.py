"""The graph of a court case, from made-up PDFs to Turtle, and the walk between it and its press release."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from rdflib import DCTERMS, Graph, RDF, URIRef

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "storage"))
from test_document_store import CAPTION, INDICTMENT, JUDGMENT, STAMP, pdf, press_case  # noqa: E402

from caselinker.graphs.graph_generate import generate_graphs, load_all_case_ids  # noqa: E402
from caselinker.graphs.provenance_export import validate_provenance  # noqa: E402
from caselinker.processing.court.case import states  # noqa: E402
from caselinker.processing.document_kinds import cases_of_kind  # noqa: E402
from caselinker.storage.storage import CaseStorage  # noqa: E402

COURT, PRESS = "pacer_x_case_001", "tx_ag_2021_001"
SUPERSEDING = (
    STAMP.format(12, "06/02/21") + CAPTION + "SUPERSEDING INDICTMENT\nTHE GRAND JURY CHARGES:\nCOUNT ONE\nOn or about March 3, 2021, in the Western District of Texas, the defendant enticed Minor Victim 1 on Snapchat.\n"
    "In violation of Title 18, United States Code, Section 2422(b).\nCOUNT TWO\nFrom in or about March 2021 to in or about May 2021, in the Western District of Texas, the defendant did knowingly possess files.\n"
    "In violation of Title 18, United States Code, Section 2252A(a)(5)(B).\n"
)
AFFIDAVIT = (
    STAMP.format(2, "03/10/21") + CAPTION + "STATEMENT OF FACTS\nThe National Center for Missing and Exploited Children sent a CyberTip to the police.\n"
    "Minor Victim 1 was 13 years old. Quillon Marden wrote to her on Snapchat.\n"
    "The CyberTip was submitted to NCMEC by Google. Agents executed a search warrant at his home.\n"
    "They seized his laptop that day. A forensic examination of it revealed 70 images.\n"
)
PREFIXES = """
PREFIX cac: <https://cacontology.projectvic.org#> PREFIX legal: <https://cacontology.projectvic.org/legal-outcomes#>
PREFIX dcterms: <http://purl.org/dc/terms/> PREFIX core: <https://ontology.unifiedcyberontology.org/uco/core/>
PREFIX gufo: <http://purl.org/nemo/gufo#> PREFIX oa: <http://www.w3.org/ns/oa#> PREFIX prov: <http://www.w3.org/ns/prov#> PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("court")
    names = {"indictment": INDICTMENT, "superseding_indictment": SUPERSEDING, "statement_of_facts": AFFIDAVIT, "judgment": JUDGMENT}
    files = [pdf(folder / f"{COURT}_{name}.pdf", text) for name, text in names.items()]
    storage = CaseStorage(str(folder / "t.db"))
    storage.store_cases([press_case(), {**press_case("tx_ag_2021_002"), "person_spans": []}])
    storage.store_document_cases(cases_of_kind("pacer", files))
    result = generate_graphs(load_all_case_ids(folder / "t.db"), folder / "out", db_path=folder / "t.db")
    assert not result["failed"] and result["coverage_gaps"] == []  # SHACL passed, and every age and sentence has its evidence
    assert sorted(result["generated"]) == [COURT, PRESS, "tx_ag_2021_002"]
    return folder, storage


def read(built, *names):
    graph = Graph()
    for name in names:
        graph.parse(built[0] / "out" / f"{name}.ttl")
    return graph


def ask(graph, query):
    return sorted(tuple(str(v).rsplit("/", 1)[-1] for v in row) for row in graph.query(PREFIXES + query))


@pytest.mark.parametrize("start, end", [(PRESS, COURT), (COURT, PRESS)])
def test_one_step_leads_from_a_release_to_its_court_case_and_back(built, start, end):
    assert ask(read(built, start), f'SELECT ?other {{ ?case dcterms:identifier "{start}" ; dcterms:relation ?other }}') == [(end,)]


def test_a_walk_from_the_release_reaches_the_sentence_and_the_filing_that_states_it(built):
    walk = """SELECT ?filing ?date ?months { ?press dcterms:identifier "tx_ag_2021_001" ; dcterms:relation ?court . ?court core:object ?filing .
              ?filing dcterms:date ?date ; dcterms:references ?sentence . ?sentence legal:sentenceDurationMonths ?months }"""
    assert ask(read(built, PRESS, COURT), walk) == [("judgment", "2022-02-01", "120")]


def test_steps_of_the_investigation_are_the_nodes_a_press_case_has(built):
    steps = "SELECT ?step { ?case cac:hasStep ?step . FILTER(CONTAINS(STR(?step), '/step/')) }"
    assert ask(read(built, COURT), steps) == [("forensic-exam",), ("laptop",), ("search-warrant",)]
    stated = "SELECT ?filing ?step { ?filing dcterms:references ?step . FILTER(REGEX(STR(?step), '/step/|/cybertip')) }"
    assert ask(read(built, COURT), stated) == [("statement_of_facts", step) for step in ("cybertip", "forensic-exam", "google", "laptop", "search-warrant")]


def test_a_court_case_is_in_the_state_of_its_district_like_a_press_case(built):
    texas = "https://w3id.org/caselinker/resource/location/texas-tx"
    assert {str(place) for place in read(built, COURT).objects(None, DCTERMS.spatial)} == {texas}
    evidence = read(built, f"{COURT}.provenance")
    assert evidence.query(PREFIXES + f'ASK {{ ?a dcterms:subject "district" ; core:object <{texas}> }}').askAnswer


@pytest.mark.parametrize("district, state", [
    ("Western District of Texas", "Texas"), ("District of Columbia", "District of Columbia"), ("District of New Jersey", "New Jersey"),
])
def test_the_state_of_a_federal_district(district, state):
    assert states({"extracted_features": {"legal_context": {"federal_districts": [district]}}}) == [state]


def test_a_release_with_no_court_case_has_no_such_edge(built):
    assert "dcterms:relation" not in (built[0] / "out" / "tx_ag_2021_002.ttl").read_text()


def test_only_its_own_graph_calls_a_case_an_investigation(built):
    for name in (COURT, PRESS):
        assert ask(read(built, name), "SELECT ?case { ?case a cac:CACInvestigation }") == [(name,)]


def test_filings_carry_their_class_date_and_counts(built):
    rows = "SELECT ?filing ?class ?filed ?counts { ?filing a ?class ; legal:filedDate ?filed ; legal:chargingInstrumentCounts ?counts FILTER(?class != legal:ChargingInstrument) }"
    assert ask(read(built, COURT), rows) == [
        ("indictment", "legal-outcomes#Indictment", "2021-03-09", "1"),
        ("superseding_indictment", "legal-outcomes#SupersedingIndictment", "2021-06-02", "2"),
    ]
    assert ask(read(built, COURT), "SELECT ?new ?old { ?new legal:supersedes ?old }") == [("superseding_indictment", "indictment")]


def test_a_charge_names_its_statute_and_the_filings_that_state_it(built):
    rows = "SELECT ?statute ?filing { ?charge a legal:FederalCharge ; legal:statuteCitation ?statute . ?filing dcterms:references ?charge }"
    assert ask(read(built, COURT), rows) == [("18 U.S.C. 2422(b)", f) for f in ("indictment", "judgment", "superseding_indictment")]


def test_evidence_gives_filing_page_and_masked_snippet(built):
    evidence = read(built, f"{COURT}.provenance")
    assert validate_provenance(evidence)[0]
    rows = """SELECT ?filing ?page ?who { ?a dcterms:subject "prison_term" ; dcterms:type ?who ; oa:hasTarget ?t .
              ?t oa:hasSource ?filing ; oa:hasSelector [ a oa:FragmentSelector ; rdf:value ?page ] }"""
    assert ask(evidence, rows) == [("judgment", "page=1", "JUDICIAL_FINDING")]
    snippets = [str(q) for q, in evidence.query(PREFIXES + "SELECT ?q { ?s a oa:TextQuoteSelector ; oa:exact ?q }")]
    assert any("[withheld]" in q for q in snippets) and max(map(len, snippets)) < 300


def test_no_name_or_docket_number_in_any_file(built):
    for path in (built[0] / "out").glob(f"{COURT}*"):
        text = path.read_text().lower()
        assert not any(word in text for word in ("quillon", "marden", "00417")), path.name


def test_two_defendants_with_the_same_term_have_a_sentence_each():
    from caselinker.graphs.features_to_cac import CaseToCAC

    fact = {"field": "prison_term", "value": {"months": 60, "defendant": 1}, "filing_id": "docket", "standing": "DOCKET", "page": 1, "snippet": "", "count_number": None}
    case = {
        "id": COURT, "document_kind": "pacer", "source": "PACER", "prosecution_outcome": {"booking_status": "sentenced", "charges": [], "sentences": ["60 months", "60 months"]},
        "filings": [{"filing_id": "docket", "doc_type": "docket"}], "facts": [fact, {**fact, "value": {"months": 60, "defendant": 2}}],
    }
    mapper = CaseToCAC()
    mapper.map_case(case)
    assert [str(node).rsplit("/", 1)[-1] for field, _r, _v, node in mapper.evidence_nodes if field == "fact"] == ["1", "2"]


def test_a_database_from_before_the_court_tables_still_lists_its_cases(tmp_path):
    storage = CaseStorage(str(tmp_path / "old.db"))
    storage.store_cases([press_case()])
    with sqlite3.connect(tmp_path / "old.db") as db:
        for table in ("document_case_links", "document_facts", "document_filings", "document_cases"):
            db.execute(f"drop table {table}")
    assert load_all_case_ids(tmp_path / "old.db") == [PRESS]
    assert CaseStorage.read_only(str(tmp_path / "old.db")).get_case(PRESS)["id"] == PRESS


@pytest.mark.skipif(not (Path(__file__).resolve().parents[2] / ".git").exists() or not shutil.which("git"), reason="needs a git checkout")
def test_git_ignores_the_file_that_quotes_filings_and_keeps_the_graph():
    root = Path(__file__).resolve().parents[2]
    ignored = lambda name: subprocess.run(["git", "check-ignore", "-q", "--no-index", f"ontology/graph_output/{name}"], cwd=root).returncode == 0
    assert ignored(f"{COURT}.provenance.ttl") and ignored(f"analysis/{COURT}.provenance.ttl")
    assert not ignored(f"{COURT}.ttl") and not ignored(f"{COURT}.jsonld") and not ignored(f"{PRESS}.provenance.ttl")


def test_no_number_of_charges_where_the_judgment_gives_none(built):
    query = f'''SELECT ?label ?n {{ ?case dcterms:identifier "{COURT}" ; cac:hasStep ?proceeding . ?proceeding legal:hasCharge/rdfs:label ?label .
               OPTIONAL {{ ?proceeding legal:chargeCount ?n }} }}'''
    found = ask(read(built, COURT), "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>" + query)
    assert found and {n for _, n in found} == {"None"}


def test_the_offenses_of_a_case_in_the_order_they_are_said_to_have_happened(built):
    query = f'''SELECT ?when ?offense {{ ?case dcterms:identifier "{COURT}" ; core:object ?event .
               ?event a <https://cacontology.projectvic.org/core#Event> ; dcterms:date ?when ; dcterms:type ?offense . }} ORDER BY ?when'''
    rows = [tuple(map(str, row)) for row in read(built, COURT).query(PREFIXES + query)]
    assert rows == [("2021-03-03/2021-03-03", "coercion and enticement of a minor"), ("2021-03/2021-05", "possession of CSAM")]
    said = " ".join(str(o) for s, _, o in read(built, COURT) if "/offense/" in str(s))
    assert "ictim" not in said and "Marden" not in said


def test_an_offense_carries_its_charge_platform_days_and_evidence(built):
    graph, evidence = read(built, COURT), Graph().parse(built[0] / "out" / f"{COURT}.provenance.ttl")
    first, second = (URIRef(f"https://w3id.org/caselinker/resource/case/{COURT}/offense/{n}") for n in (1, 2))
    assert ask(graph, f"SELECT ?label {{ ?charge dcterms:subject <{first}> ; <http://www.w3.org/2000/01/rdf-schema#label> ?label }}") == [("coercion and enticement of a minor",)]
    assert ask(graph, f"SELECT ?platform {{ <{first}> cac:usesChannel ?platform }}") == [("snapchat",)]
    assert ask(graph, f"SELECT ?a ?b {{ <{first}> gufo:hasBeginPointInXSDDate ?a ; gufo:hasEndPointInXSDDate ?b }}") == [("2021-03-03", "2021-03-03")]
    assert ask(graph, f"SELECT ?a {{ <{second}> gufo:hasBeginPointInXSDDate ?a }}") == []  # a month is not a day
    who = f"SELECT DISTINCT ?standing {{ ?note core:object <{first}> ; dcterms:type ?standing }}"
    assert ask(evidence, who) == [("ALLEGATION",)]


def test_the_legal_stages_lead_from_one_to_the_next(built):
    steps = f'''SELECT ?day ?from ?to {{ ?case dcterms:identifier "{COURT}" ; cac:hasPhase ?from . ?from legal:transitionsToPhase ?to ; gufo:hasBeginPointInXSDDate ?day }}'''
    assert ask(read(built, COURT), steps) == [("2021-03-09", "indicted", "sentenced")]


@pytest.mark.parametrize(
    "filings, steps",
    [
        ([("complaint", "2021-01-02"), ("indictment", "2021-02-03"), ("plea_agreement", "2021-05-01"), ("judgment", "2021-09-01")],
         [("charged", "indicted"), ("indicted", "pleaded_guilty"), ("pleaded_guilty", "sentenced")]),
        ([("indictment", "2021-02-03"), ("information", "2021-04-01"), ("plea_agreement", None)], [("charged", "pleaded_guilty"), ("indicted", "charged")]),
        ([("plea_agreement", "2021-05-01"), ("judgment", "2021-03-01")], []),  # the judgment is another defendant's
        ([("other", "2021-05-01")], []),
    ],
)
def test_a_step_between_stages_never_runs_against_the_dates(filings, steps):
    from caselinker.graphs import court_graph

    graph, case = Graph(), {"id": COURT, "filings": [{"filing_id": kind, "doc_type": kind, "filed": filed} for kind, filed in filings]}
    court_graph.map_stages(graph, case, court_graph.case_iri(COURT))
    assert ask(graph, "SELECT ?a ?b { ?a legal:transitionsToPhase ?b }") == steps
