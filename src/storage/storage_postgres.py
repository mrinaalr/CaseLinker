"""
PostgreSQL storage

Purpose: Store cases and relationships with fast retrieval and lookup capabilities.
PostgreSQL version - uses psycopg2 for production-ready database.

Design Ideas from Architecture:
- Case Database (PostgreSQL): keep it simple, store case data tables, ideally similar close together
- Store case entities in "rawish" format (preserve original structure + normalized fields)
- Graph Database: Store case and relationships with weighted edges based on similarity strength
- Efficient traversal for link analysis
- Quick relationship queries (e.g., "show all cases connected to case X")
"""

import json
import os
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime

from caselinker.storage import document_store
from caselinker.storage.case_storage_utils import ( CaseIdCollision, EXTRACTED_FEATURE_FIELDS, dumps_json_safe, hydrate_case_text_from_raw_data, merge_extracted_feature_fields, slim_extracted_features_for_storage, )
from caselinker.storage.fingerprint_store import ( apply_fingerprint_schema, backfill_fingerprints, fingerprint_rows, load_fingerprint_index, write_case_fingerprint, )

try:
    from caselinker.storage.provenance import ( apply_postgres_provenance_schema, insert_extraction_run, latest_version_id_for_url, load_provenance_sidecar, persist_models, persist_sidecar_rows, utcnow, )
    from caselinker.storage.assertion_store import ( apply_assertion_schema, latest_run_id, load_assertions, read_case_assertions, read_disagreements, write_case_assertions, write_resolutions, )
except ImportError:
    from caselinker.storage.provenance import ( apply_postgres_provenance_schema, insert_extraction_run, latest_version_id_for_url, load_provenance_sidecar, persist_models, persist_sidecar_rows, utcnow, )
    from caselinker.storage.assertion_store import ( apply_assertion_schema, latest_run_id, load_assertions, read_case_assertions, read_disagreements, write_case_assertions, write_resolutions, )

# Connection pool (reuse connections for better performance)
_pool: Optional[SimpleConnectionPool] = None


def get_pool():
    """Get or create connection pool"""
    global _pool
    if _pool is None:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise ValueError("DATABASE_URL environment variable not set")
        
        # Keepalives: a bulk ingest leaves the pooled connection idle for minutes
        # while it extracts, and the Railway proxy drops idle connections.
        _pool = SimpleConnectionPool(
            minconn=1,
            maxconn=10,
            dsn=database_url,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=5,
        )
    return _pool


def get_connection():
    """Get a live connection from the pool; a connection the server closed is replaced."""
    pool = get_pool()
    conn = pool.getconn()
    try:
        if conn.closed:
            raise psycopg2.OperationalError("pooled connection is closed")
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        conn.rollback()
    except psycopg2.Error:
        pool.putconn(conn, close=True)
        conn = pool.getconn()
    return conn


def return_connection(conn):
    """Return connection to pool"""
    pool = get_pool()
    pool.putconn(conn)


class CaseStorage:
    """
    PostgreSQL Case Database Storage
    
    Stores processed case data in "rawish" format - preserves original structure 
    along with normalized fields. Designed for quick retrieval and lookups.
    Similar cases stored close together for efficient access.
    """
    
    def __init__(self, db_path: str = None, encryption_key: Optional[str] = None):
        """
        Initialize PostgreSQL storage.
        
        Args:
            db_path: Ignored (uses DATABASE_URL from environment)
            encryption_key: Ignored (PostgreSQL handles encryption via SSL)
        """
        # Verify DATABASE_URL is set
        if not os.getenv("DATABASE_URL"):
            raise ValueError("DATABASE_URL environment variable must be set for PostgreSQL storage")
        
        self.init_database()

    @classmethod
    def read_only(cls) -> "CaseStorage":
        """Storage over an existing database, for callers that only read: no schema setup."""
        return_connection(get_connection())   # raises when the database cannot be reached
        return cls.__new__(cls)

    def init_database(self):
        """
        Initialize database tables.
        Creates tables for storing case data in rawish format.
        """
        conn = get_connection()
        cursor = conn.cursor()
        
        try:
            # Create tables (PostgreSQL syntax).
            # cases.raw_data: ingestion batch (includes case_text).
            # cases.extracted_features: structured fields only — see case_storage_utils.
            cursor.execute('''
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
            ''')
            
            # Create indexes
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_source ON cases(source)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_date_start ON cases(date_start)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_case_topics ON cases(case_topics)')
            # Backward-compatible migration for pre-existing PostgreSQL databases.
            cursor.execute('''
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1
                        FROM information_schema.columns
                        WHERE table_name='cases' AND column_name='source_url'
                    ) THEN
                        ALTER TABLE cases ADD COLUMN source_url TEXT;
                    END IF;
                END $$;
            ''')
            cursor.execute(
                'CREATE INDEX IF NOT EXISTS idx_cases_source_url ON cases(source_url)'
            )
            apply_postgres_provenance_schema(cursor)
            apply_assertion_schema(cursor, "postgres")
            apply_fingerprint_schema(cursor, "postgres")
            document_store.apply_document_schema(cursor)
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS victim_demographics (
                    case_id TEXT PRIMARY KEY,
                    age_range TEXT,
                    region TEXT,
                    anonymized_id TEXT,
                    FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS perpetrator_demographics (
                    case_id TEXT PRIMARY KEY,
                    age_range TEXT,
                    region TEXT,
                    anonymized_id TEXT,
                    previous_conviction TEXT,
                    FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS prosecution_outcomes (
                    case_id TEXT PRIMARY KEY,
                    status TEXT,
                    charges TEXT,
                    sentences TEXT,
                    FOREIGN KEY (case_id) REFERENCES cases(id) ON DELETE CASCADE
                )
            ''')
            
            # Legacy table kept for migrations/clear scripts. Full analysis blobs are no
            # longer written here (too large for Postgres). Cluster cache lives in
            # cluster_groups_slim only.
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS precomputed_clusters (
                    id SERIAL PRIMARY KEY,
                    cluster_data TEXT,
                    case_count INTEGER,
                    computed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(case_count)
                )
            ''')
            # Slim cluster groups (metadata + case IDs only) — durable /api/cluster-groups cache
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS cluster_groups_slim (
                    case_count INTEGER PRIMARY KEY,
                    data TEXT NOT NULL
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS technology_revolver_slim (
                    case_count INTEGER PRIMARY KEY,
                    data TEXT NOT NULL
                )
            ''')
            # Slim automated analysis (groups as IDs, top triaged, insights) — durable cache
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS automated_analysis_slim (
                    case_count INTEGER PRIMARY KEY,
                    data TEXT NOT NULL
                )
            ''')
            conn.commit()
        finally:
            cursor.close()
            return_connection(conn)
    
    def _store_case_on_cursor(self, cursor, case: Dict[str, Any]) -> bool:
        """
        Upsert one case (and related demo/prosecution rows) on an open cursor.
        Does not commit. Raises CaseIdCollision when another source file holds the id.
        """
        date_range = case.get('date_range', {})
        date_start = date_range.get('start') if isinstance(date_range, dict) else None
        date_end = date_range.get('end') if isinstance(date_range, dict) else None

        case_id = case.get('id')
        cursor.execute(
            'SELECT created_at, raw_data, document_version_id, extraction_run_id '
            'FROM cases WHERE id = %s',
            (case_id,),
        )
        existing_case = cursor.fetchone()

        current_time = datetime.now().isoformat()

        existing_document_version_id = None
        existing_extraction_run_id = None
        if existing_case:
            existing_created_at = existing_case[0]
            existing_raw_data_json = existing_case[1]
            if len(existing_case) > 2:
                existing_document_version_id = existing_case[2]
                existing_extraction_run_id = existing_case[3]

            new_source_file = None
            if isinstance(case.get('raw_data'), dict):
                new_source_file = case.get('raw_data', {}).get('source_file')
            elif isinstance(case.get('raw_data'), str):
                try:
                    new_source_file = json.loads(case.get('raw_data', '{}')).get('source_file')
                except Exception:
                    pass

            existing_source_file = None
            if existing_raw_data_json:
                try:
                    existing_raw_data = json.loads(existing_raw_data_json)
                    existing_source_file = existing_raw_data.get('source_file')
                except Exception:
                    pass

            if new_source_file and existing_source_file and new_source_file != existing_source_file:
                print(f"❌ Case ID collision for {case_id}")
                print(f"   Existing case from: {existing_source_file}")
                print(f"   Refused case from: {new_source_file}")
                raise CaseIdCollision(case_id, existing_source_file, new_source_file)

            created_at = existing_created_at
            updated_at = current_time
        else:
            created_at = case.get('created_at') or current_time
            updated_at = case.get('updated_at') or created_at

        document_version_id = case.get('document_version_id') or existing_document_version_id
        extraction_run_id = case.get('extraction_run_id') or existing_extraction_run_id

        cursor.execute('''
            INSERT INTO cases (
                id, source, source_url, date_start, date_end, victim_count, perpetrator_count,
                relationship_to_victim, platforms_used,
                severity_indicators, case_topics, tags, notes,
                raw_data, extracted_features, created_at, updated_at,
                document_version_id, extraction_run_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                source = EXCLUDED.source,
                source_url = EXCLUDED.source_url,
                date_start = EXCLUDED.date_start,
                date_end = EXCLUDED.date_end,
                victim_count = EXCLUDED.victim_count,
                perpetrator_count = EXCLUDED.perpetrator_count,
                relationship_to_victim = EXCLUDED.relationship_to_victim,
                platforms_used = EXCLUDED.platforms_used,
                severity_indicators = EXCLUDED.severity_indicators,
                case_topics = EXCLUDED.case_topics,
                tags = EXCLUDED.tags,
                notes = EXCLUDED.notes,
                raw_data = EXCLUDED.raw_data,
                extracted_features = EXCLUDED.extracted_features,
                updated_at = EXCLUDED.updated_at,
                document_version_id = COALESCE(EXCLUDED.document_version_id, cases.document_version_id),
                extraction_run_id = COALESCE(EXCLUDED.extraction_run_id, cases.extraction_run_id)
        ''', (
            case_id,
            case.get('source', 'unknown'),
            case.get('source_url') or (case.get('raw_data', {}) if isinstance(case.get('raw_data'), dict) else {}).get('source_url'),
            date_start,
            date_end,
            case.get('victim_count'),
            None,  # perpetrator_count (deprecated)
            case.get('relationship_to_victim'),
            json.dumps(case.get('platforms_used', [])),
            json.dumps(case.get('severity_indicators', [])),
            json.dumps(case.get('case_topics', [])),
            json.dumps(case.get('tags', [])),
            case.get('notes'),
            json.dumps(case.get('raw_data', {})),
            json.dumps(slim_extracted_features_for_storage(case)),
            created_at,
            updated_at,
            document_version_id,
            extraction_run_id,
        ))

        # Clear prior satellite rows in the same transaction so removed fields do not linger.
        cursor.execute('DELETE FROM victim_demographics WHERE case_id = %s', (case_id,))
        cursor.execute('DELETE FROM perpetrator_demographics WHERE case_id = %s', (case_id,))
        cursor.execute('DELETE FROM prosecution_outcomes WHERE case_id = %s', (case_id,))

        case_demo = case.get('case_demographics') or case.get('victim_demographics')
        if case_demo and isinstance(case_demo, dict):
            age_range_str = None
            if case_demo.get('age_range'):
                age_range_str = json.dumps(case_demo.get('age_range'))
            elif case_demo.get('ages'):
                ages = case_demo.get('ages', [])
                if ages:
                    age_range_str = json.dumps({'min': min(ages), 'max': max(ages)})

            cursor.execute('''
                INSERT INTO victim_demographics 
                (case_id, age_range, region, anonymized_id)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (case_id) DO UPDATE SET
                    age_range = EXCLUDED.age_range,
                    region = EXCLUDED.region,
                    anonymized_id = EXCLUDED.anonymized_id
            ''', (
                case.get('id'),
                age_range_str,
                case_demo.get('region'),
                None,
            ))

        perp_age = case.get('perpetrator_age')
        perp_registered = case.get('perpetrator_registered_sex_offender', False)
        perp_demo = case.get('perpetrator_demographics')

        if perp_age is not None or perp_registered or perp_demo:
            age_range_str = None
            if perp_age is not None:
                age_range_str = json.dumps({'min': perp_age, 'max': perp_age})
            elif perp_demo and isinstance(perp_demo, dict) and perp_demo.get('age'):
                age = perp_demo.get('age')
                age_range_str = json.dumps({'min': age, 'max': age})

            prev_conviction = case.get('previous_conviction') or (perp_demo.get('previous_conviction') if isinstance(perp_demo, dict) else None)

            cursor.execute('''
                INSERT INTO perpetrator_demographics 
                (case_id, age_range, region, anonymized_id, previous_conviction)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (case_id) DO UPDATE SET
                    age_range = EXCLUDED.age_range,
                    region = EXCLUDED.region,
                    anonymized_id = EXCLUDED.anonymized_id,
                    previous_conviction = EXCLUDED.previous_conviction
            ''', (
                case.get('id'),
                age_range_str,
                None,
                None,
                json.dumps(prev_conviction) if prev_conviction else None,
            ))

        prosecution = case.get('prosecution_outcome')
        if prosecution and isinstance(prosecution, dict):
            status = prosecution.get('booking_status') or prosecution.get('status')
            charges = prosecution.get('charges', [])
            charges_str = json.dumps(charges)

            sentences = prosecution.get('sentences', [])
            if isinstance(sentences, str):
                sentences = [sentences] if sentences.strip() else []
            cursor.execute('''
                INSERT INTO prosecution_outcomes 
                (case_id, status, charges, sentences)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (case_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    charges = EXCLUDED.charges,
                    sentences = EXCLUDED.sentences
            ''', (
                case.get('id'),
                status,
                charges_str,
                json.dumps(sentences if isinstance(sentences, list) else []),
            ))

        if case.get('resolutions'):
            write_case_assertions(
                cursor,
                case_id=case_id,
                run_id=extraction_run_id,
                assertions=case.get('assertions') or [],
                resolutions=case['resolutions'],
                dialect="postgres",
            )
        write_case_fingerprint(cursor, case, "postgres")

        return True

    def store_case(self, case: Dict[str, Any], *, _conn=None) -> bool:
        """
        Store a single case in the database.
        Preserves raw data while storing normalized fields.

        ``_conn`` keeps the write inside a caller's transaction. The caller commits.

        Args:
            case: Case dictionary from processing layer

        Returns:
            True if successful, False otherwise
        """
        own = _conn is None
        conn = _conn
        cursor = None
        try:
            if conn is None:
                conn = get_connection()
            cursor = conn.cursor()
            ok = self._store_case_on_cursor(cursor, case)
            if ok and own:
                conn.commit()
            return ok
        except CaseIdCollision:
            if own and conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        except Exception as e:
            print(f"Error storing case: {e}")
            import traceback
            traceback.print_exc()
            if own and conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass
            if own and conn is not None:
                return_connection(conn)

    def _commit_case_batch(self, conn, cursor, batch: List[Dict[str, Any]]) -> int:
        """Commit a batch of cases; on failure fall back to per-case commits."""
        try:
            stored = 0
            for case in batch:
                if self._store_case_on_cursor(cursor, case):
                    stored += 1
            conn.commit()
            return stored
        except CaseIdCollision:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        except Exception as e:
            print(f"⚠️  Batch store failed ({e}); falling back to per-case commits")
            try:
                conn.rollback()
            except Exception:
                pass
            stored = 0
            for case in batch:
                try:
                    if self._store_case_on_cursor(cursor, case):
                        conn.commit()
                        stored += 1
                except CaseIdCollision:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
                except Exception as case_exc:
                    print(f"Error storing case: {case_exc}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            return stored

    def load_fingerprint_index(self):
        """Every stored id, and the fingerprint map. Read-only aside from the caller's connection."""
        conn = get_connection()
        cursor = conn.cursor()
        try:
            return load_fingerprint_index(cursor, "postgres")
        finally:
            cursor.close()
            return_connection(conn)

    def fingerprint_rows(self) -> List[Dict[str, str]]:
        conn = get_connection()
        cursor = conn.cursor()
        try:
            return fingerprint_rows(cursor)
        finally:
            cursor.close()
            return_connection(conn)

    def backfill_fingerprints(self) -> Dict[str, Any]:
        """Map every current id. Does not change any case id."""
        conn = get_connection()
        cursor = conn.cursor()
        try:
            report = backfill_fingerprints(cursor, "postgres")
            conn.commit()
            return report
        finally:
            cursor.close()
            return_connection(conn)

    def store_cases(self, cases: List[Dict[str, Any]]) -> int:
        """
        Store multiple cases using one pooled connection and batched commits.

        COMMIT batch size: STORE_COMMIT_BATCH env (default 100). Bigger
        transactions cut Railway proxy RTT that dominated per-case commits.
        """
        if not cases:
            return 0
        try:
            commit_every = int(os.environ.get("STORE_COMMIT_BATCH", "100"))
        except ValueError:
            commit_every = 100
        commit_every = max(1, commit_every)

        conn = None
        cursor = None
        stored_count = 0
        try:
            conn = get_connection()
            cursor = conn.cursor()
            batch: List[Dict[str, Any]] = []
            def commit(batch: List[Dict[str, Any]]) -> int:
                # A connection the server dropped mid-batch fails every case after it on
                # the dead cursor. Reconnect and store the batch again (an upsert by id).
                nonlocal conn, cursor
                stored = self._commit_case_batch(conn, cursor, batch)
                if conn.closed and stored < len(batch):
                    print("  … connection dropped; reconnecting and retrying the batch")
                    try:
                        cursor.close()
                    except Exception:
                        pass
                    get_pool().putconn(conn, close=True)
                    conn = get_connection()
                    cursor = conn.cursor()
                    # Per-case fallback commits may have landed before the drop; storing
                    # those again under the same run would duplicate their assertion rows.
                    landed = set()
                    for run_id in {c.get("extraction_run_id") for c in batch if c.get("extraction_run_id")}:
                        cursor.execute(
                            "SELECT DISTINCT case_id FROM field_assertions WHERE run_id = %s AND case_id = ANY(%s)",
                            (run_id, [c.get("id") for c in batch]),
                        )
                        landed.update(r[0] for r in cursor.fetchall())
                    conn.rollback()
                    retry = [c for c in batch if c.get("id") not in landed]
                    stored = len(batch) - len(retry) + self._commit_case_batch(conn, cursor, retry)
                return stored

            for i, case in enumerate(cases):
                batch.append(case)
                if len(batch) >= commit_every:
                    stored_count += commit(batch)
                    batch = []
                    if (i + 1) % (commit_every * 5) == 0 or (i + 1) == len(cases):
                        print(f"  … stored {stored_count}/{len(cases)} cases")
            if batch:
                stored_count += commit(batch)
                print(f"  … stored {stored_count}/{len(cases)} cases")
            return stored_count
        except CaseIdCollision:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        except Exception as e:
            print(f"Error storing cases: {e}")
            import traceback
            traceback.print_exc()
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return stored_count
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn is not None:
                return_connection(conn)

    def store_document_cases(self, cases: List[Dict[str, Any]], left_out: Optional[List[str]] = None) -> int:
        """Store cases read from filings (``storage.document_store``), all or none."""
        conn = get_connection()
        try:
            stored = document_store.write_document_cases(conn.cursor(), cases, "postgres", left_out)
            conn.commit()
            return stored
        except Exception:
            conn.rollback()
            raise
        finally:
            return_connection(conn)

    def _read_documents(self, read):
        conn = get_connection()
        try:
            return read(conn.cursor())
        finally:
            conn.rollback()
            return_connection(conn)

    def get_document_cases(self, ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_cases(cursor, "postgres", ids))

    def get_document_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_case(cursor, case_id, "postgres"))

    def get_document_sequences(self) -> List[Dict[str, Any]]:
        return self._read_documents(document_store.read_document_sequences)

    def count_wording(self) -> Dict[str, Any]:
        """What releases and court filings call child sexual abuse material."""
        return {
            "press": self._read_documents(lambda cursor: document_store.count_release_wording(cursor, "postgres")),
            "pacer": self._read_documents(document_store.count_filing_wording),
        }

    def get_document_links(self) -> List[Dict[str, str]]:
        return self._read_documents(document_store.read_links)

    def count_document_values(self) -> int:
        return self._read_documents(document_store.count_values)

    def persist_provenance_models(self, document, version) -> Tuple[str, str]:
        """Insert one source document + version. Idempotent for identical rows."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            ids = persist_models(cursor, document, version, dialect="postgres")
            conn.commit()
            cursor.close()
            return ids
        finally:
            return_connection(conn)

    def import_provenance_sidecar(self, sidecar_path) -> int:
        """Load a scrape sidecar into source_documents / source_document_versions."""
        rows = load_provenance_sidecar(sidecar_path)
        if not rows:
            return 0
        conn = get_connection()
        try:
            cursor = conn.cursor()
            persist_sidecar_rows(cursor, rows, dialect="postgres")
            conn.commit()
            cursor.close()
            return len(rows)
        finally:
            return_connection(conn)

    def get_document_version_id_for_url(self, url: str) -> Optional[str]:
        """Latest version_id for a canonicalized URL, or None."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            version_id = latest_version_id_for_url(cursor, url, dialect="postgres")
            cursor.close()
            return version_id
        finally:
            return_connection(conn)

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
        from caselinker.storage.provenance import new_run_id

        run_id = run_id or new_run_id()
        conn = get_connection()
        try:
            cursor = conn.cursor()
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
                dialect="postgres",
                pins=pins,
            )
            conn.commit()
            cursor.close()
            return run_id
        finally:
            return_connection(conn)
    
    def extraction_run_started_at(self, run_id: str) -> Optional[str]:
        """UTC timestamp stored on extraction_runs.started_at, or None."""
        if not run_id:
            return None
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT started_at FROM extraction_runs WHERE run_id = %s", (run_id,)
            )
            row = cursor.fetchone()
            return None if row is None else row[0]
        finally:
            return_connection(conn)

    def count_assertion_feature_values(self, excluded_roles) -> Dict[str, int]:
        """Distinct asserted values per field in each case's current run (feature count)."""
        from caselinker.storage.assertion_store import count_assertion_feature_values
        conn = get_connection()
        try:
            return count_assertion_feature_values(conn.cursor(), excluded_roles, dialect="postgres")
        finally:
            return_connection(conn)

    def get_case_assertions(self, case_id: str, field: Optional[str] = None) -> Dict[str, Any]:
        """Per-method assertions and the latest resolutions for one case (3.0)."""
        conn = get_connection()
        try:
            return read_case_assertions(conn.cursor(), case_id, field=field, dialect="postgres")
        finally:
            return_connection(conn)

    def get_field_disagreements(
        self, field: Optional[str] = None, status: Optional[str] = None, limit: int = 50, offset: int = 0
    ) -> Dict[str, Any]:
        """Cases whose latest resolution is needs_review / disagreement / partial."""
        conn = get_connection()
        try:
            return read_disagreements(
                conn.cursor(), field=field, status=status, limit=limit, offset=offset, dialect="postgres"
            )
        finally:
            return_connection(conn)

    def load_case_assertions(self, case_id: str) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """(current run_id, assertions) as resolution inputs."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            run_id = latest_run_id(cursor, case_id, "postgres")
            return run_id, load_assertions(cursor, case_id, run_id=run_id, dialect="postgres")
        finally:
            return_connection(conn)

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
        own = _conn is None
        conn = _conn if _conn is not None else get_connection()
        try:
            cursor = conn.cursor()
            if new_assertions:
                write_case_assertions(cursor, case_id=case_id, run_id=run_id, assertions=new_assertions,
                                      resolutions=resolutions, dialect="postgres")
            else:
                write_resolutions(cursor, case_id=case_id, run_id=run_id, resolutions=resolutions, dialect="postgres")
            if own:
                conn.commit()
        finally:
            if own:
                return_connection(conn)

    def apply_reresolve_batch(self, items: List[Dict[str, Any]]) -> int:
        """Write re-resolution rows for many cases in one transaction.

        Each item has case_id, run_id, resolutions, and optionally new_assertions and case.
        The case dict is the legacy re-derive and must not itself carry resolutions.
        """
        conn = get_connection()
        try:
            for item in items:
                self.append_resolutions(
                    item["case_id"],
                    item["run_id"],
                    item["resolutions"],
                    item.get("new_assertions"),
                    _conn=conn,
                )
                if item.get("case") is not None:
                    if not self.store_case(item["case"], _conn=conn):
                        raise RuntimeError(f"store_case failed for {item['case_id']}")
            conn.commit()
            return len(items)
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            return_connection(conn)
    
    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a single case by ID."""
        try:
            conn = get_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            
            cursor.execute('SELECT * FROM cases WHERE id = %s', (case_id,))
            row = cursor.fetchone()
            
            if not row:
                cursor.close()
                return_connection(conn)
                return self.get_document_case(case_id)
            
            case_dict = dict(row)
            
            # Parse JSON fields
            for json_field in ['platforms_used', 'severity_indicators',
                             'case_topics', 'tags', 'raw_data', 'extracted_features']:
                if case_dict.get(json_field):
                    try:
                        case_dict[json_field] = json.loads(case_dict[json_field])
                    except (json.JSONDecodeError, TypeError):
                        pass
            if not case_dict.get('source_url'):
                rd = case_dict.get('raw_data')
                if isinstance(rd, dict):
                    rd_url = rd.get('source_url')
                    if isinstance(rd_url, str) and rd_url.strip():
                        case_dict['source_url'] = rd_url.strip()
            
            # Get related data
            cursor.execute('SELECT * FROM victim_demographics WHERE case_id = %s', (case_id,))
            victim_rows = cursor.fetchall()
            if victim_rows:
                case_dict['victim_demographics'] = [dict(row) for row in victim_rows]
            else:
                case_dict['victim_demographics'] = []
            
            cursor.execute('SELECT * FROM perpetrator_demographics WHERE case_id = %s', (case_id,))
            perp_rows = cursor.fetchall()
            if perp_rows:
                case_dict['perpetrator_demographics'] = [dict(row) for row in perp_rows]
            else:
                case_dict['perpetrator_demographics'] = []
            
            cursor.execute('SELECT * FROM prosecution_outcomes WHERE case_id = %s', (case_id,))
            prosecution_rows = cursor.fetchall()
            if prosecution_rows:
                prosecution_cols = [desc[0] for desc in cursor.description]
                case_dict['prosecution_outcomes'] = [dict(row) for row in prosecution_rows]
            else:
                case_dict['prosecution_outcomes'] = []
            
            # Reconstruct date_range
            case_dict['date_range'] = {
                'start': case_dict.get('date_start'),
                'end': case_dict.get('date_end')
            }
            
            merge_extracted_feature_fields(case_dict)
            
            # Merge prosecution_outcome from prosecution_outcomes table
            if not case_dict.get('prosecution_outcome') and case_dict.get('prosecution_outcomes'):
                prosecution_rows = case_dict.get('prosecution_outcomes', [])
                if prosecution_rows and len(prosecution_rows) > 0:
                    prosecution = prosecution_rows[0]
                    _sent = prosecution.get('sentences')
                    try:
                        _sent_list = json.loads(_sent) if _sent else []
                    except (json.JSONDecodeError, TypeError):
                        _sent_list = []
                    case_dict['prosecution_outcome'] = {
                        'booking_status': prosecution.get('status'),
                        'charges': json.loads(prosecution.get('charges', '[]')) if prosecution.get('charges') else [],
                        'jail': None,
                        'sentences': _sent_list if isinstance(_sent_list, list) else [],
                    }
            
            hydrate_case_text_from_raw_data(case_dict)
            linked = document_store.read_press_links(cursor, case_id, "postgres")
            if linked:
                case_dict['linked_cases'] = linked
            
            cursor.close()
            return_connection(conn)
            return case_dict
            
        except Exception as e:
            print(f"Error retrieving case: {e}")
            if 'conn' in locals():
                cursor.close()
                return_connection(conn)
            return None
    
    def list_source_url_rows(self) -> List[Dict[str, str]]:
        """Slim ``id``, ``source``, ``source_url`` rows. No raw text."""
        conn = get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT id, source, source_url
                FROM cases
                WHERE source_url IS NOT NULL AND BTRIM(source_url) != ''
                """
            )
            return [
                {"id": row[0] or "", "source": row[1] or "", "source_url": row[2] or ""}
                for row in cursor.fetchall()
            ]
        finally:
            cursor.close()
            return_connection(conn)

    def get_source_date_rows(self) -> List[Tuple[str, Optional[str], Optional[str]]]:
        """(id, source, date_start) for every case; feeds /api/sources-stats."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT id, source, date_start FROM cases')
            rows = [(r[0], r[1], r[2]) for r in cursor.fetchall()]
            cursor.close()
            return_connection(conn)
            return rows
        except Exception as e:
            print(f"Error reading source/date rows: {e}")
            return []

    def get_case_count(self) -> int:
        """
        Get total number of cases in database (fast query).
        
        Returns:
            Number of cases
        """
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM cases')
            count = cursor.fetchone()[0]
            cursor.close()
            return count
        finally:
            return_connection(conn)

    def get_cases_last_updated(self) -> Optional[str]:
        """Latest updated_at timestamp across stored cases (fast query for cache invalidation)."""
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT MAX(updated_at) FROM cases')
            row = cursor.fetchone()
            cursor.close()
            val = row[0] if row else None
            return val.isoformat() if hasattr(val, 'isoformat') else (str(val) if val is not None else None)
        finally:
            return_connection(conn)
    
    def get_all_cases(self, include_raw_data: bool = True) -> List[Dict[str, Any]]:
        """Retrieve all cases from the database."""
        conn = cursor = None
        try:
            conn = get_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            
            # Single query to get all cases
            if include_raw_data:
                cursor.execute('''
                    SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                           source_url,
                           relationship_to_victim, platforms_used,
                           severity_indicators, case_topics, tags, notes,
                           raw_data, extracted_features, created_at, updated_at
                    FROM cases
                    ORDER BY date_start, id
                ''')
            else:
                cursor.execute('''
                    SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                           source_url,
                           relationship_to_victim, platforms_used,
                           severity_indicators, case_topics, tags, notes,
                           '' as raw_data, extracted_features, created_at, updated_at
                    FROM cases
                    ORDER BY date_start, id
                ''')
            
            rows = cursor.fetchall()
            case_ids = [row['id'] for row in rows]
            
            if not case_ids:
                cursor.close()
                return_connection(conn)
                return []
            
            # Bulk fetch related data
            placeholders = ','.join(['%s'] * len(case_ids))
            
            cursor.execute(f'SELECT * FROM victim_demographics WHERE case_id IN ({placeholders})', case_ids)
            victim_data = {}
            for row in cursor.fetchall():
                case_id = row['case_id']
                if case_id not in victim_data:
                    victim_data[case_id] = []
                victim_data[case_id].append(dict(row))
            
            cursor.execute(f'SELECT * FROM perpetrator_demographics WHERE case_id IN ({placeholders})', case_ids)
            perp_data = {}
            for row in cursor.fetchall():
                case_id = row['case_id']
                if case_id not in perp_data:
                    perp_data[case_id] = []
                perp_data[case_id].append(dict(row))
            
            cursor.execute(f'SELECT * FROM prosecution_outcomes WHERE case_id IN ({placeholders})', case_ids)
            prosecution_data = {}
            for row in cursor.fetchall():
                case_id = row['case_id']
                if case_id not in prosecution_data:
                    prosecution_data[case_id] = []
                prosecution_data[case_id].append(dict(row))
            
            cursor.close()
            return_connection(conn)
            
            # Build case dictionaries
            cases = []
            for row in rows:
                case_dict = dict(row)
                
                # Parse JSON fields
                for json_field in ['platforms_used', 'severity_indicators', 'case_topics', 'tags',
                                 'raw_data', 'extracted_features']:
                    if case_dict.get(json_field):
                        if json_field == 'raw_data' and case_dict[json_field] == '':
                            case_dict[json_field] = None
                            continue
                        try:
                            case_dict[json_field] = json.loads(case_dict[json_field])
                        except (json.JSONDecodeError, TypeError):
                            pass
                
                merge_extracted_feature_fields(case_dict)
                
                if include_raw_data:
                    hydrate_case_text_from_raw_data(case_dict)
                else:
                    case_dict.pop('raw_data', None)
                    case_dict.pop('case_text', None)
                
                # Add date_range
                if case_dict.get('date_start') or case_dict.get('date_end'):
                    case_dict['date_range'] = {
                        'start': case_dict.get('date_start'),
                        'end': case_dict.get('date_end')
                    }
                
                # Add related data
                case_id = case_dict['id']
                case_dict['victim_demographics'] = victim_data.get(case_id, [])
                case_dict['perpetrator_demographics'] = perp_data.get(case_id, [])
                case_dict['prosecution_outcome'] = prosecution_data.get(case_id, [{}])[0] if prosecution_data.get(case_id) else {}
                
                cases.append(case_dict)
            
            return cases
            
        except Exception as e:
            print(f"❌ Error retrieving all cases: {e}")
            if cursor:
                cursor.close()
            if conn:
                return_connection(conn)
            raise  # an empty list would read as an empty database

    def get_cases_by_ids(self, case_ids: List[str], include_raw_data: bool = False) -> List[Dict[str, Any]]:
        """Load specific cases by id (same shape as get_all_cases for matching flags). Preserves input id order."""
        if not case_ids:
            return []
        seen = set()
        ordered_unique: List[str] = []
        for cid in case_ids:
            if cid and isinstance(cid, str) and cid not in seen:
                seen.add(cid)
                ordered_unique.append(cid)
        if not ordered_unique:
            return []
        conn = get_connection()
        cursor = None
        try:
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            placeholders = ",".join(["%s"] * len(ordered_unique))
            if include_raw_data:
                cursor.execute(
                    f"""
                    SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                           source_url,
                           relationship_to_victim, platforms_used,
                           severity_indicators, case_topics, tags, notes,
                           raw_data, extracted_features, created_at, updated_at
                    FROM cases WHERE id IN ({placeholders})
                    """,
                    ordered_unique,
                )
            else:
                cursor.execute(
                    f"""
                    SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                           source_url,
                           relationship_to_victim, platforms_used,
                           severity_indicators, case_topics, tags, notes,
                           '' as raw_data, extracted_features, created_at, updated_at
                    FROM cases WHERE id IN ({placeholders})
                    """,
                    ordered_unique,
                )
            rows = list(cursor.fetchall())
            if not rows:
                return []
            found_ids = [row["id"] for row in rows]
            ph2 = ",".join(["%s"] * len(found_ids))
            cursor.execute(
                f"SELECT * FROM victim_demographics WHERE case_id IN ({ph2})", found_ids
            )
            victim_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                case_id = row["case_id"]
                victim_data.setdefault(case_id, []).append(dict(row))
            cursor.execute(
                f"SELECT * FROM perpetrator_demographics WHERE case_id IN ({ph2})", found_ids
            )
            perp_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                case_id = row["case_id"]
                perp_data.setdefault(case_id, []).append(dict(row))
            cursor.execute(
                f"SELECT * FROM prosecution_outcomes WHERE case_id IN ({ph2})", found_ids
            )
            prosecution_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                case_id = row["case_id"]
                prosecution_data.setdefault(case_id, []).append(dict(row))
            cases: List[Dict[str, Any]] = []
            for row in rows:
                case_dict = dict(row)
                for json_field in [
                    "platforms_used",
                    "severity_indicators",
                    "case_topics",
                    "tags",
                    "raw_data",
                    "extracted_features",
                ]:
                    if case_dict.get(json_field):
                        if json_field == "raw_data" and case_dict[json_field] == "":
                            case_dict[json_field] = None
                            continue
                        try:
                            case_dict[json_field] = json.loads(case_dict[json_field])
                        except (json.JSONDecodeError, TypeError):
                            pass
                merge_extracted_feature_fields(case_dict)
                if include_raw_data:
                    hydrate_case_text_from_raw_data(case_dict)
                else:
                    case_dict.pop("raw_data", None)
                    case_dict.pop("case_text", None)
                if case_dict.get("date_start") or case_dict.get("date_end"):
                    case_dict["date_range"] = {
                        "start": case_dict.get("date_start"),
                        "end": case_dict.get("date_end"),
                    }
                cid = case_dict["id"]
                case_dict["victim_demographics"] = victim_data.get(cid, [])
                case_dict["perpetrator_demographics"] = perp_data.get(cid, [])
                case_dict["prosecution_outcome"] = (
                    prosecution_data.get(cid, [{}])[0] if prosecution_data.get(cid) else {}
                )
                cases.append(case_dict)
            id_to_case = {c["id"]: c for c in cases}
            return [id_to_case[i] for i in ordered_unique if i in id_to_case]
        finally:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                return_connection(conn)

    def get_ontology_lookup_rows(self) -> List[Dict[str, Any]]:
        """
        Minimal case rows for Ontology & Graphs Find-cases.

        Avoids get_all_cases demographics/prosecution joins and full feature merge —
        only id, source, platforms_used, agencies_involved, organizations.
        """
        try:
            conn = get_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute(
                """
                SELECT id, source, platforms_used, extracted_features
                FROM cases
                ORDER BY id
                """
            )
            rows = cursor.fetchall()
            cursor.close()
            return_connection(conn)
            out: List[Dict[str, Any]] = []
            for row in rows:
                platforms = row.get("platforms_used")
                if isinstance(platforms, str):
                    try:
                        platforms = json.loads(platforms)
                    except (json.JSONDecodeError, TypeError):
                        platforms = []
                if not isinstance(platforms, list):
                    platforms = []
                feats = row.get("extracted_features")
                if isinstance(feats, str):
                    try:
                        feats = json.loads(feats)
                    except (json.JSONDecodeError, TypeError):
                        feats = {}
                if not isinstance(feats, dict):
                    feats = {}
                agencies = feats.get("agencies_involved") or []
                organizations = feats.get("organizations") or []
                if not isinstance(agencies, list):
                    agencies = []
                if not isinstance(organizations, list):
                    organizations = []
                out.append(
                    {
                        "id": row.get("id"),
                        "source": row.get("source") or "",
                        "platforms_used": platforms,
                        "agencies_involved": agencies,
                        "organizations": organizations,
                    }
                )
            return out
        except Exception as e:
            print(f"Error get_ontology_lookup_rows: {e}")
            if "conn" in locals():
                try:
                    cursor.close()
                    return_connection(conn)
                except Exception:
                    pass
            return []

    def get_cases_slim_chunk(self, offset: int, limit: int) -> List[Dict[str, Any]]:
        """Page through cases without raw_data (same dict shape as get_all_cases(include_raw_data=False))."""
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 500))
        conn = get_connection()
        cursor = None
        try:
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute(
                """
                SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                       source_url,
                       relationship_to_victim, platforms_used,
                       severity_indicators, case_topics, tags, notes,
                       '' as raw_data, extracted_features, created_at, updated_at
                FROM cases
                ORDER BY date_start NULLS LAST, id
                LIMIT %s OFFSET %s
                """,
                (limit, offset),
            )
            rows = list(cursor.fetchall())
            if not rows:
                return []
            case_ids = [row["id"] for row in rows]
            placeholders = ",".join(["%s"] * len(case_ids))
            cursor.execute(
                f"SELECT * FROM victim_demographics WHERE case_id IN ({placeholders})", case_ids
            )
            victim_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                cid = row["case_id"]
                victim_data.setdefault(cid, []).append(dict(row))
            cursor.execute(
                f"SELECT * FROM perpetrator_demographics WHERE case_id IN ({placeholders})", case_ids
            )
            perp_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                cid = row["case_id"]
                perp_data.setdefault(cid, []).append(dict(row))
            cursor.execute(
                f"SELECT * FROM prosecution_outcomes WHERE case_id IN ({placeholders})", case_ids
            )
            prosecution_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                cid = row["case_id"]
                prosecution_data.setdefault(cid, []).append(dict(row))
            cases: List[Dict[str, Any]] = []
            for row in rows:
                case_dict = dict(row)
                for json_field in [
                    "platforms_used",
                    "severity_indicators",
                    "case_topics",
                    "tags",
                    "raw_data",
                    "extracted_features",
                ]:
                    if case_dict.get(json_field):
                        if json_field == "raw_data" and case_dict[json_field] == "":
                            case_dict[json_field] = None
                            continue
                        try:
                            case_dict[json_field] = json.loads(case_dict[json_field])
                        except (json.JSONDecodeError, TypeError):
                            pass
                merge_extracted_feature_fields(case_dict)
                case_dict.pop("raw_data", None)
                case_dict.pop("case_text", None)
                if case_dict.get("date_start") or case_dict.get("date_end"):
                    case_dict["date_range"] = {
                        "start": case_dict.get("date_start"),
                        "end": case_dict.get("date_end"),
                    }
                cid = case_dict["id"]
                case_dict["victim_demographics"] = victim_data.get(cid, [])
                case_dict["perpetrator_demographics"] = perp_data.get(cid, [])
                case_dict["prosecution_outcome"] = (
                    prosecution_data.get(cid, [{}])[0] if prosecution_data.get(cid) else {}
                )
                cases.append(case_dict)
            return cases
        finally:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                return_connection(conn)

    def search_cases(self, query: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search cases based on criteria."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            
            conditions = []
            params = []
            
            if query.get('source'):
                conditions.append('source = %s')
                params.append(query['source'])
            
            if query.get('date_start'):
                conditions.append('date_start >= %s')
                params.append(query['date_start'])
            
            if query.get('date_end'):
                conditions.append('date_start <= %s')
                params.append(query['date_end'])
            
            where_clause = ' AND '.join(conditions) if conditions else '1=1'
            
            cursor.execute(f'SELECT id FROM cases WHERE {where_clause} ORDER BY date_start', params)
            case_ids = [row[0] for row in cursor.fetchall()]
            
            cursor.close()
            return_connection(conn)
            
            cases = []
            for case_id in case_ids:
                case = self.get_case(case_id)
                if case:
                    cases.append(case)
            
            return cases
            
        except Exception as e:
            print(f"Error searching cases: {e}")
            if 'conn' in locals():
                cursor.close()
                return_connection(conn)
            return []
    
    def _slim_case_groups(self, case_groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Strip cases to ID strings only for fast transfer."""
        if not case_groups:
            return []
        result = []
        for group in case_groups:
            slim = {k: v for k, v in group.items() if k not in ('cases', 'internal_groups')}
            cases = group.get('cases', [])
            slim['cases'] = [c.get('id') if isinstance(c, dict) else c for c in cases if (c.get('id') if isinstance(c, dict) else c)]
            internal = group.get('internal_groups', [])
            slim['internal_groups'] = [{'cases': [c.get('id') if isinstance(c, dict) else c for c in ig.get('cases', []) if (c.get('id') if isinstance(c, dict) else c)], 'size': ig.get('size', 0)} for ig in internal]
            result.append(slim)
        return result

    def store_cluster_groups_slim(self, case_groups: List[Dict[str, Any]], case_count: int) -> bool:
        """Store slimmed cluster groups (IDs only) for fast /api/cluster-groups fetches."""
        slim = self._slim_case_groups(case_groups)
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO cluster_groups_slim (case_count, data)
                VALUES (%s, %s)
                ON CONFLICT (case_count) DO UPDATE SET data = EXCLUDED.data
            ''', (case_count, dumps_json_safe(slim)))
            conn.commit()
            cursor.close()
            return_connection(conn)
            return True
        except Exception as e:
            print(f"Error storing cluster groups slim: {e}")
            if 'conn' in locals():
                cursor.close()
                return_connection(conn)
            return False

    def get_cluster_groups_slim(self, case_count: int) -> Optional[List[Dict[str, Any]]]:
        """Fetch slimmed cluster groups - small payload, fast."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT data FROM cluster_groups_slim WHERE case_count = %s', (case_count,))
            row = cursor.fetchone()
            cursor.close()
            return_connection(conn)
            if row:
                try:
                    import orjson
                    return orjson.loads(row[0])
                except ImportError:
                    return json.loads(row[0])
            return None
        except Exception as e:
            if 'conn' in locals():
                cursor.close()
                return_connection(conn)
            return None

    def store_technology_revolver_slim(self, payload: Dict[str, Any], case_count: int) -> bool:
        """Persist technology revolver JSON for fast GET when case_count matches."""
        storable = {k: v for k, v in payload.items() if k not in ("cached", "source")}
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO technology_revolver_slim (case_count, data)
                VALUES (%s, %s)
                ON CONFLICT (case_count) DO UPDATE SET data = EXCLUDED.data
                """,
                (case_count, dumps_json_safe(storable)),
            )
            conn.commit()
            cursor.close()
            return_connection(conn)
            return True
        except Exception as e:
            print(f"Error storing technology_revolver_slim: {e}")
            if "conn" in locals():
                cursor.close()
                return_connection(conn)
            return False

    def get_technology_revolver_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted technology revolver payload if row exists for this case count."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT data FROM technology_revolver_slim WHERE case_count = %s",
                (case_count,),
            )
            row = cursor.fetchone()
            cursor.close()
            return_connection(conn)
            if not row:
                return None
            try:
                import orjson

                data = orjson.loads(row[0])
            except ImportError:
                data = json.loads(row[0])
            if isinstance(data, dict) and "chambers" in data:
                return data
            return None
        except Exception as e:
            if "conn" in locals():
                cursor.close()
                return_connection(conn)
            return None

    def store_automated_analysis_slim(self, analysis: Dict[str, Any], case_count: int) -> bool:
        """Persist slim automated-analysis payload (IDs-only groups + top triaged + insights)."""
        if not isinstance(analysis, dict):
            return False
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO automated_analysis_slim (case_count, data)
                VALUES (%s, %s)
                ON CONFLICT (case_count) DO UPDATE SET data = EXCLUDED.data
                """,
                (case_count, dumps_json_safe(analysis)),
            )
            conn.commit()
            cursor.close()
            return_connection(conn)
            return True
        except Exception as e:
            print(f"Error storing automated_analysis_slim: {e}")
            if "conn" in locals():
                cursor.close()
                return_connection(conn)
            return False

    def get_automated_analysis_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted slim automated analysis if row exists for this case count."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT data FROM automated_analysis_slim WHERE case_count = %s",
                (case_count,),
            )
            row = cursor.fetchone()
            cursor.close()
            return_connection(conn)
            if not row:
                return None
            try:
                import orjson

                data = orjson.loads(row[0])
            except ImportError:
                data = json.loads(row[0])
            return data if isinstance(data, dict) else None
        except Exception as e:
            if "conn" in locals():
                cursor.close()
                return_connection(conn)
            return None

    def store_precomputed_clusters(self, cluster_data: Dict[str, Any], case_count: int) -> bool:
        """
        Persist slim cluster groups only (IDs + group metadata).

        Never writes the full per-case analysis blob — that exceeds Postgres's
        ~1GB single-field limit at corpus scale. Full analysis is persisted in
        automated_analysis_slim and Redis-cached for /api/automated-analysis.
        """
        case_groups: List[Dict[str, Any]] = []
        if isinstance(cluster_data, dict):
            raw = cluster_data.get("case_groups") or []
            if isinstance(raw, list):
                case_groups = raw

        # Drop any legacy full-blob row so stale huge values cannot be re-read.
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM precomputed_clusters WHERE case_count = %s",
                (case_count,),
            )
            conn.commit()
            cursor.close()
            return_connection(conn)
        except Exception as e:
            print(f"Warning clearing legacy precomputed_clusters row: {e}")
            if "conn" in locals():
                try:
                    cursor.close()
                    return_connection(conn)
                except Exception:
                    pass

        ok = self.store_cluster_groups_slim(case_groups, case_count)
        if not ok:
            print("Error storing precomputed clusters: slim write failed")
        return ok

    def clear_precomputed_clusters(self):
        """Clear legacy full-blob table and slim analysis/cluster caches."""
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM precomputed_clusters")
            cursor.execute("DELETE FROM cluster_groups_slim")
            cursor.execute("DELETE FROM automated_analysis_slim")
            conn.commit()
            cursor.close()
            return_connection(conn)
            return True
        except Exception as e:
            print(f"Error clearing precomputed clusters: {e}")
            if "conn" in locals():
                cursor.close()
                return_connection(conn)
            return False
