"""What a court case's filings put in order: its legal stages, and the offenses charged with their dates.

The graph and the State machines page both read this, so they show the same thing. It takes offenses, dates,
platforms and filings, and nothing about a person.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

# The stages a filing documents, in the order the law sets. A case shows the ones its filings show.
STAGES = (
    ("charged", ("complaint", "information", "superseding_information")),
    ("indicted", ("indictment", "superseding_indictment")),
    ("pleaded_guilty", ("plea_agreement", "plea_transcript")),
    ("sentenced", ("judgment", "amended_judgment")),
)
# Of several charging documents, the last one says what the case is about.
_LATEST = ("complaint", "indictment", "superseding_indictment", "information", "superseding_information")


def stages(case: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The stages the filings document, each with the day its first filing was entered.

    ``follows`` says the step from the stage before may be stated: with several defendants one can be sentenced
    before another pleads, and no step is stated against the dates.
    """
    found: List[Dict[str, Any]] = []
    for name, kinds in STAGES:
        filings = [f for f in case.get("filings") or () if f["doc_type"] in kinds]
        if filings:
            found.append({"stage": name, "entered": min((f["filed"] for f in filings if f.get("filed")), default=None), "filings": [f["filing_id"] for f in filings]})
    if len(found) > 1 and (found[0]["stage"], found[1]["stage"]) == ("charged", "indicted") and (found[0]["entered"] or "") > (found[1]["entered"] or "") > "":
        found[:2] = found[1::-1]  # an information that came after the indictment
    for at, stage in enumerate(found):
        stage["follows"] = at > 0 and not (stage["entered"] and (found[at - 1]["entered"] or "") > stage["entered"])
    return found


def offenses(case: Dict[str, Any]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """The numbered counts of the last charging document: offense, statute, platforms, and when it is said to have happened.

    What is charged is alleged. Returns the filing too.
    """
    facts = case.get("facts") or ()
    counted = {fact["filing_id"] for fact in facts if fact["field"] == "charge" and fact.get("count_number")}
    charging = [f for f in case.get("filings") or () if f["filing_id"] in counted and f["doc_type"] in _LATEST]
    if not charging:
        return None, []
    filing_id = max(charging, key=lambda f: (f.get("filed") or "", _LATEST.index(f["doc_type"])))["filing_id"]
    counts: Dict[int, Dict[str, List[Dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for fact in facts:
        if fact["filing_id"] == filing_id and fact.get("count_number"):
            counts[fact["count_number"]][fact["field"]].append(fact)
    out = []
    for number, said in sorted(counts.items()):
        if not said["charge"]:
            continue
        charge, spans = said["charge"][0], [f["value"] for f in said["offense_date"]]
        out.append({
            "count": number, "offense": charge["value"]["offense"], "statute": charge["value"]["statute"], "page": charge["page"],
            # A count with several ranges is a list of dates, and no one span.
            "start": spans[0]["start"] if len(spans) == 1 else None, "end": spans[0]["end"] if len(spans) == 1 else None,
            "platforms": sorted({f["value"]["name"] for f in said["platform"]}),
        })
    return filing_id, out
