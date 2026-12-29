"""One court case from its filings, in the shape press cases have.

    record = batch_kind("pacer", paths)[0]     # filings with the text of every page
    case = read_case(record)                   # values, facts and snippets, and no page text

The graph mapper, the filters and the analysis read this case the way they read a press case. ``facts``
holds every reading behind a value: the filing, the page, who stated it and a short masked snippet.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict
from typing import Any, Dict, List, Sequence, Tuple

from caselinker.linkage.court_links import court_keys, defendant_keys, opened
from caselinker.processing.court.facts import CHARGING, JUDGMENTS, Fact, is_child_offense, offense, read_facts
from caselinker.processing.court.snippets import Snippets
from caselinker.processing.terms import wording

READER_VERSION = "court-1.0.0"


def read_case(record: Dict[str, Any]) -> Dict[str, Any]:
    """The settled case with its facts. The text of the filings stays behind."""
    facts = read_facts(record)
    snippets = Snippets(record)
    case = settle(record, facts)
    # Keys that find the press releases about this case. They mean nothing outside this process and are not stored.
    districts = case["extracted_features"]["legal_context"]["federal_districts"]
    district = districts[0] if districts else None
    case["link_keys"] = court_keys(record, district)
    judgments = [filing for filing in record["filings"] if filing["doc_type"] in JUDGMENTS]
    case["judged_keys"] = defendant_keys(judgments, district)
    case["opened"], case["file_keys"] = opened(record), list(record.get("file_keys") or ())
    case["source_files"] = list(record["source_files"])
    case["filings"] = [
        {
            **{key: value for key, value in filing.items() if key != "pages"},
            "scanned_pages": sum(page["method"] != "text_layer" for page in filing["pages"]),
        }
        for filing in record["filings"]
    ]
    first: Dict[Tuple[Any, ...], Fact] = {}
    for fact in facts:  # a value repeated through a filing is kept once, where it first appears
        if fact.field == "victim":
            continue  # what a filing calls a child is read to count the children, and never kept
        first.setdefault((fact.filing_id, fact.field, fact.count, tuple(sorted(fact.value.items()))), fact)
    case["facts"] = [
        {**asdict(fact), "snippet": snippets.around(fact.filing_id, fact.page, fact.start, fact.end, quoted=fact.field != "conduct")} for fact in first.values()
    ]
    return case


def _term(value: Dict[str, Any]) -> str:
    if value.get("life"):
        return "life"
    if "days" in value:
        return f"{value['days']} days"
    return f"{value['months']} months"


def settle(record: Dict[str, Any], facts: Sequence[Fact]) -> Dict[str, Any]:
    """The case as the graph mapper and the app read it: the same fields a press case has.

    Charges come from the judgment when there is one, then from the plea, then from the charging documents. The date
    is when the filings were filed, as a press case's is when the release came out. What only an advocate argued is left out, and so is every
    age that belongs to a persona or to a child seen in a seized file.
    """
    by_field: Dict[str, List[Fact]] = {}
    for fact in facts:
        by_field.setdefault(fact.field, []).append(fact)
    get = lambda name: by_field.get(name, [])
    stated = lambda name: [f for f in get(name) if f.standing != "ADVOCACY"]

    # The judgment speaks for the court. The clerk's docket sheet repeats it, so it is used where there is no judgment.
    signed = lambda name: [f for f in get(name) if f.standing == "JUDICIAL_FINDING"] or get(name)
    convicted = signed("conviction")
    stands = convicted or get("plea") or get("charge")
    counts: Dict[str, Dict[str, set]] = {}  # offense -> filing -> its count numbers
    for fact in stands:
        counts.setdefault(fact.value["offense"], {}).setdefault(fact.filing_id, set()).add(fact.count)
    statutes = sorted({f.value["statute"] for f in [*get("charge"), *get("plea"), *convicted]})
    topics = sorted({topic for f in stands for topic in _topics_of(f.value["statute"])})
    if any(f.value["what"] == "threat_to_expose" for f in stated("conduct")) and "sextortion" not in topics:
        topics = sorted([*topics, "sextortion"])
    if not any(map(is_child_offense, statutes)):
        topics = [topic for topic in topics if topic != "sextortion"]  # a threat by itself is not one

    sentences = [_term(f.value) for f in signed("prison_term") if not f.value.get("unknown_total")]
    sentences += [f"{_term(f.value)} supervised release" for f in signed("supervised_release")]
    sentences += [f"{_term(f.value)} probation" for f in signed("probation")]
    kinds = {f["doc_type"] for f in record["filings"]}
    if get("prison_term") or get("probation"):
        status = "sentenced"
    elif convicted or kinds & set(JUDGMENTS):
        status = "convicted"
    elif kinds & {"plea_agreement", "factual_basis", "factual_proffer", "statement_of_offense", "plea_transcript"}:
        status = "pleaded_guilty"
    elif kinds & {"indictment", "superseding_indictment"}:
        status = "indicted"
    elif kinds & set(CHARGING):
        status = "charged"
    else:
        status = None

    filed = sorted(filter(None, (f.get("filed") for f in record["filings"])))
    ranges = [f.value for f in get("offense_date")]
    ages = sorted({f.value["age"] for f in stated("victim_age") if f.value["who"] == "child"})
    labels: Dict[Tuple[str, bool], set] = {}  # one filing says "Minor Victim 1" where another says "Jane Doe 1" or "Victim A"
    for fact in stated("victim"):
        kind, _, mark = fact.value["label"].rpartition(" ")
        labels.setdefault((kind, mark.isdigit()), set()).add(mark)
    conduct = sorted({f.value["what"] for f in stated("conduct")})
    methods = {f.value["what"] for f in stated("investigation")}
    senders = sorted({f.value["name"] for f in stated("investigation") if f.value["what"] == "cybertip_reporter"})
    devices = sorted({f.value["device"] for f in stated("investigation") if "device" in f.value})
    steps = {step: step in methods for step in ("search_warrant", "device_seizure", "forensic_exam")}
    districts = [name for name, _ in Counter(f.value["name"] for f in get("district")).most_common(1)]
    return {
        "id": record["id"],
        "source": record["source"],
        "document_kind": record.get("document_kind", "pacer"),
        "case_topics": topics,
        "platforms_used": sorted({f.value["name"] for f in stated("platform")}),
        "victim_count": max(map(len, labels.values()), default=None),
        "severity_indicators": [],
        "conduct": conduct,
        "extracted_features": {
            "date_range": {"start": filed[0], "end": filed[-1]} if filed else None,
            "offense_dates": {"start": min(r["start"] for r in ranges), "end": max(r["end"] for r in ranges)} if ranges else None,
            "case_demographics": {"ages": ages, "age_range": None} if ages else None,
            "investigation_types": sorted(methods & {"cybertip", "undercover"}),
            "cybertip_reporter": {"kind": "esp" if senders else "unstated", "esps": senders, "category": None} if "cybertip" in methods else None,
            "investigative_steps": {**steps, **({"devices": devices} if devices else {})} if any(steps.values()) else None,
            "agencies_involved": sorted({f.value["name"] for f in get("agency")}),
            "legal_context": {"statutes": statutes, "federal_districts": districts, "operations": []},
            "prosecution_outcome": {
                # A superseding indictment repeats the counts of the first, so filings are not added up.
                "charges": [
                    {"count": max(len(numbers - {None}) for numbers in filings.values()) or None, "charge": label}  # a judgment often gives no number
                    for label, filings in sorted(counts.items())
                ],
                "booking_status": status,
                "sentences": sentences,
            } if status else None,
            "wording": _wording(record),
            "extraction_version": READER_VERSION,
        },
    }


def states(case: Dict[str, Any]) -> List[str]:
    """The state each federal district of a stored case lies in."""
    legal = (case.get("extracted_features") or {}).get("legal_context") or {}
    return sorted({name if name == "District of Columbia" else name.partition("District of ")[2] for name in legal.get("federal_districts") or ()} - {""})


def _wording(record: Dict[str, Any]) -> Dict[str, Dict[str, int]]:
    """What the filings call the material, counted here because their text is not kept."""
    said: Dict[str, Dict[str, int]] = {}
    for filing in record["filings"]:
        for name, times in wording("\n".join(page["text"] for page in filing["pages"])).items():
            total = said.setdefault(name, {"filings": 0, "mentions": 0})
            total["filings"] += 1
            total["mentions"] += times
    return said


def _topics_of(statute: str) -> Tuple[str, ...]:
    title, _, rest = statute.partition(" U.S.C. ")
    section = re.match(r"\d+[A-Z]?", rest)
    known = offense(title, section[0], rest[section.end():]) if section else None
    return known[1] if known else ()
