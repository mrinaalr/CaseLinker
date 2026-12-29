#!/usr/bin/env python3
"""Find the court cases behind our press releases, and save the filings RECAP holds for free.

Searching for one release at a time costs a request each. This goes the other way: it lists federal
criminal dockets whose free filings are about child exploitation, 20 to a request, and keeps those whose
defendant is named in a release from the same district. Up to three filings come with each docket in the
same answer. ``--complete`` then asks for the rest, one request per 20 filings.

    python collector/pacer/releases2recap.py --out local/recap --cases 400
    python collector/pacer/releases2recap.py --out local/recap --complete

That list starts with the dockets that match the words best, which favors a few districts and recent years. For a
sample spread over time and place, name the years. Each year is read in weeks drawn at random (``--seed``), all
years in turn, until it has its number of cases, and no district gives a year more than its share:

    python collector/pacer/releases2recap.py --years 2013-2021 --per-year 50 --per-district 3 --cases 1243

For years with few releases, ``--per-year 0`` keeps every match, and lists only the courts and months in which the
cases behind those releases were opened.

Nothing is bought. The requests stay inside the account's own limits (recap_limits.py). Stop it at any time:
the next run goes on where it ended. Court files are never committed, so keep ``--out`` in an ignored folder.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from caselinker.collector.pacer.cases2records import CourtListenerClient, _load_dotenv, save_filings, save_free_filings
from caselinker.collector.pacer.recap_limits import RecapLimitReached
from caselinker.linkage.court_links import case_year, docket_keys, press_keys, too_old
from caselinker.linkage.districts import court_id_from_district, district_from_court_id, resolve_district
from caselinker.linkage.engine import extract_dockets
from caselinker.storage.document_store import iter_releases

SUBJECT = '("child pornography" OR "sexual exploitation of a minor" OR "coercion and enticement" OR "child sexual abuse material")'
STATE = "releases2recap.json"
MAX_PAGES = 150  # longer files are trial transcripts and exhibits
# When a case is opened, seen from its release.
OPENED_BEFORE, OPENED_AFTER = timedelta(548), timedelta(31)


def _matchable(releases: Iterable[Tuple[str, str, Dict[str, Any], str]]) -> Iterator[Tuple[str, Any, str, Iterable[str]]]:
    """The releases a docket can match: id, day, district and match keys."""
    for release_id, url, features, text in releases:
        stored = tuple((features.get("legal_context") or {}).get("federal_districts") or ())
        district = resolve_district(url, stored, text)
        keys = press_keys(text, features.get("person_spans") or (), district)
        if district and keys:
            yield release_id, (features.get("date_range") or {}).get("start"), district, keys


def release_index(releases: Iterable[Tuple[str, str, Dict[str, Any], str]]) -> Dict[str, Dict[str, Any]]:
    """Match key -> the releases that name a person, or print a case number, in that district, each with its date."""
    index: Dict[str, Dict[str, Any]] = {}
    for release_id, released, _district, keys in _matchable(releases):
        for key in keys:
            index.setdefault(key, {})[release_id] = released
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


def _query(filed_after: str, order_by: str = "score desc", **more: str) -> Dict[str, str]:
    return {"type": "r", "q": SUBJECT, "docket_number": "cr", "available_only": "on", "order_by": order_by, "filed_after": filed_after, **more}


def _keep(client: Any, page: Dict[str, Any], index: Dict[str, Dict[str, Any]], out: Path, state: Dict[str, Any], wanted: Callable[[str, str], bool]) -> None:
    """Save the free filings of the dockets on a page that are about a release and still wanted."""
    taken = {row["case_id"] for row in state["cases"].values()}
    held = {_number(row["court"], row["docket_number"]) for row in state["cases"].values()}
    for docket, releases in matches(page.get("results") or (), index):
        court, docket_number = docket["court_id"], docket["docketNumber"]
        files, key, number = free_files(docket), str(docket["docket_id"]), _number(court, docket_number)
        case_id = next((r for r in releases if r not in taken), None)
        if not files or key in state["cases"] or number in held or case_id is None or not wanted(court, docket_number):
            continue
        saved, errors = save_filings(client, files, case_id=case_id, out_dir=out / case_id)
        if saved:
            taken.add(case_id)
            held.add(number)
            state["cases"][key] = {
                "case_id": case_id, "releases": releases, "court": court, "docket_number": docket_number,
                "files": len(saved), "failed": len(errors), "complete": not (docket.get("meta") or {}).get("more_docs"),
            }


def _report(state: Dict[str, Any]) -> None:
    print(f"{state['requests']} requests, {state['listed']} dockets listed, {len(state['cases'])} cases saved", flush=True)


def sweep(client: Any, index: Dict[str, Dict[str, Any]], out: Path, *, cases: int, filed_after: str) -> Dict[str, Any]:
    """List dockets page by page until ``cases`` are saved. The state is written after each page."""
    state = load_state(out)
    while len(state["cases"]) < cases and state["next"] != "":
        page = client._request("GET", state["next"] or "search/", **({} if state["next"] else {"params": _query(filed_after)})).json()
        _keep(client, page, index, out, state, lambda _court, _docket_number: len(state["cases"]) < cases)
        state["requests"] += 1
        if len(state["cases"]) < cases:  # else the rest of this page is still to be read
            state["listed"] += len(page.get("results") or ())
            state["next"] = page.get("next") or ""
        save_state(out, state)
        _report(state)
    return state


def weeks(year: int, seed: int) -> List[List[str]]:
    """The weeks of a year as first and last day, in an order drawn from the seed."""
    first, last = date(year, 1, 1), date(year, 12, 31)
    spans = [(day, min(day + timedelta(6), last)) for day in (first + timedelta(7 * n) for n in range((last - first).days // 7 + 1))]
    random.Random(f"{seed} {year}").shuffle(spans)
    return [[f"{day:%m/%d/%Y}" for day in span] for span in spans]


def court_windows(releases: Iterable[Tuple[str, str, Dict[str, Any], str]], years: Sequence[int]) -> Dict[str, List[List[str]]]:
    """For each year, where and when the cases behind its releases were opened, as first day, last day and court.

    Releases of one court whose days overlap share a window, under the year of the first.
    """
    days: Dict[str, List[date]] = {}
    for _id, released, district, _keys in _matchable(releases):
        if released and int(str(released)[:4]) in years:
            days.setdefault(district, []).append(date.fromisoformat(str(released)[:10]))
    plan: Dict[str, List[List[str]]] = {str(year): [] for year in years}
    for district, released_on in sorted(days.items()):
        spans: List[List[date]] = []
        for day in sorted(released_on):
            if spans and day - OPENED_BEFORE <= spans[-1][1]:
                spans[-1][1] = day + OPENED_AFTER
            else:
                spans.append([day - OPENED_BEFORE, day + OPENED_AFTER, day])
        for first, last, day in spans:
            plan[str(day.year)].append([f"{first:%m/%d/%Y}", f"{last:%m/%d/%Y}", str(court_id_from_district(district))])
    return plan


def spread(client: Any, index: Dict[str, Dict[str, Any]], out: Path, *, years: Sequence[int], per_year: int, per_district: int, cases: int, seed: int, windows: Optional[Dict[str, List[List[str]]]] = None) -> Dict[str, Any]:
    """Read one page of each year in turn, until the year has ``per_year`` cases or no pages.

    A year is read in ``windows``, or in its weeks. Each is opened once before a second page of any is read. A year is the one in the case
    number, so cases that are already saved count toward it. The pages still to read are in the state.
    """
    state = load_state(out)
    plan = state.setdefault("years", {})
    for year in years:
        plan.setdefault(str(year), weeks(year, seed) if windows is None else windows[str(year)])

    def saved(court: str = "", year: int = 0) -> int:
        return sum((not court or row["court"] == court) and case_year(row["docket_number"]) == year for row in state["cases"].values())

    def full(year: int) -> bool:
        return bool(per_year) and saved(year=year) >= per_year

    def wanted(court: str, docket_number: str) -> bool:
        year = case_year(docket_number) or 0
        return len(state["cases"]) < cases and year in years and not full(year) and not (per_district and saved(court, year) >= per_district)

    while len(state["cases"]) < cases:
        reading = [year for year in years if plan[str(year)] and not full(year)]
        if not reading:
            break
        for year in reading:
            if len(state["cases"]) >= cases:
                break
            window = plan[str(year)][0]
            if isinstance(window, str):
                page = client._request("GET", window).json()
            else:
                more = dict(zip(("filed_before", "court"), window[1:]))
                page = client._request("GET", "search/", params=_query(window[0], "dateFiled asc", **more)).json()
            _keep(client, page, index, out, state, wanted)
            state["requests"] += 1
            if len(state["cases"]) < cases:  # else the rest of this page is still to be read
                state["listed"] += len(page.get("results") or ())
                plan[str(year)] = plan[str(year)][1:] + ([page["next"]] if page.get("next") else [])
            save_state(out, state)
            _report(state)
    held = Counter(case_year(row["docket_number"]) for row in state["cases"].values())
    for year in years:
        print(f"{year}: {held[year]} cases" + ("" if full(year) or not per_year else f" of {per_year}, " + ("more to read" if plan[str(year)] else "nothing left")), flush=True)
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


def _years(text: str) -> List[int]:
    first, _, last = text.partition("-")
    years = list(range(int(first), int(last or first) + 1))
    if not years or years[0] < 2000:
        raise argparse.ArgumentTypeError("give the first and the last year, such as 2013-2021")
    return years


def main(argv: Any = None) -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("CASELINKER_DB") or "caselinker.db"), help="database with the releases (default: %(default)s)")
    parser.add_argument("--out", type=Path, default=Path("local/recap"), help="folder for the PDFs, one per case (default: %(default)s)")
    parser.add_argument("--cases", type=int, default=100, help="stop when this many court cases are saved (default: %(default)s)")
    parser.add_argument("--filed-after", default="01/01/2022", help="only dockets opened after this day, MM/DD/YYYY (default: %(default)s)")
    parser.add_argument("--years", type=_years, help="spread the cases over these years, such as 2013-2021")
    parser.add_argument("--per-year", type=int, default=50, help="with --years: cases for each year, 0 for every match near the releases of these years (default: %(default)s)")
    parser.add_argument("--per-district", type=int, default=0, help="with --years: most cases from one district in a year, 0 for no limit (default: %(default)s)")
    parser.add_argument("--seed", type=int, default=0, help="with --years: draws the weeks (default: %(default)s)")
    parser.add_argument("--complete", action="store_true", help="fetch the remaining free filings of the cases found so far")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    client = CourtListenerClient(os.environ.get("COURTLISTENER_API_TOKEN", ""))
    try:
        if args.complete:
            complete(client, args.out)
        else:
            with closing(sqlite3.connect(f"file:{args.db.resolve()}?mode=ro", uri=True)) as db:
                releases = list(iter_releases(db.cursor(), "sqlite"))
            index = release_index(releases)
            if args.years:
                windows = None if args.per_year else court_windows(releases, args.years)
                spread(client, index, args.out, years=args.years, per_year=args.per_year, per_district=args.per_district, cases=args.cases, seed=args.seed, windows=windows)
            else:
                sweep(client, index, args.out, cases=args.cases, filed_after=args.filed_after)
    except RecapLimitReached as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
