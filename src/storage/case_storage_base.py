"""
Everything a case database does, written once for SQLite and Postgres.

``storage.CaseStorage`` (SQLite, a local copy) and ``storage_postgres.CaseStorage`` (the live site) inherit from
``CaseStorageBase``. Each adds how it opens a connection and a ``Dialect``: the little SQL the two write differently.

- Cases are kept "rawish": the ingested record in ``raw_data``, the structured fields in ``extracted_features``.
- Queries here use ``?``. ``_sql`` turns it into the placeholder of the database.
- A read or write takes its cursor from ``_reading`` or ``_writing``, which give the connection back when it is done.
"""

import json
import os
import traceback
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from caselinker.storage import document_store
from caselinker.storage.assertion_store import ( apply_assertion_schema, count_assertion_feature_values, latest_run_id, load_assertions, read_case_assertions, read_disagreements, write_case_assertions, write_resolutions, )
from caselinker.storage.case_storage_utils import ( CaseIdCollision, dumps_json_safe, hydrate_case_text_from_raw_data, merge_extracted_feature_fields, slim_extracted_features_for_storage, )
from caselinker.storage.fingerprint_store import ( apply_fingerprint_schema, backfill_fingerprints, fingerprint_rows, load_fingerprint_index, source_file_from_raw, write_case_fingerprint, )
from caselinker.storage.provenance import ( insert_extraction_run, latest_version_id_for_url, load_provenance_sidecar, new_run_id, persist_models, persist_sidecar_rows, utcnow, )


@dataclass(frozen=True)
class Dialect:
    """The SQL that SQLite and Postgres write differently."""

    name: str                 # "sqlite" or "postgres", as the assertion, fingerprint, document and provenance stores take it
    placeholder: str
    counted_key: str          # a primary key the database counts up
    detail_key: str           # the case_id column of the detail tables
    detail_reference: str     # what happens to a detail row when its case is deleted
    apply_provenance_schema: Callable[[Any], None]
    add_source_url_column: Callable[[Any], None]   # for a database that is older than the column


_CASE_COLUMNS = (
    "id", "source", "source_url", "date_start", "date_end", "victim_count", "perpetrator_count", "relationship_to_victim", "platforms_used",
    "severity_indicators", "case_topics", "tags", "notes", "raw_data", "extracted_features", "created_at", "updated_at", "document_version_id", "extraction_run_id",
)
_KEPT_WHEN_NOT_GIVEN = ("document_version_id", "extraction_run_id")
_STORE_CASE = (
    f"INSERT INTO cases ({', '.join(_CASE_COLUMNS)}) VALUES ({', '.join('?' for _ in _CASE_COLUMNS)}) ON CONFLICT (id) DO UPDATE SET "
    + ", ".join(
        f"{c} = COALESCE(EXCLUDED.{c}, cases.{c})" if c in _KEPT_WHEN_NOT_GIVEN else f"{c} = EXCLUDED.{c}"
        for c in _CASE_COLUMNS if c not in ("id", "created_at")
    )
)
_DETAIL_TABLES = ("victim_demographics", "perpetrator_demographics", "prosecution_outcomes")
_JSON_COLUMNS = ("platforms_used", "severity_indicators", "case_topics", "tags", "raw_data", "extracted_features")
_SLIM_TABLES = ("cluster_groups_slim", "technology_revolver_slim", "automated_analysis_slim")   # stored analysis, one row per corpus size


def _loads(text: str) -> Any:
    try:
        import orjson
        return orjson.loads(text)
    except ImportError:
        return json.loads(text)


def _parse_json_columns(case: Dict[str, Any]) -> None:
    for column in _JSON_COLUMNS:
        if case.get(column):
            try:
                case[column] = json.loads(case[column])
            except (json.JSONDecodeError, TypeError):
                pass   # keep the stored value


def _parsed(value: Any, kind: type) -> Any:
    """A stored JSON value as ``kind``, or an empty one."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return kind()
    return value if isinstance(value, kind) else kind()


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _age_range(low: Any, high: Any) -> str:
    return json.dumps({"min": low, "max": high})


def _slim_case_groups(case_groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Strip cases to ID strings only for fast transfer."""
    def ids(cases):
        found = (c.get("id") if isinstance(c, dict) else c for c in cases)
        return [i for i in found if i]

    return [
        {
            **{k: v for k, v in group.items() if k not in ("cases", "internal_groups")},
            "cases": ids(group.get("cases", [])),
            "internal_groups": [{"cases": ids(inner.get("cases", [])), "size": inner.get("size", 0)} for inner in group.get("internal_groups", [])],
        }
        for group in case_groups or []
    ]


class CaseStorageBase:
    """Stores processed cases and reads them back. See the module docstring."""

    dialect: Dialect

    # ── what each database adds ──────────────────────────────────────────────

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        """An open connection, given back at the end. What was not committed is rolled back."""
        raise NotImplementedError
        yield

    def _database_missing(self) -> bool:
        return False

    # ── cursors ──────────────────────────────────────────────────────────────

    def _sql(self, query: str) -> str:
        return query.replace("?", self.dialect.placeholder)

    @contextmanager
    def _reading(self) -> Iterator[Any]:
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                yield cursor
            finally:
                cursor.close()

    @contextmanager
    def _writing(self, conn: Any = None) -> Iterator[Any]:
        """A cursor in a transaction of its own, committed at the end, or in a caller's, which the caller commits."""
        if conn is not None:
            cursor = conn.cursor()
            try:
                yield cursor
            finally:
                cursor.close()
            return
        with self._connection() as own:
            cursor = own.cursor()
            try:
                yield cursor
                own.commit()
            finally:
                cursor.close()

    # ── tables ───────────────────────────────────────────────────────────────

    def init_database(self) -> None:
        """Create the tables that are missing."""
        kind = self.dialect
        with self._writing() as cursor:
            # raw_data: the ingested record, with case_text. extracted_features: structured fields only, see
            # case_storage_utils. Lists are JSON arrays. perpetrator_count is no longer filled.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS cases (
                    id TEXT PRIMARY KEY,
                    source TEXT,
                    source_url TEXT,
                    date_start TEXT,
                    date_end TEXT,
                    victim_count INTEGER,
                    perpetrator_count INTEGER,
                    relationship_to_victim TEXT,
                    platforms_used TEXT,
                    severity_indicators TEXT,
                    case_topics TEXT,
                    tags TEXT,
                    notes TEXT,
                    raw_data TEXT,
                    extracted_features TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    document_version_id TEXT,
                    extraction_run_id TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_source ON cases(source)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_date_start ON cases(date_start)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_case_topics ON cases(case_topics)")
            kind.add_source_url_column(cursor)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_cases_source_url ON cases(source_url)")
            kind.apply_provenance_schema(cursor)
            apply_assertion_schema(cursor, kind.name)
            apply_fingerprint_schema(cursor, kind.name)
            document_store.apply_document_schema(cursor)

            for table, columns in zip(_DETAIL_TABLES, (
                "age_range TEXT, region TEXT, anonymized_id TEXT",
                "age_range TEXT, region TEXT, anonymized_id TEXT, previous_conviction TEXT",
                "status TEXT, charges TEXT, sentences TEXT",
            )):
                cursor.execute(
                    f"CREATE TABLE IF NOT EXISTS {table} (case_id {kind.detail_key}, {columns}, FOREIGN KEY (case_id) REFERENCES cases(id){kind.detail_reference})"
                )

            # Legacy table kept for migrations and clear scripts. Full analysis blobs are no longer written here
            # (too large for Postgres). The cluster cache lives in cluster_groups_slim only.
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS precomputed_clusters (
                    id {kind.counted_key},
                    cluster_data TEXT,
                    case_count INTEGER,
                    computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(case_count)
                )
            """)
            for table in _SLIM_TABLES:
                cursor.execute(f"CREATE TABLE IF NOT EXISTS {table} (case_count INTEGER PRIMARY KEY, data TEXT NOT NULL)")

    # ── storing cases ────────────────────────────────────────────────────────

    def _store_case_on_cursor(self, cursor: Any, case: Dict[str, Any]) -> None:
        """
        Insert or update one case and its detail rows. Does not commit.
        Raises CaseIdCollision when another source file holds the id.
        """
        case_id = case.get("id")
        raw = case.get("raw_data")
        cursor.execute(self._sql("SELECT created_at, raw_data, document_version_id, extraction_run_id FROM cases WHERE id = ?"), (case_id,))
        existing = cursor.fetchone()
        now = datetime.now().isoformat()
        kept_version_id = kept_run_id = None
        if existing:
            created_at, stored_raw, kept_version_id, kept_run_id = existing
            updated_at = now
            new_file, stored_file = source_file_from_raw(raw), source_file_from_raw(stored_raw)
            if new_file and stored_file and new_file != stored_file:
                print(f"❌ Case ID collision for {case_id}")
                print(f"   Existing case from: {stored_file}")
                print(f"   Refused case from: {new_file}")
                raise CaseIdCollision(case_id, stored_file, new_file)
        else:
            created_at = case.get("created_at") or now
            updated_at = case.get("updated_at") or created_at
        run_id = case.get("extraction_run_id") or kept_run_id
        dates = case.get("date_range")
        if not isinstance(dates, dict):
            dates = {}

        cursor.execute(self._sql(_STORE_CASE), (
            case_id,
            case.get("source", "unknown"),
            case.get("source_url") or (raw if isinstance(raw, dict) else {}).get("source_url"),
            dates.get("start"),
            dates.get("end"),
            case.get("victim_count"),
            None,   # perpetrator_count
            case.get("relationship_to_victim"),
            json.dumps(case.get("platforms_used", [])),
            json.dumps(case.get("severity_indicators", [])),
            json.dumps(case.get("case_topics", [])),
            json.dumps(case.get("tags", [])),
            case.get("notes"),
            json.dumps(case.get("raw_data", {})),
            json.dumps(slim_extracted_features_for_storage(case)),
            created_at,
            updated_at,
            case.get("document_version_id") or kept_version_id,
            run_id,
        ))
        self._store_details(cursor, case_id, case)
        if case.get("resolutions"):
            write_case_assertions(cursor, case_id=case_id, run_id=run_id, assertions=case.get("assertions") or [],
                                  resolutions=case["resolutions"], dialect=self.dialect.name)
        write_case_fingerprint(cursor, case, self.dialect.name)

    def _store_details(self, cursor: Any, case_id: str, case: Dict[str, Any]) -> None:
        """Replace the detail rows of a case. A field the case no longer has leaves no old row behind."""
        for table in _DETAIL_TABLES:
            cursor.execute(self._sql(f"DELETE FROM {table} WHERE case_id = ?"), (case_id,))

        victims = case.get("case_demographics") or case.get("victim_demographics")
        if victims and isinstance(victims, dict):
            ages = victims.get("ages")
            stored_ages = json.dumps(victims["age_range"]) if victims.get("age_range") else _age_range(min(ages), max(ages)) if ages else None
            cursor.execute(self._sql("INSERT INTO victim_demographics (case_id, age_range, region, anonymized_id) VALUES (?, ?, ?, NULL)"),
                           (case_id, stored_ages, victims.get("region")))

        age = case.get("perpetrator_age")
        accused = case.get("perpetrator_demographics")
        if age is not None or case.get("perpetrator_registered_sex_offender", False) or accused:
            accused = accused if isinstance(accused, dict) else {}
            if age is None:
                age = accused.get("age") or None
            convicted = case.get("previous_conviction") or accused.get("previous_conviction")
            cursor.execute(
                self._sql("INSERT INTO perpetrator_demographics (case_id, age_range, region, anonymized_id, previous_conviction) VALUES (?, ?, NULL, NULL, ?)"),
                (case_id, None if age is None else _age_range(age, age), json.dumps(convicted) if convicted else None))

        outcome = case.get("prosecution_outcome")
        if outcome and isinstance(outcome, dict):
            sentences = outcome.get("sentences", [])
            if isinstance(sentences, str):
                sentences = [sentences] if sentences.strip() else []
            cursor.execute(self._sql("INSERT INTO prosecution_outcomes (case_id, status, charges, sentences) VALUES (?, ?, ?, ?)"),
                           (case_id, outcome.get("booking_status") or outcome.get("status"), json.dumps(outcome.get("charges", [])), json.dumps(_list(sentences))))

    def store_case(self, case: Dict[str, Any], *, _conn=None) -> bool:
        """
        Store one case from the processing layer. True when it is stored, False when it could not be.

        ``_conn`` keeps the write inside a caller's transaction. The caller commits.
        """
        try:
            with self._writing(_conn) as cursor:
                self._store_case_on_cursor(cursor, case)
            return True
        except CaseIdCollision:
            raise
        except Exception as e:
            print(f"Error storing case: {e}")
            traceback.print_exc()
            return False

    @staticmethod
    def _rollback(conn: Any) -> None:
        try:
            conn.rollback()
        except Exception:
            pass   # a dead connection has nothing left to take back

    def _commit_case_batch(self, conn: Any, cursor: Any, batch: List[Dict[str, Any]]) -> int:
        """Commit a batch of cases; on failure fall back to per-case commits."""
        try:
            for case in batch:
                self._store_case_on_cursor(cursor, case)
            conn.commit()
            return len(batch)
        except CaseIdCollision:
            self._rollback(conn)
            raise
        except Exception as e:
            print(f"⚠️  Batch store failed ({e}); falling back to per-case commits")
            self._rollback(conn)
        stored = 0
        for case in batch:
            try:
                self._store_case_on_cursor(cursor, case)
                conn.commit()
                stored += 1
            except CaseIdCollision:
                self._rollback(conn)
                raise
            except Exception as e:
                print(f"Error storing case: {e}")
                self._rollback(conn)
        return stored

    def _store_batch(self, batch: List[Dict[str, Any]]) -> int:
        with self._connection() as conn:
            return self._commit_case_batch(conn, conn.cursor(), batch)

    def store_cases(self, cases: List[Dict[str, Any]]) -> int:
        """
        Store many cases and return how many are stored. STORE_COMMIT_BATCH (default 100) are committed at a time:
        on the live site the round trip of a commit takes longer than the writes.
        """
        try:
            size = max(1, int(os.environ.get("STORE_COMMIT_BATCH", "100")))
        except ValueError:
            size = 100
        stored = 0
        try:
            for start in range(0, len(cases), size):
                stored += self._store_batch(cases[start:start + size])
                done = min(start + size, len(cases))
                if len(cases) > size and (done % (size * 5) == 0 or done == len(cases)):
                    print(f"  … stored {stored}/{len(cases)} cases")
        except CaseIdCollision:
            raise
        except Exception as e:
            print(f"Error storing cases: {e}")
            traceback.print_exc()
        return stored

    # ── one id for one source file ───────────────────────────────────────────

    def load_fingerprint_index(self):
        """Every stored id, and the fingerprint map. Read-only."""
        with self._reading() as cursor:
            return load_fingerprint_index(cursor, self.dialect.name)

    def fingerprint_rows(self) -> List[Dict[str, str]]:
        with self._reading() as cursor:
            return fingerprint_rows(cursor)

    def backfill_fingerprints(self) -> Dict[str, Any]:
        """Map every current id. Does not change any case id."""
        with self._writing() as cursor:
            return backfill_fingerprints(cursor, self.dialect.name)

    # ── court cases, read from filings (storage.document_store) ──────────────

    def store_document_cases(self, cases: List[Dict[str, Any]], left_out: Optional[List[str]] = None) -> int:
        """Store cases read from filings, all or none."""
        with self._writing() as cursor:
            return document_store.write_document_cases(cursor, cases, self.dialect.name, left_out)

    def _read_documents(self, read: Callable[[Any], Any], missing: Any = None) -> Any:
        with self._reading() as cursor:
            return read(cursor)

    def get_document_cases(self, ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_cases(cursor, self.dialect.name, ids), [])

    def get_document_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_case(cursor, case_id, self.dialect.name))

    def get_document_sequences(self) -> List[Dict[str, Any]]:
        return self._read_documents(document_store.read_document_sequences, [])

    def count_wording(self) -> Dict[str, Any]:
        """What releases and court filings call child sexual abuse material."""
        return {
            "press": self._read_documents(lambda cursor: document_store.count_release_wording(cursor, self.dialect.name)),
            "pacer": self._read_documents(document_store.count_filing_wording),
        }

    def get_document_links(self) -> List[Dict[str, str]]:
        return self._read_documents(document_store.read_links, [])

    def count_document_values(self) -> int:
        return self._read_documents(document_store.count_values, 0)

    # ── where a release came from, and which run read it ─────────────────────

    def persist_provenance_models(self, document, version) -> Tuple[str, str]:
        """Insert one source document + version. Idempotent for identical rows."""
        with self._writing() as cursor:
            return persist_models(cursor, document, version, dialect=self.dialect.name)

    def import_provenance_sidecar(self, sidecar_path) -> int:
        """Load a scrape sidecar into source_documents / source_document_versions."""
        rows = load_provenance_sidecar(sidecar_path)
        if rows:
            with self._writing() as cursor:
                persist_sidecar_rows(cursor, rows, dialect=self.dialect.name)
        return len(rows)

    def get_document_version_id_for_url(self, url: str) -> Optional[str]:
        """Latest version_id for a canonicalized URL, or None."""
        with self._reading() as cursor:
            return latest_version_id_for_url(cursor, url, dialect=self.dialect.name)

    def record_extraction_run(
        self,
        *,
        code_revision: str,
        started_at=None,
        source_files: Optional[List[str]] = None,
        pattern_layer_version: str = "pattern_processing",
        ner_backend: str = "stanza",
        semantic_model: str = "all-MiniLM-L6-v2",
        victim_age_gate_version: str = "v2",
        run_id: Optional[str] = None,
        **pins: Optional[str],
    ) -> str:
        """Append one slim extraction_runs row (plus 3.0 pins: spaCy/Stanza/LLM/rule set) and return run_id."""
        run_id = run_id or new_run_id()
        with self._writing() as cursor:
            insert_extraction_run(
                cursor,
                run_id=run_id,
                code_revision=code_revision,
                started_at=started_at or utcnow(),
                pattern_layer_version=pattern_layer_version,
                ner_backend=ner_backend,
                semantic_model=semantic_model,
                victim_age_gate_version=victim_age_gate_version,
                source_files=source_files or [],
                dialect=self.dialect.name,
                pins=pins,
            )
        return run_id

    def extraction_run_started_at(self, run_id: str) -> Optional[str]:
        """UTC timestamp stored on extraction_runs.started_at, or None."""
        if not run_id:
            return None
        with self._reading() as cursor:
            cursor.execute(self._sql("SELECT started_at FROM extraction_runs WHERE run_id = ?"), (run_id,))
            row = cursor.fetchone()
        return None if row is None else row[0]

    # ── assertions and resolutions (3.0) ─────────────────────────────────────

    def count_assertion_feature_values(self, excluded_roles) -> Dict[str, int]:
        """Distinct asserted values per field in each case's current run (feature count)."""
        with self._reading() as cursor:
            return count_assertion_feature_values(cursor, excluded_roles, dialect=self.dialect.name)

    def get_case_assertions(self, case_id: str, field: Optional[str] = None) -> Dict[str, Any]:
        """Per-method assertions and the latest resolutions for one case (3.0)."""
        with self._reading() as cursor:
            return read_case_assertions(cursor, case_id, field=field, dialect=self.dialect.name)

    def get_field_disagreements(
        self, field: Optional[str] = None, status: Optional[str] = None, limit: int = 50, offset: int = 0
    ) -> Dict[str, Any]:
        """Cases whose latest resolution is needs_review / disagreement / partial."""
        with self._reading() as cursor:
            return read_disagreements(cursor, field=field, status=status, limit=limit, offset=offset, dialect=self.dialect.name)

    def load_case_assertions(self, case_id: str) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """(current run_id, assertions) as resolution inputs."""
        with self._reading() as cursor:
            run_id = latest_run_id(cursor, case_id, self.dialect.name)
            return run_id, load_assertions(cursor, case_id, run_id=run_id, dialect=self.dialect.name)

    def append_resolutions(
        self,
        case_id: str,
        run_id: str,
        resolutions: Dict[str, Dict[str, Any]],
        new_assertions: Optional[List[Dict[str, Any]]] = None,
        *,
        _conn=None,
    ) -> None:
        """Append re-resolution rows (and any new human assertions); never edits existing rows.

        ``_conn`` keeps the write inside a caller's transaction. The caller commits.
        """
        with self._writing(_conn) as cursor:
            if new_assertions:
                write_case_assertions(cursor, case_id=case_id, run_id=run_id, assertions=new_assertions,
                                      resolutions=resolutions, dialect=self.dialect.name)
            else:
                write_resolutions(cursor, case_id=case_id, run_id=run_id, resolutions=resolutions, dialect=self.dialect.name)

    def apply_reresolve_batch(self, items: List[Dict[str, Any]]) -> int:
        """Write re-resolution rows for many cases in one transaction.

        Each item has case_id, run_id, resolutions, and optionally new_assertions and case.
        The case dict is the legacy re-derive and must not itself carry resolutions.
        """
        with self._connection() as conn:
            for item in items:
                self.append_resolutions(item["case_id"], item["run_id"], item["resolutions"], item.get("new_assertions"), _conn=conn)
                if item.get("case") is not None and not self.store_case(item["case"], _conn=conn):
                    raise RuntimeError(f"store_case failed for {item['case_id']}")
            conn.commit()
        return len(items)

    # ── reading cases ────────────────────────────────────────────────────────

    def _read_details(self, cursor: Any, case_ids: Sequence[str]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """The detail rows of these cases: table, then case id."""
        marks = ", ".join("?" for _ in case_ids)
        details: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for table in _DETAIL_TABLES:
            cursor.execute(self._sql(f"SELECT * FROM {table} WHERE case_id IN ({marks})"), list(case_ids))
            details[table] = {}
            for row in document_store._rows(cursor):
                details[table].setdefault(row["case_id"], []).append(row)
        return details

    def _load_cases(self, include_raw_data: bool, which: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        """The cases that ``which`` (WHERE, ORDER BY, LIMIT) selects, with their detail rows: three queries more, not three per case."""
        raw = "raw_data" if include_raw_data else "'' AS raw_data"   # 10 to 50 KB per case
        with self._reading() as cursor:
            cursor.execute(self._sql(f"""
                SELECT id, source, date_start, date_end, victim_count, perpetrator_count, source_url, relationship_to_victim, platforms_used,
                       severity_indicators, case_topics, tags, notes, {raw}, extracted_features, created_at, updated_at
                FROM cases {which}
            """), list(params))
            cases = document_store._rows(cursor)
            if not cases:
                return []
            details = self._read_details(cursor, [case["id"] for case in cases])
        for case in cases:
            _parse_json_columns(case)
            merge_extracted_feature_fields(case)
            if include_raw_data:
                hydrate_case_text_from_raw_data(case)
            else:
                case.pop("raw_data", None)
                case.pop("case_text", None)
            if case.get("date_start") or case.get("date_end"):
                case["date_range"] = {"start": case.get("date_start"), "end": case.get("date_end")}
            victims, accused, outcomes = (details[table].get(case["id"], []) for table in _DETAIL_TABLES)
            case["victim_demographics"], case["perpetrator_demographics"] = victims, accused
            case["prosecution_outcome"] = outcomes[0] if outcomes else {}
        return cases

    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        """One case by id, press or court. None when there is none."""
        try:
            with self._reading() as cursor:
                cursor.execute(self._sql("SELECT * FROM cases WHERE id = ?"), (case_id,))
                case = next(iter(document_store._rows(cursor)), None)
                if case is not None:
                    details = self._read_details(cursor, [case_id])
                    linked = document_store.read_press_links(cursor, case_id, self.dialect.name)
            if case is None:
                return self.get_document_case(case_id)

            _parse_json_columns(case)
            if not case.get("source_url") and isinstance(case.get("raw_data"), dict):
                url = case["raw_data"].get("source_url")
                if isinstance(url, str) and url.strip():
                    case["source_url"] = url.strip()
            for table in _DETAIL_TABLES:
                case[table] = details[table].get(case_id, [])
            case["date_range"] = {"start": case.get("date_start"), "end": case.get("date_end")}   # the page expects it, also without dates
            merge_extracted_feature_fields(case)
            if not case.get("prosecution_outcome") and case["prosecution_outcomes"]:
                stored = case["prosecution_outcomes"][0]
                case["prosecution_outcome"] = {
                    "booking_status": stored.get("status"),
                    "charges": json.loads(stored["charges"]) if stored.get("charges") else [],
                    "jail": None,
                    "sentences": _parsed(stored.get("sentences"), list),
                }
            hydrate_case_text_from_raw_data(case)
            if linked:
                case["linked_cases"] = linked
            return case
        except Exception as e:
            print(f"Error retrieving case: {e}")
            return None

    def get_all_cases(self, include_raw_data: bool = True) -> List[Dict[str, Any]]:
        """Every press case, oldest first. ``include_raw_data=False`` leaves the stored text out."""
        if self._database_missing():
            print(f"⚠️  Database file not found: {self.db_path}")
            return []
        try:
            return self._load_cases(include_raw_data, "ORDER BY date_start NULLS LAST, id")
        except Exception as e:
            print(f"❌ Error retrieving all cases: {e}")
            raise   # an empty list would read as an empty database

    def get_cases_by_ids(self, case_ids: List[str], include_raw_data: bool = False) -> List[Dict[str, Any]]:
        """Load specific cases by id (same shape as get_all_cases). Preserves input id order."""
        wanted = list(dict.fromkeys(i for i in case_ids or [] if i and isinstance(i, str)))
        if not wanted:
            return []
        if self._database_missing():
            raise FileNotFoundError("Case database is unavailable")
        found = {case["id"]: case for case in self._load_cases(include_raw_data, f"WHERE id IN ({', '.join('?' for _ in wanted)})", wanted)}
        return [found[i] for i in wanted if i in found]

    def get_cases_slim_chunk(self, offset: int, limit: int) -> List[Dict[str, Any]]:
        """Page through cases without raw_data (same shape and order as get_all_cases(include_raw_data=False))."""
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 500))
        if self._database_missing():
            raise FileNotFoundError("Case database is unavailable")
        return self._load_cases(False, "ORDER BY date_start NULLS LAST, id LIMIT ? OFFSET ?", (limit, offset))

    def get_ontology_lookup_rows(self) -> List[Dict[str, Any]]:
        """
        Minimal case rows for Ontology & Graphs Find-cases.

        Avoids get_all_cases demographics/prosecution joins and full feature merge —
        only id, source, platforms_used, agencies_involved, organizations.
        """
        if self._database_missing():
            return []
        try:
            with self._reading() as cursor:
                cursor.execute("SELECT id, source, platforms_used, extracted_features FROM cases ORDER BY id")
                rows = cursor.fetchall()
            out: List[Dict[str, Any]] = []
            for case_id, source, platforms, features in rows:
                features = _parsed(features, dict)
                out.append({
                    "id": case_id,
                    "source": source or "",
                    "platforms_used": _parsed(platforms, list),
                    "agencies_involved": _list(features.get("agencies_involved")),
                    "organizations": _list(features.get("organizations")),
                })
            return out
        except Exception as e:
            print(f"Error get_ontology_lookup_rows: {e}")
            return []

    def list_source_url_rows(self) -> List[Dict[str, str]]:
        """Slim ``id``, ``source``, ``source_url`` rows. No raw text."""
        with self._reading() as cursor:
            cursor.execute("SELECT id, source, source_url FROM cases WHERE source_url IS NOT NULL AND TRIM(source_url) != ''")
            return [{"id": row[0] or "", "source": row[1] or "", "source_url": row[2] or ""} for row in cursor.fetchall()]

    def get_source_date_rows(self) -> List[Tuple[str, Optional[str], Optional[str]]]:
        """(id, source, date_start) for every case; feeds /api/sources-stats."""
        try:
            with self._reading() as cursor:
                cursor.execute("SELECT id, source, date_start FROM cases")
                return [(row[0], row[1], row[2]) for row in cursor.fetchall()]
        except Exception as e:
            print(f"Error reading source/date rows: {e}")
            return []

    def get_case_count(self) -> int:
        """Number of press cases (fast query)."""
        with self._reading() as cursor:
            cursor.execute("SELECT COUNT(*) FROM cases")
            return cursor.fetchone()[0]

    def get_cases_last_updated(self) -> Optional[str]:
        """Latest updated_at timestamp across stored cases (fast query for cache invalidation)."""
        with self._reading() as cursor:
            cursor.execute("SELECT MAX(updated_at) FROM cases")
            latest = cursor.fetchone()[0]
        return latest.isoformat() if hasattr(latest, "isoformat") else None if latest is None else str(latest)

    # ── stored analysis, one row per corpus size ─────────────────────────────

    def _store_slim(self, table: str, data: Any, case_count: int) -> bool:
        try:
            with self._writing() as cursor:
                cursor.execute(self._sql(f"INSERT INTO {table} (case_count, data) VALUES (?, ?) ON CONFLICT (case_count) DO UPDATE SET data = EXCLUDED.data"),
                               (case_count, dumps_json_safe(data)))
            return True
        except Exception as e:
            print(f"Error storing {table}: {e}")
            return False

    def _get_slim(self, table: str, case_count: int) -> Any:
        try:
            with self._reading() as cursor:
                cursor.execute(self._sql(f"SELECT data FROM {table} WHERE case_count = ?"), (case_count,))
                row = cursor.fetchone()
            return _loads(row[0]) if row else None
        except Exception:
            return None   # it is computed again

    def store_cluster_groups_slim(self, case_groups: List[Dict[str, Any]], case_count: int) -> bool:
        """Store slimmed cluster groups (IDs only) for fast /api/cluster-groups fetches."""
        return self._store_slim("cluster_groups_slim", _slim_case_groups(case_groups), case_count)

    def get_cluster_groups_slim(self, case_count: int) -> Optional[List[Dict[str, Any]]]:
        """Fetch slimmed cluster groups - small payload, fast."""
        return self._get_slim("cluster_groups_slim", case_count)

    def store_technology_revolver_slim(self, payload: Dict[str, Any], case_count: int) -> bool:
        """Persist technology revolver JSON for fast GET when case_count matches."""
        return self._store_slim("technology_revolver_slim", {k: v for k, v in payload.items() if k not in ("cached", "source")}, case_count)

    def get_technology_revolver_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted technology revolver payload if row exists for this case count."""
        data = self._get_slim("technology_revolver_slim", case_count)
        return data if isinstance(data, dict) and "chambers" in data else None

    def store_automated_analysis_slim(self, analysis: Dict[str, Any], case_count: int) -> bool:
        """Persist slim automated-analysis payload (IDs-only groups + top triaged + insights)."""
        return isinstance(analysis, dict) and self._store_slim("automated_analysis_slim", analysis, case_count)

    def get_automated_analysis_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted slim automated analysis if row exists for this case count."""
        data = self._get_slim("automated_analysis_slim", case_count)
        return data if isinstance(data, dict) else None

    def store_precomputed_clusters(self, cluster_data: Dict[str, Any], case_count: int) -> bool:
        """
        Persist slim cluster groups only (IDs + group metadata).

        Never writes the full per-case analysis blob — that exceeds Postgres's
        ~1GB single-field limit at corpus scale. Full analysis is persisted in
        automated_analysis_slim and Redis-cached for /api/automated-analysis.
        """
        # Drop any legacy full-blob row so stale huge values cannot be re-read.
        try:
            with self._writing() as cursor:
                cursor.execute(self._sql("DELETE FROM precomputed_clusters WHERE case_count = ?"), (case_count,))
        except Exception as e:
            print(f"Warning clearing legacy precomputed_clusters row: {e}")

        groups = cluster_data.get("case_groups") if isinstance(cluster_data, dict) else None
        ok = self.store_cluster_groups_slim(_list(groups), case_count)
        if not ok:
            print("Error storing precomputed clusters: slim write failed")
        return ok
