"""The court cases on /lifecycle: the stages each went through, and the offenses charged with their dates.

Read by rules from the stored filings (``caselinker.processing.court.sequence``), the same order the case graphs
state. It is coarser than the AfH release beside it: an offense as charged is not an act a coder read, and a
stage is only as complete as the filings we hold. No names, no quotes, and nothing about who was harmed.

A dated offense on a named platform also carries what that platform offered then (level A of
``affordances``, the public capability registry). That is availability, never use.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from caselinker.processing.court.sequence import STAGES, offenses, stages
from caselinker.processing.terms import csam
from state_machines.trajectories.affordances import Registry, _period_bound, load


def _offered(platforms: Iterable[str], start: Optional[str], end: Optional[str], registry: Registry) -> List[Dict[str, str]]:
    span = [(_period_bound(start, False), _period_bound(end, True))] if start and end else []
    out = []
    for name in platforms:
        for affordance, entry in sorted(((registry.platform(name) or {}).get("capabilities") or {}).items()):
            available = registry.availability(entry, span)
            if available != "unsupported":
                out.append({"platform": name, "affordance": affordance, "availability": available})
    return out


def _grouped(charged: List[Dict[str, Any]], registry: Registry) -> List[Dict[str, Any]]:
    """Counts that charge the same offense over the same days on the same platforms, as one, in order of date."""
    groups: Dict[tuple, Dict[str, Any]] = {}
    for count in charged:
        key = (count["offense"], count["start"], count["end"], tuple(count["platforms"]))
        group = groups.setdefault(key, {**{k: v for k, v in count.items() if k not in ("count", "page", "statute")}, "offense": csam(count["offense"]), "counts": [], "pages": [], "statutes": []})
        for name, value in (("counts", count["count"]), ("pages", count["page"]), ("statutes", count["statute"])):
            if value not in group[name]:
                group[name].append(value)
    for group in groups.values():
        group["offered"] = _offered(group["platforms"], group["start"], group["end"], registry)
    return sorted(groups.values(), key=lambda g: (g["start"] is None, g["start"] or "", g["end"] or "", g["counts"]))


def _step(before: str, after: str, days: List[Optional[int]]) -> Dict[str, Any]:
    known = [d for d in days if d is not None]
    return {"from": before, "to": after, "cases": len(days), "dated": len(known), "median_days": statistics.median_low(known) if known else None}


def build_payload(cases: Iterable[Dict[str, Any]], registry: Optional[Registry] = None) -> Dict[str, Any]:
    """``cases``: ``storage.get_document_sequences()``."""
    registry = registry or Registry(load())
    rows, days = [], defaultdict(list)
    for case in cases:
        reached, (filing_id, charged) = stages(case), offenses(case)
        if not reached and not charged:
            continue
        kinds = {f["filing_id"]: f["doc_type"] for f in case["filings"]}
        for before, after in zip(reached, reached[1:]):
            if after["follows"]:
                both = before["entered"] and after["entered"]
                days[(before["stage"], after["stage"])].append((date.fromisoformat(after["entered"]) - date.fromisoformat(before["entered"])).days if both else None)
        rows.append({
            "case_id": case["id"], "releases": case["linked_case_ids"],
            "stages": [{**s, "filings": [kinds[f] for f in s["filings"]]} for s in reached],
            "offenses": _grouped(charged, registry), "charged_in": kinds.get(filing_id),
        })
    dated = lambda row: len({(o["start"], o["end"]) for o in row["offenses"] if o["start"]})
    rows.sort(key=lambda row: (-min(dated(row), 6) - len(row["stages"]), row["case_id"]))
    return {
        "cases": rows,
        "summary": {
            "cases": len(rows),
            "dated_offenses": sum(dated(row) > 0 for row in rows),
            "several_dated_offenses": sum(dated(row) > 1 for row in rows),
            "several_stages": sum(len(row["stages"]) > 1 for row in rows),
            "stages": {name: sum(name == s["stage"] for row in rows for s in row["stages"]) for name, _ in STAGES},
            "steps": [_step(*pair, found) for pair, found in sorted(days.items())],
        },
    }
