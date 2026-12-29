"""The queries the Analysis page writes, run over a few made-up graphs: a prosecution counts once.

The page is JavaScript, so node prints its queries (test_analysis_templates.js --queries) and rdflib runs them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from rdflib import Dataset, URIRef

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

TEMPLATES = Path(__file__).resolve().parents[1] / "ui" / "test_analysis_templates.js"
RES = "https://w3id.org/caselinker/resource/"
PREFIXES = f"""@prefix cac: <https://cacontology.projectvic.org#> . @prefix core: <https://cacontology.projectvic.org/core#> .
@prefix multi: <https://cacontology.projectvic.org/multi-jurisdiction#> . @prefix dcterms: <http://purl.org/dc/terms/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> . @prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> . @prefix oa: <http://www.w3.org/ns/oa#> . @prefix prov: <http://www.w3.org/ns/prov#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> . @prefix case: <{RES}case/> . @prefix platform: <{RES}platform/> .
@prefix agency: <{RES}agency/> . @prefix place: <{RES}location/> .
"""
SEXTORTION = "https://cacontology.projectvic.org/sextortion#SextortionIncident"
FILED = {"tx_ag_2021_001": ["pacer_one"]}


def document(case_id, date, *, platforms=(), state="texas-tx", agencies=(), sextortion=False, about=()):
    case = f"<{RES}case/{case_id}>"
    lines = [f'{case} a cac:CACInvestigation ; dcterms:identifier "{case_id}" ; dcterms:date "{date}"^^xsd:date ; dcterms:spatial place:{state} . place:{state} rdfs:label "{state}" .']
    lines += [f'platform:{p} a core:DigitalSystemEntity ; rdfs:label "{p}" .' for p in platforms]
    lines += [f'{case} multi:involvesAgency agency:{a} . agency:{a} rdfs:label "{a}" .' for a in agencies]
    lines += [f"{case} dcterms:relation <{RES}case/{other}> ." for other in about]
    if sextortion:
        lines.append(f"{case} cac:hasStep <{RES}case/{case_id}/event/1> . <{RES}case/{case_id}/event/1> a <{SEXTORTION}> .")
    return case_id, "\n".join(lines)


def passage(case_id, number, field, value, where, role=None, source=None):
    ann = f"<{RES}case/{case_id}/assertion/{number}>"
    selector = f'oa:start {where} ; oa:end {where + 4}' if source is None else f'rdf:value "page={where}"'
    return (
        f"{ann} a oa:Annotation ; dcterms:subject \"{field}\" ; prov:value {json.dumps(value)} ; oa:hasTarget _:t{number} .\n"
        + (f'{ann} dcterms:type "{role}" . _:t{number} oa:hasSource <{RES}case/{case_id}/filing/{source}> .\n' if source else "")
        + f'_:t{number} oa:hasSelector _:q{number} , _:p{number} . _:q{number} oa:exact "words" . _:p{number} {selector} .\n'
    )


GRAPHS = [
    # one prosecution: the release names Kik, the filings name Snapchat, the agency and the offense
    document("tx_ag_2021_001", "2021-04-01", platforms=["kik"], about=["pacer_one"]),
    document("pacer_one", "2020-02-02", platforms=["kik", "snapchat"], agencies=["fbi"], sextortion=True, about=["tx_ag_2021_001"]),
    # one prosecution with two releases, and a filing in another state
    document("tx_ag_2022_001", "2022-05-05", platforms=["snapchat"], about=["pacer_two"]),
    document("tx_ag_2022_002", "2022-06-06", about=["pacer_two"]),
    document("pacer_two", "2022-01-01", platforms=["snapchat"], state="ohio-oh", about=["tx_ag_2022_001", "tx_ag_2022_002"]),
    # a release alone, and a court case alone
    document("tx_ag_2023_001", "2023-07-07", platforms=["snapchat"], agencies=["fbi"], sextortion=True),
    document("pacer_alone", "2019-01-01", platforms=["snapchat"], state="ohio-oh"),
    ("tx_ag_2021_001/provenance", passage("tx_ag_2021_001", 1, "sentence", "10 years", 7)),
    ("pacer_one/provenance", passage("pacer_one", 1, "prison_term", '{"months": 120}', 2, "JUDICIAL_FINDING", "judgment") + passage("pacer_one", 2, "charge", '{"offense": "x"}', 1, "ALLEGATION", "indictment")),
]


@pytest.fixture(scope="module")
def store():
    data = Dataset()
    for name, body in GRAPHS:
        data.graph(URIRef(f"{RES}case/{name}")).parse(data=PREFIXES + body, format="turtle")
    return data


def ask(store, question, scope):
    done = subprocess.run(["node", str(TEMPLATES), "--queries"], input=json.dumps([[question, scope, FILED]]), capture_output=True, text=True, check=True)
    return [{str(k): str(v) for k, v in row.asdict().items()} for row in store.query(json.loads(done.stdout)[0])]


COUNTS = [
    ("How many cases involve Snapchat?", {"all": 5, "press": 2, "pacer": 3}),
    # Kik is in the release and the offense in the filing: only the two read together say both.
    ("How many sextortion cases involve Kik?", {"all": 1, "press": 0, "pacer": 1}),
    ("How many cases do not involve Snapchat?", {"all": 0, "press": 2, "pacer": 0}),
    ("How many cases in Texas involve Snapchat?", {"all": 4, "press": 2, "pacer": 1}),
    # The year of a prosecution is the year of its release; a filing date does not add one.
    ("How many Snapchat cases in 2022?", {"all": 2, "press": 1, "pacer": 1}),
    ("How many Snapchat cases in 2020?", {"all": 0, "press": 0, "pacer": 1}),
    ("How many cases involve the FBI?", {"all": 2, "press": 1, "pacer": 1}),
]


@pytest.mark.parametrize("scope", ["all", "press", "pacer"])
@pytest.mark.parametrize("question, expected", COUNTS)
def test_a_prosecution_counts_once(store, question, expected, scope):
    [row] = ask(store, question, scope)
    assert row["cases"] == str(expected[scope])


def test_cases_are_listed_under_the_release_with_what_both_documents_say(store):
    rows = {r["caseId"]: sorted(r["platforms"].split(", ")) for r in ask(store, "sextortion cases", "all")}
    assert rows == {"tx_ag_2021_001": ["kik", "snapchat"], "tx_ag_2023_001": ["snapchat"]}


@pytest.mark.parametrize("scope, expected", [("all", {"snapchat": 5, "kik": 1}), ("press", {"snapchat": 2, "kik": 1}), ("pacer", {"snapchat": 3, "kik": 1})])
def test_platforms_by_number_of_cases(store, scope, expected):
    assert {r["label"]: int(r["cases"]) for r in ask(store, "Which platforms appear most often?", scope)} == expected


def test_cases_by_state_and_by_year(store):
    assert {r["st"]: r["cases"] for r in ask(store, "Snapchat cases by state", "all")} == {"TX": "4", "OH": "3"}
    assert {r["year"]: r["cases"] for r in ask(store, "Snapchat cases per year", "all")} == {"2019": "1", "2021": "1", "2022": "2", "2023": "1"}


@pytest.mark.parametrize("scope, expected", [
    ("all", {("tx_ag_2021_001", "10 years"), ("pacer_one", '{"months": 120}')}),
    ("press", {("tx_ag_2021_001", "10 years")}),
    ("pacer", {("pacer_one", '{"months": 120}')}),
])
def test_one_case_is_answered_from_its_documents(store, scope, expected):
    rows = ask(store, "What sentence in tx_ag_2021_001?", scope)
    assert {(r["document"].rsplit("/", 1)[1], r["value"]) for r in rows} == expected


def test_a_passage_of_a_filing_names_the_filing_the_page_and_who_says_it(store):
    [row] = ask(store, "What sentence in pacer_one?", "all")
    assert (row["filing"].rsplit("/", 1)[1], row["page"], row["role"]) == ("judgment", "page=2", "JUDICIAL_FINDING")
