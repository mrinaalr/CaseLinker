"""Tables for cases read from filings, shared by SQLite and Postgres.

A row in ``cases`` is one press release and stays that way. A court case has its own row here, with its
filings, every fact read from them, and the press cases about the same prosecution:

    document_cases        one per court case, in the shape of a row in ``cases``
    document_filings      its filings: type, docket entry, date, pages. No text.
    document_facts        each value with its filing, page, standing and a short masked snippet
    document_case_links   court case <-> press case, and how the pair was found

``document_kind`` says which reader made the row, so another kind of document needs no new table.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from caselinker.processing.terms import WORDINGS, wording
from caselinker.storage.case_storage_utils import merge_extracted_feature_fields

TABLES = ("document_cases", "document_filings", "document_facts", "document_case_links")
_LISTS = ("platforms_used", "severity_indicators", "case_topics", "conduct")
_PAGE = 1000

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS document_cases (
        id TEXT PRIMARY KEY,
        document_kind TEXT NOT NULL,
        source TEXT NOT NULL,
        date_start TEXT,
        date_end TEXT,
        victim_count INTEGER,
        platforms_used TEXT,
        severity_indicators TEXT,
        case_topics TEXT,
        conduct TEXT,
        extracted_features TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS document_filings (
        case_id TEXT NOT NULL REFERENCES document_cases(id),
        position INTEGER NOT NULL,
        filing_id TEXT NOT NULL,
        doc_type TEXT NOT NULL,
        type_from TEXT,
        docket_entry TEXT,
        filed TEXT,
        first_page INTEGER,
        last_page INTEGER,
        scanned_pages INTEGER,
        file_sha256 TEXT,
        PRIMARY KEY (case_id, filing_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS document_facts (
        case_id TEXT NOT NULL REFERENCES document_cases(id),
        position INTEGER NOT NULL,
        filing_id TEXT NOT NULL,
        field TEXT NOT NULL,
        value TEXT NOT NULL,
        standing TEXT NOT NULL,
        count_number INTEGER,
        page INTEGER NOT NULL,
        span_start INTEGER NOT NULL,
        span_end INTEGER NOT NULL,
        snippet TEXT NOT NULL,
        PRIMARY KEY (case_id, position)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_document_filings_file ON document_filings(file_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_document_facts_field ON document_facts(field)",
    """
    CREATE TABLE IF NOT EXISTS document_case_links (
        case_id TEXT NOT NULL REFERENCES document_cases(id),
        press_case_id TEXT NOT NULL,
        method TEXT NOT NULL,
        PRIMARY KEY (case_id, press_case_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_document_case_links_press ON document_case_links(press_case_id)",
)


def apply_document_schema(cursor: Any) -> None:
    for statement in _SCHEMA:
        cursor.execute(statement)


def _sql(dialect: str, statement: str) -> str:
    return statement if dialect == "sqlite" else statement.replace("?", "%s")


def count_release_wording(cursor: Any, dialect: str) -> Dict[str, Any]:
    """What press releases call child sexual abuse material (processing/terms.py), read from their stored text."""
    documents, said = 0, {name: {"documents": 0, "mentions": 0} for name in WORDINGS}
    for _, _, _, text in iter_releases(cursor, dialect):
        documents += 1
        for name, times in wording(text).items():
            said[name]["documents"] += 1
            said[name]["mentions"] += times
    return {"documents": documents, "wording": said}


def count_filing_wording(cursor: Any) -> Dict[str, Any]:
    """The same for court filings, counted when each was read because their text is not stored."""
    said = {name: {"documents": 0, "mentions": 0} for name in WORDINGS}
    cursor.execute("SELECT extracted_features FROM document_cases")
    for row in _rows(cursor):
        for name, times in (json.loads(row["extracted_features"] or "{}").get("wording") or {}).items():
            said[name]["documents"] += times["filings"]
            said[name]["mentions"] += times["mentions"]
    cursor.execute("SELECT COUNT(*) AS n FROM document_filings")
    return {"documents": _rows(cursor)[0]["n"], "wording": said}


def _rows(cursor: Any) -> List[Dict[str, Any]]:
    columns = [d[0] for d in cursor.description]
    return [dict(row) if isinstance(row, dict) else dict(zip(columns, row)) for row in cursor.fetchall()]


def iter_releases(cursor: Any, dialect: str) -> Iterator[Tuple[str, str, Dict[str, Any], str]]:
    """Every press case with its text, a page at a time. The text is compared and dropped."""
    last = ""
    while True:
        cursor.execute(
            _sql(dialect, "SELECT id, source_url, extracted_features, raw_data FROM cases WHERE id > ? ORDER BY id LIMIT ?"), (last, _PAGE)
        )
        rows = _rows(cursor)
        for row in rows:
            features, raw = json.loads(row["extracted_features"] or "{}"), json.loads(row["raw_data"] or "{}")
            yield row["id"], row["source_url"] or "", features, (raw or {}).get("case_text") or ""
        if len(rows) < _PAGE:
            return
        last = rows[-1]["id"]


def _stored_id(cursor: Any, dialect: str, case: Dict[str, Any]) -> Optional[str]:
    """The id to store a case under, or None when the run left out filings the stored case has.

    A case keeps the id it was first given, found by its files. A run with only some of its files would
    otherwise replace the whole case with a smaller one, or store it twice.
    """
    files = {filing.get("file_sha256") for filing in case.get("filings") or ()} - {None}
    marks = ", ".join("?" * len(files)) or "NULL"
    cursor.execute(
        _sql(dialect, f"SELECT DISTINCT case_id FROM document_filings WHERE case_id = ? OR file_sha256 IN ({marks})"), (case["id"], *sorted(files))
    )
    held = [row["case_id"] for row in _rows(cursor)]
    if not held:
        return case["id"]
    cursor.execute(_sql(dialect, "SELECT file_sha256 FROM document_filings WHERE case_id = ?"), (held[0],))
    missing = {row["file_sha256"] for row in _rows(cursor)} - files - {None}
    if len(held) > 1 or missing:
        print(f"⚠️  {held[0]} not stored: this run left out {len(missing) or 'some'} of its files. Ingest all files of a court case together.")
        return None
    return held[0]


def write_document_cases(cursor: Any, cases: Sequence[Dict[str, Any]], dialect: str = "sqlite", left_out: Optional[List[str]] = None) -> int:
    """Store court cases and link them. Storing a case again replaces what its last reading said.

    A court case is kept next to its press release, so one that no stored release is about is left out, and its
    id goes into ``left_out`` when that is given.
    ``KEEP_UNLINKED_CASES=1`` stores it anyway, for a database of court cases alone.
    """
    from caselinker.linkage.court_links import links_for
    from caselinker.processing.document_kinds import needs_release

    now = datetime.now(timezone.utc).isoformat()
    ids = [_stored_id(cursor, dialect, case) for case in cases]
    cases = [{**case, "id": case_id} for case, case_id in zip(cases, ids) if case_id]
    links = links_for(cases, iter_releases(cursor, dialect))
    linked = {case_id for case_id, _, _ in links}
    alone = [] if os.getenv("KEEP_UNLINKED_CASES") == "1" else sorted(c["id"] for c in cases if c["id"] not in linked and needs_release(c))
    if alone:
        print(f"✓ left out {len(alone)} court case(s) that no stored press release is about: {', '.join(alone)}. KEEP_UNLINKED_CASES=1 stores them.")
        cases = [case for case in cases if case["id"] not in alone]
        if left_out is not None:
            left_out.extend(alone)
    for case in cases:
        case_id = case["id"]
        features = case.get("extracted_features") or {}
        dates = features.get("date_range") or {}
        cursor.execute(_sql(dialect, "SELECT created_at FROM document_cases WHERE id = ?"), (case_id,))
        before = _rows(cursor)
        for table in reversed(TABLES):
            column = "id" if table == "document_cases" else "case_id"
            cursor.execute(_sql(dialect, f"DELETE FROM {table} WHERE {column} = ?"), (case_id,))
        cursor.execute(
            _sql(dialect, f"INSERT INTO document_cases VALUES ({', '.join('?' * 13)})"),
            (
                case_id, case["document_kind"], case["source"], dates.get("start"), dates.get("end"), case.get("victim_count"),
                *(json.dumps(case.get(name) or []) for name in _LISTS), json.dumps(features), before[0]["created_at"] if before else now, now,
            ),
        )
        for position, filing in enumerate(case.get("filings") or ()):
            entry = filing.get("docket_entry")
            cursor.execute(
                _sql(dialect, f"INSERT INTO document_filings VALUES ({', '.join('?' * 11)})"),
                (
                    case_id, position, filing["filing_id"], filing["doc_type"], filing.get("type_from"), None if entry is None else str(entry),
                    filing.get("filed"),
                    filing.get("first_page"), filing.get("last_page"), filing.get("scanned_pages"),
                    filing.get("file_sha256"),
                ),
            )
        cursor.executemany(
            _sql(dialect, f"INSERT INTO document_facts VALUES ({', '.join('?' * 11)})"),
            [
                (
                    case_id, position, fact["filing_id"], fact["field"], json.dumps(fact["value"], sort_keys=True), fact["standing"], fact.get("count"),
                    fact["page"], fact["start"], fact["end"], fact["snippet"],
                )
                for position, fact in enumerate(case.get("facts") or ())
            ],
        )
    if links:
        cursor.executemany(_sql(dialect, "INSERT INTO document_case_links VALUES (?, ?, ?)"), links)
    return len(cases)


def read_document_cases(cursor: Any, dialect: str = "sqlite", ids: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """Court cases in the shape ``get_all_cases`` gives press cases, each with ``linked_case_ids``."""
    where = "" if ids is None else f" WHERE id IN ({', '.join('?' * len(ids)) or 'NULL'})"
    from caselinker.processing.pattern.pattern_processing import victim_age_span

    cursor.execute(_sql(dialect, f"SELECT * FROM document_cases{where} ORDER BY id"), tuple(ids or ()))
    cases = _rows(cursor)
    linked: Dict[str, List[Dict[str, str]]] = {}
    for link in read_links(cursor):
        linked.setdefault(link["case_id"], []).append({"case_id": link["press_case_id"], "method": link["method"]})
    for case in cases:
        for name in (*_LISTS, "extracted_features"):
            case[name] = json.loads(case[name] or "[]")
        merge_extracted_feature_fields(case)
        # The same keys and types the press loaders give, so a caller need not know which table a case came from.
        outcome = case.get("prosecution_outcome") or {}
        case["prosecution_outcome"] = {
            "case_id": case["id"], "status": outcome.get("booking_status"),
            "charges": json.dumps(outcome.get("charges") or []), "sentences": json.dumps(outcome.get("sentences") or []),
        } if outcome else {}
        ages = victim_age_span(case.get("case_demographics"))
        case["victim_demographics"] = [{"case_id": case["id"], "age_range": json.dumps(ages), "region": None, "anonymized_id": None}] if ages else []
        case["perpetrator_demographics"] = []
        case.update(perpetrator_count=None, source_url=None, tags=[], notes=None)
        case.setdefault("relationship_to_victim", "unknown")
        if case["date_start"] or case["date_end"]:
            case["date_range"] = {"start": case["date_start"], "end": case["date_end"]}
        case["offense_dates"] = case["extracted_features"].get("offense_dates")
        case["linked_cases"] = linked.get(case["id"], [])
    return cases


def read_judged_terms(cursor: Any, dialect: str = "sqlite") -> Dict[str, List[Any]]:
    """Every prison term a court imposed, for each court case: what its judgment says, not a plea or a statute."""
    cursor.execute(_sql(dialect, "SELECT DISTINCT case_id, value FROM document_facts WHERE field = ? AND standing = ?"), ("prison_term", "JUDICIAL_FINDING"))
    terms: Dict[str, List[Any]] = {}
    for row in _rows(cursor):
        terms.setdefault(row["case_id"], []).append(json.loads(row["value"]))
    return terms


def count_values(cursor: Any) -> int:
    """How many values were read from filings, each counted once for a case however many filings repeat it.

    Conduct is left out: it is kept as evidence, and too many of its values are wrong to count them as extracted.
    """
    cursor.execute("SELECT COUNT(*) AS n FROM (SELECT DISTINCT case_id, field, value FROM document_facts WHERE field <> 'conduct') AS kept")
    return int(_rows(cursor)[0]["n"])


def read_document_case(cursor: Any, case_id: str, dialect: str = "sqlite") -> Optional[Dict[str, Any]]:
    """One court case with its filings and facts: what the audit view shows."""
    found = read_document_cases(cursor, dialect, [case_id])
    if not found:
        return None
    case = found[0]
    # A single press case comes with its outcome as stored, so this one does too.
    case["prosecution_outcomes"] = [case["prosecution_outcome"]] if case["prosecution_outcome"] else []
    case["prosecution_outcome"] = case["extracted_features"].get("prosecution_outcome") or {}
    cursor.execute(_sql(dialect, "SELECT * FROM document_filings WHERE case_id = ? ORDER BY position"), (case_id,))
    case["filings"] = [{k: v for k, v in row.items() if k not in ("case_id", "position")} for row in _rows(cursor)]
    cursor.execute(_sql(dialect, "SELECT * FROM document_facts WHERE case_id = ? ORDER BY position"), (case_id,))
    case["facts"] = [
        {**{k: v for k, v in row.items() if k not in ("case_id", "position", "span_start", "span_end")}, "value": json.loads(row["value"])}
        for row in _rows(cursor)
    ]
    return case


def read_document_sequences(cursor: Any) -> List[Dict[str, Any]]:
    """The filings of every court case and its charges, their dates and platforms: what ``court.sequence`` puts in order.

    Snippets are not read, so none can reach a page built from this.
    """
    linked: Dict[str, List[str]] = {}
    for link in read_links(cursor):
        linked.setdefault(link["case_id"], []).append(link["press_case_id"])
    cursor.execute("SELECT id FROM document_cases ORDER BY id")
    cases = {row["id"]: {"id": row["id"], "linked_case_ids": linked.get(row["id"], []), "filings": [], "facts": []} for row in _rows(cursor)}
    cursor.execute("SELECT case_id, filing_id, doc_type, filed FROM document_filings ORDER BY case_id, position")
    for row in _rows(cursor):
        cases[row.pop("case_id")]["filings"].append(row)
    cursor.execute(
        "SELECT case_id, field, value, count_number, filing_id, page FROM document_facts "
        "WHERE field IN ('charge', 'offense_date', 'platform') ORDER BY case_id, position"
    )
    for row in _rows(cursor):
        cases[row.pop("case_id")]["facts"].append({**row, "value": json.loads(row["value"])})
    return list(cases.values())


def read_links(cursor: Any) -> List[Dict[str, str]]:
    cursor.execute(
        "SELECT case_id, press_case_id, method FROM document_case_links WHERE press_case_id IN (SELECT id FROM cases) ORDER BY case_id, press_case_id"
    )
    return _rows(cursor)


def read_press_links(cursor: Any, press_case_id: str, dialect: str = "sqlite") -> List[Dict[str, str]]:
    """The court cases about one press case."""
    try:
        cursor.execute(_sql(dialect, "SELECT case_id, method FROM document_case_links WHERE press_case_id = ? ORDER BY case_id"), (press_case_id,))
    except sqlite3.OperationalError:  # a file opened read-only that predates these tables
        return []
    return _rows(cursor)
