"""What a court case adds to its graph: the filings, what each one states, and the releases about the case.

The investigation, charges, sentences, people, platforms, agencies and district are mapped by
``features_to_cac`` exactly as for a press case, so one query reads both. This module adds what only
court records have. It uses CAC, UCO, Dublin Core and PROV terms and mints none.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef
from rdflib.namespace import DCTERMS, XSD

BASE = Namespace("https://w3id.org/caselinker/resource/")
CAC = Namespace("https://cacontology.projectvic.org#")
CAC_CORE = Namespace("https://cacontology.projectvic.org/core#")
CAC_LEGAL = Namespace("https://cacontology.projectvic.org/legal-outcomes#")
CAC_NCMEC = Namespace("https://cacontology.projectvic.org/us/ncmec#")
UCO_CORE = Namespace("https://ontology.unifiedcyberontology.org/uco/core/")
GUFO = Namespace("http://purl.org/nemo/gufo#")

# Every other filing is a cac-core:Artifact. CAC's ConvictionRecord asks for how the conviction came about
# and its date, which are not read, so a judgment is not typed as one.
FILING_CLASSES = {
    "complaint": CAC_LEGAL.CriminalComplaint,
    "indictment": CAC_LEGAL.Indictment,
    "superseding_indictment": CAC_LEGAL.SupersedingIndictment,
    "information": CAC_LEGAL.CriminalInformation,
    "superseding_information": CAC_LEGAL.CriminalInformation,
}
# The stages a filing documents, in the order the law sets. A case shows the ones its filings show.
STAGES = (
    ("charged", ("complaint", "information", "superseding_information"), CAC.LegalProcessPhase),
    ("indicted", ("indictment", "superseding_indictment"), CAC.LegalProcessPhase),
    ("pleaded_guilty", ("plea_agreement", "plea_transcript"), CAC_LEGAL.PreTrialPhase),
    ("sentenced", ("judgment", "amended_judgment"), CAC_LEGAL.SentencingPhase),
)
# Of several charging documents, the last one says what the case is about.
_LATEST = ("complaint", "indictment", "superseding_indictment", "information", "superseding_information")
_LINK_LABELS = {
    "docket": "same case number and district",
    "defendant": "same defendant and place",
    "file_name": "court file named after the release",
    "codefendant": "release about another defendant of the case",
}
_SENTENCES = {"prison_term": "", "supervised_release": " supervised release", "probation": " probation"}

# How often a value read right when unseen filings were checked by eye.
CONFIDENCE = "0.90"
CONDUCT_CONFIDENCE = "0.67"


def case_iri(case_id: str) -> URIRef:
    return BASE[f"case/{case_id}"]


def filing_iri(case_id: str, filing_id: str) -> URIRef:
    return BASE[f"case/{case_id}/filing/{filing_id}"]


def map_linked_cases(g: Graph, case: Dict[str, Any], inv_uri: URIRef) -> None:
    """The edge from a release to its court case and back. Both graphs carry the same nodes, so either is a start."""
    is_court = bool(case.get("document_kind"))
    for link in case.get("linked_cases") or ():
        other = case_iri(link["case_id"])
        court, press = (inv_uri, other) if is_court else (other, inv_uri)
        g.add((inv_uri, DCTERMS.relation, other))
        g.add((other, RDF.type, CAC_CORE.EnduringEntity))  # its own graph says it is an investigation, so none is counted twice
        g.add((other, DCTERMS.identifier, Literal(link["case_id"])))
        g.add((other, RDFS.label, Literal(f"Case {link['case_id']}")))
        relation = URIRef(f"{court}/press/{str(press).rsplit('/', 1)[-1]}")
        g.add((relation, RDF.type, UCO_CORE.Relationship))
        g.add((relation, UCO_CORE.source, court))
        g.add((relation, UCO_CORE.target, press))
        g.add((relation, UCO_CORE.isDirectional, Literal(False)))
        g.add((relation, UCO_CORE.kindOfRelationship, Literal("Related_To")))
        g.add((relation, RDFS.label, Literal(_LINK_LABELS.get(link["method"], link["method"]))))


def _sentence_label(fact: Dict[str, Any]) -> str:
    from caselinker.processing.court.case import _term

    return "" if fact["value"].get("unknown_total") else _term(fact["value"]) + _SENTENCES[fact["field"]]


def map_filings(g: Graph, case: Dict[str, Any], inv_uri: URIRef, match_charge: Any, ages: Dict[str, URIRef]) -> List[Tuple[int, URIRef]]:
    """Add the filings and tie each to the charges, statutes, sentences, ages and platforms it states.

    Returns (position of a fact, node it supports) for the evidence graph.
    """
    from caselinker.graphs.features_to_cac import _ascii_slug, _slug

    case_id, facts = case["id"], case.get("facts") or []
    labelled = lambda of: {str(g.value(node, RDFS.label)): node for node in g.subjects(RDF.type, of)}
    charges = labelled(CAC_LEGAL.CriminalCharge)
    by_class = {match_charge(label, [])[0]: node for label, node in charges.items()}
    by_class.pop(CAC_LEGAL.CriminalCharge, None)
    sentences: Dict[str, List[URIRef]] = defaultdict(list)
    for node in sorted(g.subjects(RDF.type, CAC_LEGAL.CriminalSentence), key=lambda n: int(str(n).rsplit("/", 1)[-1])):
        sentences[str(g.value(node, RDFS.label))].append(node)
    taken: Dict[Tuple[str, str], int] = defaultdict(int)

    charge_of = lambda offense: charges.get(offense) or by_class.get(match_charge(offense, [])[0])
    map_stages(g, case, inv_uri)
    events = map_offenses(g, case, inv_uri, charge_of)

    supports: List[Tuple[int, URIRef]] = []
    counts: Dict[str, set] = defaultdict(set)
    for position, fact in enumerate(facts):
        field, value, nodes = fact["field"], fact["value"], []
        if field in ("charge", "plea", "conviction"):
            charge = charge_of(value["offense"])
            if charge is not None:
                nodes.append(charge)
                g.add((charge, RDF.type, CAC_LEGAL.FederalCharge))
                g.add((charge, CAC_LEGAL.statuteCitation, Literal(value["statute"])))
            nodes.append(BASE[f"statute/{_ascii_slug(value['statute'])}"])
            if field == "charge" and fact.get("count_number"):
                counts[fact["filing_id"]].add(fact["count_number"])
        elif field in _SENTENCES:
            label = _sentence_label(fact)
            at = taken[(fact["filing_id"], label)]  # two defendants can have the same term
            taken[(fact["filing_id"], label)] += 1
            nodes += sentences.get(label, [])[at : at + 1]
            if nodes and "months" in value:
                g.add((nodes[0], CAC_LEGAL.sentenceDurationMonths, Literal(value["months"], datatype=XSD.integer)))
        elif field == "platform":
            nodes.append(BASE[f"platform/{_slug(value['name'])}"])
        elif field == "district":
            nodes.append(BASE[f"jurisdiction/{_ascii_slug(value['name'])}"])
        elif field == "victim_age" and value["who"] == "child":
            nodes += [ages[str(value["age"])]] if str(value["age"]) in ages else []
        elif field == "investigation" and value["what"] == "cybertip":
            nodes += g.subjects(RDF.type, CAC_NCMEC.NCMECCybertipReport)
        for (filing_id, number), event in events.items():
            convicted = field == "conviction" and str(g.value(event, DCTERMS.type)) == value["offense"]
            if number == fact.get("count_number") and (filing_id == fact["filing_id"] or convicted):
                nodes.append(event)
        supports += [(position, node) for node in nodes if (node, None, None) in g]

    filed = case.get("filings") or []
    for filing in filed:
        node, known = filing_iri(case_id, filing["filing_id"]), FILING_CLASSES.get(filing["doc_type"])
        g.add((node, RDF.type, known or CAC_CORE.Artifact))
        if known is not None:
            g.add((node, RDF.type, CAC_LEGAL.ChargingInstrument))
            if counts.get(filing["filing_id"]):
                g.add((node, CAC_LEGAL.chargingInstrumentCounts, Literal(len(counts[filing["filing_id"]]), datatype=XSD.integer)))
        g.add((node, RDFS.label, Literal(filing["filing_id"].replace("_", " "))))
        g.add((node, DCTERMS.type, Literal(filing["doc_type"])))
        g.add((node, DCTERMS.identifier, Literal(filing["filing_id"])))
        if filing.get("filed"):
            g.add((node, CAC_LEGAL.filedDate if known is not None else DCTERMS.date, Literal(filing["filed"], datatype=XSD.date)))
        g.add((inv_uri, UCO_CORE.object, node))
    for position, node in supports:
        g.add((filing_iri(case_id, facts[position]["filing_id"]), DCTERMS.references, node))

    # One of each leaves no doubt about which one it replaced.
    first, later = ([f for f in filed if f["doc_type"] == kind] for kind in ("indictment", "superseding_indictment"))
    if len(first) == len(later) == 1:
        g.add((filing_iri(case_id, later[0]["filing_id"]), CAC_LEGAL.supersedes, filing_iri(case_id, first[0]["filing_id"])))
        g.add((filing_iri(case_id, first[0]["filing_id"]), CAC_LEGAL.supersededBy, filing_iri(case_id, later[0]["filing_id"])))
    return supports


def map_stages(g: Graph, case: Dict[str, Any], inv_uri: URIRef) -> None:
    """The legal stages the filings document, each with the day its first filing was entered, and the step to the next.

    No step is stated against the dates: with several defendants one can be sentenced before another pleads.
    """
    found = []
    for name, kinds, phase in STAGES:
        filings = [f for f in case.get("filings") or () if f["doc_type"] in kinds]
        if filings:
            found.append((name, phase, filings, min((f["filed"] for f in filings if f.get("filed")), default="")))
    if len(found) > 1 and found[0][0] == "charged" and found[1][0] == "indicted" and found[0][3] > found[1][3] > "":
        found[:2] = found[1::-1]  # an information that came after the indictment
    before: Optional[Tuple[URIRef, str]] = None
    for name, phase, filings, entered in found:
        node = BASE[f"case/{case['id']}/phase/{name}"]
        for kind in (phase, CAC_CORE.Phase):
            g.add((node, RDF.type, kind))
        g.add((node, RDFS.label, Literal(name.replace("_", " "))))
        g.add((inv_uri, CAC.hasPhase, node))
        if entered:
            g.add((node, GUFO.hasBeginPointInXSDDate, Literal(entered, datatype=XSD.date)))
        for filing in filings:
            g.add((filing_iri(case["id"], filing["filing_id"]), DCTERMS.references, node))
        if before and not before[1] > entered > "":
            g.add((before[0], CAC_LEGAL.transitionsToPhase, node))
        before = (node, entered)


def map_offenses(g: Graph, case: Dict[str, Any], inv_uri: URIRef, charge_of: Any) -> Dict[Tuple[str, int], URIRef]:
    """One event for each numbered count of the last charging document: the offense, when it is said to have
    happened, and the platform it names. What is charged is alleged. Nothing here says who was harmed.

    Returns the event of each (filing, count number).
    """
    from caselinker.graphs.features_to_cac import _slug

    counted = {fact["filing_id"] for fact in case.get("facts") or () if fact["field"] == "charge" and fact.get("count_number")}
    charging = [f for f in case.get("filings") or () if f["filing_id"] in counted and f["doc_type"] in _LATEST]
    if not charging:
        return {}
    filing_id = max(charging, key=lambda f: (f.get("filed") or "", _LATEST.index(f["doc_type"])))["filing_id"]
    counts: Dict[int, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for fact in case["facts"]:
        if fact["filing_id"] == filing_id and fact.get("count_number"):
            counts[fact["count_number"]][fact["field"]].append(fact["value"])
    events = {}
    for number, said in sorted(counts.items()):
        if not said["charge"]:
            continue
        offense = said["charge"][0]["offense"]
        event = events[(filing_id, number)] = BASE[f"case/{case['id']}/offense/{number}"]
        g.add((event, RDF.type, CAC_CORE.Event))
        g.add((event, RDFS.label, Literal(f"count {number} · {offense}")))
        g.add((event, DCTERMS.identifier, Literal(number, datatype=XSD.integer)))
        g.add((event, DCTERMS.type, Literal(offense)))
        g.add((inv_uri, UCO_CORE.object, event))
        g.add((filing_iri(case["id"], filing_id), DCTERMS.references, event))
        charge = charge_of(offense)
        if charge is not None:
            g.add((charge, DCTERMS.subject, event))
        if len(said["offense_date"]) == 1:  # a count with several ranges is a list of dates, and no one span
            start, end = said["offense_date"][0]["start"], said["offense_date"][0]["end"]
            g.add((event, DCTERMS.date, Literal(f"{start}/{end}")))  # an ISO 8601 interval, as exact as the count is
            for point, day in ((GUFO.hasBeginPointInXSDDate, start), (GUFO.hasEndPointInXSDDate, end)):
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    g.add((event, point, Literal(day, datatype=XSD.date)))
        for platform in said["platform"]:
            node = BASE[f"platform/{_slug(platform['name'])}"]
            if (node, None, None) in g:
                g.add((event, CAC.usesChannel, node))
    return events


def build_evidence(case: Dict[str, Any], supports: Iterable[Tuple[int, URIRef]] = ()) -> Graph:
    """One annotation per value: the filing and page it came from, who stated it, and the stored snippet."""
    from caselinker.graphs.provenance_export import CL, OA, PROV

    case_id, inv_uri = case["id"], case_iri(case["id"])
    version = str((case.get("extracted_features") or {}).get("extraction_version") or "unrecorded")
    objects: Dict[int, List[URIRef]] = defaultdict(list)
    for position, node in supports:
        objects[position].append(node)

    g = Graph()
    for prefix, namespace in (("prov", PROV), ("oa", OA), ("cac-core", CAC_CORE), ("caselinker", CL), ("dcterms", DCTERMS), ("uco-core", UCO_CORE)):
        g.bind(prefix, namespace)
    activity, agent = BASE[f"case/{case_id}/extraction/{version}"], BASE["extractor/court_reader"]
    g.add((activity, RDF.type, PROV.Activity))
    g.add((activity, RDFS.label, Literal(f"extraction · {version}")))
    g.add((activity, CL.ruleSetVersion, Literal(version)))
    g.add((activity, PROV.wasAssociatedWith, agent))
    g.add((agent, RDF.type, PROV.SoftwareAgent))
    g.add((agent, RDFS.label, Literal("court_reader")))
    g.add((agent, DCTERMS.hasVersion, Literal(version)))
    g.add((agent, CL.evidenceFamily, Literal("surface_pattern")))
    g.add((inv_uri, RDFS.label, Literal(f"case · {case_id}")))
    g.add((inv_uri, PROV.wasGeneratedBy, activity))
    for filing in case.get("filings") or ():
        node = filing_iri(case_id, filing["filing_id"])
        g.add((node, RDF.type, PROV.Entity))
        g.add((node, RDFS.label, Literal(filing["filing_id"].replace("_", " "))))
        g.add((inv_uri, PROV.wasDerivedFrom, node))

    for position, fact in enumerate(case.get("facts") or ()):
        node = BASE[f"case/{case_id}/assertion/{position + 1}"]
        target, page, quote = (URIRef(f"{node}/{part}") for part in ("target", "page", "quote"))
        value = json.dumps(fact["value"], sort_keys=True)
        title = f"{fact['field'].replace('_', ' ')} · {', '.join(str(v) for v in fact['value'].values())}"
        g.add((node, RDF.type, OA.Annotation))
        g.add((node, RDF.type, CAC_CORE.AssessmentResult))
        g.add((node, RDFS.label, Literal(title)))
        g.add((node, DCTERMS.subject, Literal(fact["field"])))
        g.add((node, DCTERMS.type, Literal(fact["standing"])))  # who states it: a court, the accused, or one side
        g.add((node, PROV.value, Literal(value)))
        g.add((node, CAC_CORE.hasConfidence, Literal(CONDUCT_CONFIDENCE if fact["field"] == "conduct" else CONFIDENCE, datatype=XSD.decimal)))
        g.add((node, CAC_CORE.issuedAtTime, Literal(case["updated_at"], datatype=XSD.dateTimeStamp)))
        g.add((node, CAC_CORE.generatedBy, activity))
        g.add((node, CAC_CORE.usesMethod, agent))
        g.add((node, PROV.wasGeneratedBy, activity))
        g.add((node, OA.hasTarget, target))
        g.add((target, RDF.type, OA.SpecificResource))
        g.add((target, RDFS.label, Literal(f"passage · {title}")))
        g.add((target, OA.hasSource, filing_iri(case_id, fact["filing_id"])))
        g.add((target, OA.hasSelector, page))
        g.add((target, OA.hasSelector, quote))
        g.add((page, RDF.type, OA.FragmentSelector))
        g.add((page, RDFS.label, Literal(f"page {fact['page']}")))
        g.add((page, DCTERMS.conformsTo, URIRef("http://tools.ietf.org/rfc/rfc3778")))
        g.add((page, RDF.value, Literal(f"page={fact['page']}")))
        g.add((quote, RDF.type, OA.TextQuoteSelector))
        g.add((quote, RDFS.label, Literal("stored snippet, names withheld")))
        g.add((quote, OA.exact, Literal(fact["snippet"])))
        if objects[position]:
            g.add((node, RDF.type, UCO_CORE.Annotation))
            for supported in objects[position]:
                g.add((node, UCO_CORE.object, supported))
    return g


def export_evidence(case: Dict[str, Any], output_dir: Path, supports: Iterable[Tuple[int, URIRef]] = ()) -> Optional[Path]:
    """Write ``<case id>.provenance.ttl``, or nothing when no value was read."""
    from caselinker.graphs.provenance_export import validate_provenance

    if not case.get("facts"):
        return None
    graph = build_evidence(case, supports)
    conforms, report = validate_provenance(graph)
    if not conforms:
        raise RuntimeError(f"provenance SHACL failed for {case['id']}: {report[:500]}")
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{case['id']}.provenance.ttl"
    graph.serialize(destination=str(path), format="turtle")
    return path
