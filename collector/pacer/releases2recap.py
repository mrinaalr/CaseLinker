#!/usr/bin/env python3
"""Find the court cases behind our press releases, and save the filings RECAP holds for free.

Searching for one release at a time costs a request each. This goes the other way: it lists federal
criminal dockets whose free filings are about child exploitation, 20 to a request, and keeps those whose
defendant is named in a release from the same district. Up to three filings come with each docket in the
same answer. ``--complete`` then asks for the rest, one request per 20 filings.

    python collector/pacer/releases2recap.py --out local/recap --cases 400
    python collector/pacer/releases2recap.py --out local/recap --complete

Nothing is bought. The requests stay inside the account's own limits (recap_limits.py). Stop it at any time:
the next run goes on where it ended. Court files are never committed, so keep ``--out`` in an ignored folder.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from caselinker.collector.pacer.cases2records import CourtListenerClient, _load_dotenv, save_filings, save_free_filings
from caselinker.collector.pacer.recap_limits import RecapLimitReached
from caselinker.linkage.court_links import case_year, docket_keys, press_keys, too_old
from caselinker.linkage.districts import district_from_court_id, resolve_district
from caselinker.linkage.engine import extract_dockets
from caselinker.storage.document_store import iter_releases

SUBJECT = '("child pornography" OR "sexual exploitation of a minor" OR "coercion and enticement" OR "child sexual abuse material")'
STATE = "releases2recap.json"
MAX_PAGES = 150  # longer files are trial transcripts and exhibits


def release_index(releases: Iterable[Tuple[str, str, Dict[str, Any], str]]) -> Dict[str, Dict[str, Any]]:
    """Match key -> the releases that name a person, or print a case number, in that district, each with its date."""
    index: Dict[str, Dict[str, Any]] = {}
    for release_id, url, features, text in releases:
        stored = tuple((features.get("legal_context") or {}).get("federal_districts") or ())
        for key in press_keys(text, features.get("person_spans") or (), resolve_district(url, stored, text)):
            index.setdefault(key, {})[release_id] = (features.get("date_range") or {}).get("start")
    return index


def matches(dockets: Iterable[Dict[str, Any]], index: Dict[str, Dict[str, Any]]) -> List[Tuple[Dict[str, Any], List[str]]]:
    """The dockets that are about one of the releases, with the ids of those releases."""
    found = []
    for docket in dockets:
        keys = docket_keys(docket.get("party") or (), docket.get("docketNumber") or "", district_from_court_id(docket.get("court_id") or ""))
        year = case_year(docket.get("docketNumber") or "")
        releases = sorted({release for key in keys for release, released in index.get(key, {}).items() if not too_old(released, year)})
        if releases:
            found.append((docket, releases))
    return found


def _number(court: str, docket_number: str) -> Tuple[Any, ...]:
    """A case number without the judge's initials. CourtListener lists some cases twice, under two docket ids."""
    return court, *(extract_dockets(docket_number)[:1] or (docket_number,))


def free_files(docket: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [d for d in docket.get("recap_documents") or () if d.get("filepath_local") and (d.get("page_count") or 0) <= MAX_PAGES]


def load_state(out: Path) -> Dict[str, Any]:
    path = out / STATE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"next": None, "listed": 0, "requests": 0, "cases": {}}


def save_state(out: Path, state: Dict[str, Any]) -> None:
    draft = out / (STATE + ".part")
    draft.write_text(json.dumps(state, indent=1), encoding="utf-8")
    draft.replace(out / STATE)


def sweep(client: Any, index: Dict[str, Dict[str, Any]], out: Path, *, cases: int, filed_after: str) -> Dict[str, Any]:
    """List dockets page by page until ``cases`` are saved. The state is written after each page."""
    state = load_state(out)
    first = {"type": "r", "q": SUBJECT, "docket_number": "cr", "available_only": "on", "order_by": "score desc", "filed_after": filed_after}
    taken = {row["case_id"] for row in state["cases"].values()}
    held = {_number(row["court"], row["docket_number"]) for row in state["cases"].values()}
    while len(state["cases"]) < cases and state["next"] != "":
        page = client._request("GET", state["next"] or "search/", **({} if state["next"] else {"params": first})).json()
        for docket, releases in matches(page.get("results") or (), index):
            files, key, number = free_files(docket), str(docket["docket_id"]), _number(docket["court_id"], docket["docketNumber"])
            case_id = next((r for r in releases if r not in taken), None)
            if not files or key in state["cases"] or number in held or case_id is None or len(state["cases"]) >= cases:
                continue
            saved, errors = save_filings(client, files, case_id=case_id, out_dir=out / case_id)
            if saved:
                taken.add(case_id)
                held.add(number)
                state["cases"][key] = {
                    "case_id": case_id, "releases": releases, "court": docket["court_id"], "docket_number": docket["docketNumber"],
                    "files": len(saved), "failed": len(errors), "complete": not (docket.get("meta") or {}).get("more_docs"),
                }
        state["requests"] += 1
        if len(state["cases"]) < cases:  # else the rest of this page is still to be read
            state["listed"] += len(page.get("results") or ())
            state["next"] = page.get("next") or ""
        save_state(out, state)
        print(f"{state['requests']} requests, {state['listed']} dockets listed, {len(state['cases'])} cases saved", flush=True)
    return state


def complete(client: Any, out: Path) -> Dict[str, Any]:
    """Ask for the remaining free filings of the cases that have more."""
    state = load_state(out)
    for row in state["cases"].values():
        if row["complete"]:
            continue
        result = save_free_filings(
            client, case_id=row["case_id"], court=row["court"], docket_number=row["docket_number"], out_dir=out / row["case_id"])
        row.update(files=len(result["saved"]), failed=len(result["errors"]), complete=True)
        save_state(out, state)
        print(f"{row['case_id']}: {row['files']} filings", flush=True)
    return state


def main(argv: Any = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("CASELINKER_DB") or "caselinker.db"), help="database with the releases (default: %(default)s)")
    parser.add_argument("--out", type=Path, default=Path("local/recap"), help="folder for the PDFs, one per case (default: %(default)s)")
    parser.add_argument("--cases", type=int, default=100, help="stop when this many court cases are saved (default: %(default)s)")
    parser.add_argument("--filed-after", default="01/01/2022", help="only dockets opened after this day, MM/DD/YYYY (default: %(default)s)")
    parser.add_argument("--complete", action="store_true", help="fetch the remaining free filings of the cases found so far")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    client = CourtListenerClient(os.environ.get("COURTLISTENER_API_TOKEN", ""))
    try:
        if args.complete:
            complete(client, args.out)
        else:
            with closing(sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)) as db:
                index = release_index(iter_releases(db.cursor(), "sqlite"))
            sweep(client, index, args.out, cases=args.cases, filed_after=args.filed_after)
    except RecapLimitReached as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
