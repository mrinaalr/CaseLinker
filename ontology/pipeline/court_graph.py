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

from caselinker.processing.terms import csam

BASE = Namespace("https://w3id.org/caselinker/resource/")
CAC = Namespace("https://cacontology.projectvic.org#")
CAC_CORE = Namespace("https://cacontology.projectvic.org/core#")
CAC_LEGAL = Namespace("https://cacontology.projectvic.org/legal-outcomes#")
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
PHASES = {"charged": CAC.LegalProcessPhase, "indicted": CAC.LegalProcessPhase, "pleaded_guilty": CAC_LEGAL.PreTrialPhase, "sentenced": CAC_LEGAL.SentencingPhase}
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

    charge_of = lambda offense: charges.get(csam(offense)) or by_class.get(match_charge(offense, [])[0])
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
            if value["name"] in ((case.get("extracted_features") or {}).get("legal_context") or {}).get("federal_districts", ()):
                nodes += g.objects(inv_uri, DCTERMS.spatial)
        elif field == "victim_age" and value["who"] == "child":
            nodes += [ages[str(value["age"])]] if str(value["age"]) in ages else []
        elif field == "investigation":
            step = {"search_warrant": "step/search-warrant", "forensic_exam": "step/forensic-exam", "cybertip": "cybertip"}.get(value["what"])
            if value["what"] == "device_seizure":
                step = f"step/device-seizure/{_slug(value['device'])}"
            elif value["what"] == "cybertip_reporter":
                step = f"cybertip/reporter/{_slug(value['name'])}"
            nodes += [BASE[f"case/{case_id}/{step}"]] if step else []
        for (filing_id, number), event in events.items():
            convicted = field == "conviction" and str(g.value(event, DCTERMS.type)) == csam(value["offense"])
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
    """The legal stages the filings document, each with the day its first filing was entered, and the step to the next."""
    from caselinker.processing.court.sequence import stages

    before = None
    for stage in stages(case):
        node = BASE[f"case/{case['id']}/phase/{stage['stage']}"]
        for kind in (PHASES[stage["stage"]], CAC_CORE.Phase):
            g.add((node, RDF.type, kind))
        g.add((node, RDFS.label, Literal(stage["stage"].replace("_", " "))))
        g.add((inv_uri, CAC.hasPhase, node))
        if stage["entered"]:
            g.add((node, GUFO.hasBeginPointInXSDDate, Literal(stage["entered"], datatype=XSD.date)))
        for filing_id in stage["filings"]:
            g.add((filing_iri(case["id"], filing_id), DCTERMS.references, node))
        if stage["follows"]:
            g.add((before, CAC_LEGAL.transitionsToPhase, node))
        before = node


def map_offenses(g: Graph, case: Dict[str, Any], inv_uri: URIRef, charge_of: Any) -> Dict[Tuple[str, int], URIRef]:
    """One event for each numbered count of the last charging document: the offense, when it is said to have
    happened, and the platform it names. Nothing here says who was harmed.

    Returns the event of each (filing, count number).
    """
    from caselinker.graphs.features_to_cac import _slug
    from caselinker.processing.court.sequence import offenses

    filing_id, charged = offenses(case)
    events = {}
    for count in charged:
        number, offense = count["count"], csam(count["offense"])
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
        if count["start"]:
            g.add((event, DCTERMS.date, Literal(f"{count['start']}/{count['end']}")))  # an ISO 8601 interval, as exact as the count is
            for point, day in ((GUFO.hasBeginPointInXSDDate, count["start"]), (GUFO.hasEndPointInXSDDate, count["end"])):
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    g.add((event, point, Literal(day, datatype=XSD.date)))
        for platform in count["platforms"]:
            node = BASE[f"platform/{_slug(platform)}"]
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
        title = csam(f"{fact['field'].replace('_', ' ')} · {', '.join(str(v) for v in fact['value'].values())}")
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
