"""
storage

Purpose: Store cases and relationships with fast retrieval and lookup capabilities.

Design Ideas from Architecture:
- Case Database (PostgreSQL/MySQL): keep it simple, store case data tables, ideally similar close together
- Store case entities in "rawish" format (preserve original structure + normalized fields)
- Graph Database: Store case and relationships with weighted edges based on similarity strength
- Efficient traversal for link analysis
- Quick relationship queries (e.g., "show all cases connected to case X")
"""

import json
import sqlite3
from pathlib import Path

from caselinker.storage import document_store
from caselinker.storage.case_storage_utils import ( CaseIdCollision, dumps_json_safe, hydrate_case_text_from_raw_data, merge_extracted_feature_fields, slim_extracted_features_for_storage, )
from caselinker.storage.fingerprint_store import ( apply_fingerprint_schema, backfill_fingerprints, fingerprint_rows, load_fingerprint_index, write_case_fingerprint, )
from typing import Dict, List, Any, Optional, Tuple
from datetime import datetime

try:
    from caselinker.storage.provenance import ( apply_sqlite_provenance_schema, insert_extraction_run, latest_version_id_for_url, load_provenance_sidecar, persist_models, persist_sidecar_rows, utcnow, )
    from caselinker.storage.assertion_store import ( apply_assertion_schema, latest_run_id, load_assertions, read_case_assertions, read_disagreements, write_case_assertions, write_resolutions, )
except ImportError:
    from caselinker.storage.provenance import ( apply_sqlite_provenance_schema, insert_extraction_run, latest_version_id_for_url, load_provenance_sidecar, persist_models, persist_sidecar_rows, utcnow, )
    from caselinker.storage.assertion_store import ( apply_assertion_schema, latest_run_id, load_assertions, read_case_assertions, read_disagreements, write_case_assertions, write_resolutions, )


def _file_of(db_path: str) -> str:
    """The file behind a path or a ``file:...?mode=ro`` URI."""
    db_path = str(db_path)
    return db_path[5:].split("?", 1)[0] if db_path.startswith("file:") else db_path


def get_connection(db_path: str, encryption_key: Optional[str] = None):
    """Get database connection. A ``file:...?mode=ro`` URI opens the file read-only."""
    if str(db_path).startswith("file:"):
        return sqlite3.connect(db_path, uri=True)
    return sqlite3.connect(db_path)


class CaseStorage:
    """
    Case Database Storage
    
    Stores processed case data in "rawish" format - preserves original structure 
    along with normalized fields. Designed for quick retrieval and lookups.
    Similar cases stored close together for efficient access.
    """
    
    def __init__(self, db_path: str = "caselinker.db", encryption_key: Optional[str] = None):
        """
        Initialize case storage.
        
        Args:
            db_path: Path to SQLite database file
            encryption_key: Deprecated (kept for backward compatibility)
        """
        self.db_path = db_path
        self.init_database()

    @classmethod
    def read_only(cls, db_path: str) -> "CaseStorage":
        """Storage over an existing file opened with SQLite ``mode=ro``: no schema setup, no writes.
        Used by the AfH numbers, which must never change their input database."""
        obj = cls.__new__(cls)
        obj.db_path = f"file:{Path(db_path).resolve()}?mode=ro"
        return obj
    
    def init_database(self):
        """
        Initialize database tables.
        Creates tables for storing case data in rawish format.
        """
        conn = get_connection(self.db_path)
        cursor = conn.cursor()
        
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
                platforms_used TEXT,  -- JSON array
                severity_indicators TEXT,     -- JSON array
                case_topics TEXT,             -- JSON array
                tags TEXT,                    -- JSON array (reserved for future AI features)
                notes TEXT,                    -- Reserved for future AI features
                raw_data TEXT,                -- JSON - original ingestion batch (includes case_text)
                extracted_features TEXT,      -- JSON - structured fields only (see case_storage_utils.slim_extracted_features_for_storage)
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                document_version_id TEXT,     -- nullable provenance link
                extraction_run_id TEXT        -- nullable extraction_runs link
            )
        ''')
        
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_source ON cases(source)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_date_start ON cases(date_start)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_case_topics ON cases(case_topics)')
        # Backward-compatible migration for pre-existing SQLite databases.
        try:
            cursor.execute('ALTER TABLE cases ADD COLUMN source_url TEXT')
        except sqlite3.OperationalError:
            pass
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_cases_source_url ON cases(source_url)')
        apply_sqlite_provenance_schema(cursor)
        apply_assertion_schema(cursor, "sqlite")
        apply_fingerprint_schema(cursor, "sqlite")
        document_store.apply_document_schema(cursor)
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS victim_demographics (
                case_id TEXT,
                age_range TEXT,
                region TEXT,
                anonymized_id TEXT,
                FOREIGN KEY (case_id) REFERENCES cases(id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS perpetrator_demographics (
                case_id TEXT,
                age_range TEXT,
                region TEXT,
                anonymized_id TEXT,
                previous_conviction TEXT,  -- JSON
                FOREIGN KEY (case_id) REFERENCES cases(id)
            )
        ''')
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS prosecution_outcomes (
                case_id TEXT,
                status TEXT,
                charges TEXT,
                sentences TEXT,
                FOREIGN KEY (case_id) REFERENCES cases(id)
            )
        ''')
        
        # Legacy table kept for migrations/clear scripts. Full analysis blobs are no
        # longer written here (too large for Postgres). Cluster cache lives in
        # cluster_groups_slim only.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS precomputed_clusters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
        # Pre-built /api/technology-revolver payload (fast cold start after first compute)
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
        conn.close()
    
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
        try:
            if conn is None:
                conn = get_connection(self.db_path)
            cursor = conn.cursor()

            date_range = case.get('date_range', {})
            date_start = date_range.get('start') if isinstance(date_range, dict) else None
            date_end = date_range.get('end') if isinstance(date_range, dict) else None
            
            # Check if case already exists to preserve created_at timestamp and prevent conflicts
            case_id = case.get('id')
            cursor.execute(
                'SELECT created_at, raw_data, document_version_id, extraction_run_id '
                'FROM cases WHERE id = ?',
                (case_id,),
            )
            existing_case = cursor.fetchone()
            
            # Use consistent ISO format for timestamps
            current_time = datetime.now().isoformat()
            
            existing_document_version_id = None
            existing_extraction_run_id = None
            if existing_case:
                existing_created_at = existing_case[0]
                existing_raw_data_json = existing_case[1]
                if len(existing_case) > 2:
                    existing_document_version_id = existing_case[2]
                    existing_extraction_run_id = existing_case[3]
                
                # Check if this is from a different source file (conflict detection)
                new_source_file = None
                if isinstance(case.get('raw_data'), dict):
                    new_source_file = case.get('raw_data', {}).get('source_file')
                elif isinstance(case.get('raw_data'), str):
                    try:
                        new_source_file = json.loads(case.get('raw_data', '{}')).get('source_file')
                    except:
                        pass
                
                existing_source_file = None
                if existing_raw_data_json:
                    try:
                        existing_raw_data = json.loads(existing_raw_data_json)
                        existing_source_file = existing_raw_data.get('source_file')
                    except:
                        pass
                
                if new_source_file and existing_source_file and new_source_file != existing_source_file:
                    print(f"❌ Case ID collision for {case_id}")
                    print(f"   Existing case from: {existing_source_file}")
                    print(f"   Refused case from: {new_source_file}")
                    raise CaseIdCollision(case_id, existing_source_file, new_source_file)
                else:
                    # Case exists from same source: preserve original created_at, update updated_at
                    created_at = existing_created_at
                    updated_at = current_time  # Update timestamp since we're modifying existing case
            else:
                # New case: use created_at from case dict if provided, otherwise use current time
                created_at = case.get('created_at') or current_time
                # For new cases, updated_at should equal created_at (we're not updating, just creating)
                updated_at = case.get('updated_at') or created_at

            document_version_id = case.get('document_version_id') or existing_document_version_id
            extraction_run_id = case.get('extraction_run_id') or existing_extraction_run_id
            
            cursor.execute('''
                INSERT OR REPLACE INTO cases (
                    id, source, source_url, date_start, date_end, victim_count, perpetrator_count,
                    relationship_to_victim, platforms_used,
                    severity_indicators, case_topics, tags, notes,
                    raw_data, extracted_features, created_at, updated_at,
                    document_version_id, extraction_run_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                case_id,
                case.get('source', 'unknown'),
                case.get('source_url') or (case.get('raw_data', {}) if isinstance(case.get('raw_data'), dict) else {}).get('source_url'),
                date_start,
                date_end,
                case.get('victim_count'),
                None,  # perpetrator_count (deprecated, use perpetrator_age instead)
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
            cursor.execute('DELETE FROM victim_demographics WHERE case_id = ?', (case_id,))
            cursor.execute('DELETE FROM perpetrator_demographics WHERE case_id = ?', (case_id,))
            cursor.execute('DELETE FROM prosecution_outcomes WHERE case_id = ?', (case_id,))

            case_demo = case.get('case_demographics') or case.get('victim_demographics')  # Support both for backward compatibility
            if case_demo and isinstance(case_demo, dict):
                # Store age_range as JSON string (can be dict with min/max or list)
                age_range_str = None
                if case_demo.get('age_range'):
                    age_range_str = json.dumps(case_demo.get('age_range'))
                elif case_demo.get('ages'):
                    # Create age_range from ages list
                    ages = case_demo.get('ages', [])
                    if ages:
                        age_range_str = json.dumps({'min': min(ages), 'max': max(ages)})
                
                cursor.execute('''
                    INSERT OR REPLACE INTO victim_demographics 
                    (case_id, age_range, region, anonymized_id)
                    VALUES (?, ?, ?, ?)
                ''', (
                    case.get('id'),
                    age_range_str,
                    case_demo.get('region'),
                    None,  # anonymized_id (not extracted)
                ))
            
            # Store perpetrator demographics (new format: age, is_registered)
            perp_age = case.get('perpetrator_age')
            perp_registered = case.get('perpetrator_registered_sex_offender', False)
            perp_demo = case.get('perpetrator_demographics')
            
            if perp_age is not None or perp_registered or perp_demo:
                # Create age_range from age
                age_range_str = None
                if perp_age is not None:
                    age_range_str = json.dumps({'min': perp_age, 'max': perp_age})
                elif perp_demo and isinstance(perp_demo, dict) and perp_demo.get('age'):
                    age = perp_demo.get('age')
                    age_range_str = json.dumps({'min': age, 'max': age})
                
                prev_conviction = case.get('previous_conviction') or (perp_demo.get('previous_conviction') if isinstance(perp_demo, dict) else None)
                
                cursor.execute('''
                    INSERT OR REPLACE INTO perpetrator_demographics 
                    (case_id, age_range, region, anonymized_id, previous_conviction)
                    VALUES (?, ?, ?, ?, ?)
                ''', (
                    case.get('id'),
                    age_range_str,
                    None,  # region (not extracted)
                    None,  # anonymized_id (not extracted)
                    json.dumps(prev_conviction) if prev_conviction else None,
                ))
            
            prosecution = case.get('prosecution_outcome')
            if prosecution and isinstance(prosecution, dict):
                # Map new format to old format for backward compatibility
                status = prosecution.get('booking_status') or prosecution.get('status')
                charges = prosecution.get('charges', [])
                # Convert charges list to old format if needed
                charges_str = json.dumps(charges)
                
                sentences = prosecution.get('sentences', [])
                if isinstance(sentences, str):
                    sentences = [sentences] if sentences.strip() else []
                cursor.execute('''
                    INSERT OR REPLACE INTO prosecution_outcomes 
                    (case_id, status, charges, sentences)
                    VALUES (?, ?, ?, ?)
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
                    dialect="sqlite",
                )
            write_case_fingerprint(cursor, case, "sqlite")

            if own:
                conn.commit()
            return True

        except CaseIdCollision:
            if own and conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        except Exception as e:
            print(f"Error storing case: {e}")
            if own and conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            return False
        finally:
            if own and conn is not None:
                conn.close()
    
    def load_fingerprint_index(self):
        """Every stored id, and the fingerprint map. Read-only."""
        conn = get_connection(self.db_path)
        try:
            return load_fingerprint_index(conn.cursor(), "sqlite")
        finally:
            conn.close()

    def fingerprint_rows(self) -> List[Dict[str, str]]:
        conn = get_connection(self.db_path)
        try:
            return fingerprint_rows(conn.cursor())
        finally:
            conn.close()

    def backfill_fingerprints(self) -> Dict[str, Any]:
        """Map every current id. Does not change any case id."""
        conn = get_connection(self.db_path)
        try:
            report = backfill_fingerprints(conn.cursor(), "sqlite")
            conn.commit()
            return report
        finally:
            conn.close()

    def store_cases(self, cases: List[Dict[str, Any]]) -> int:
        """
        Store multiple cases in the database.
        
        Args:
            cases: List of case dictionaries
            
        Returns:
            Number of successfully stored cases
        """
        stored_count = 0
        for case in cases:
            if self.store_case(case):
                stored_count += 1
        return stored_count

    def store_document_cases(self, cases: List[Dict[str, Any]], left_out: Optional[List[str]] = None) -> int:
        """Store cases read from filings (``storage.document_store``), all or none."""
        conn = get_connection(self.db_path)
        try:
            stored = document_store.write_document_cases(conn.cursor(), cases, "sqlite", left_out)
            conn.commit()
            return stored
        finally:
            conn.close()

    def _read_documents(self, read, missing):
        conn = get_connection(self.db_path)
        try:
            return read(conn.cursor())
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):  # a file opened read-only that predates these tables
                return missing
            raise
        finally:
            conn.close()

    def get_document_cases(self, ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_cases(cursor, "sqlite", ids), [])

    def get_document_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        return self._read_documents(lambda cursor: document_store.read_document_case(cursor, case_id, "sqlite"), None)

    def get_document_sequences(self) -> List[Dict[str, Any]]:
        return self._read_documents(document_store.read_document_sequences, [])

    def count_wording(self) -> Dict[str, Any]:
        """What releases and court filings call child sexual abuse material."""
        return {
            "press": self._read_documents(lambda cursor: document_store.count_release_wording(cursor, "sqlite"), None),
            "pacer": self._read_documents(document_store.count_filing_wording, None),
        }

    def get_document_links(self) -> List[Dict[str, str]]:
        return self._read_documents(document_store.read_links, [])

    def count_document_values(self) -> int:
        return self._read_documents(document_store.count_values, 0)

    def persist_provenance_models(self, document, version) -> Tuple[str, str]:
        """Insert one source document + version. Idempotent for identical rows."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            ids = persist_models(cursor, document, version, dialect="sqlite")
            conn.commit()
            return ids
        finally:
            conn.close()

    def import_provenance_sidecar(self, sidecar_path) -> int:
        """Load a scrape sidecar into source_documents / source_document_versions."""
        rows = load_provenance_sidecar(sidecar_path)
        if not rows:
            return 0
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            persist_sidecar_rows(cursor, rows, dialect="sqlite")
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def get_document_version_id_for_url(self, url: str) -> Optional[str]:
        """Latest version_id for a canonicalized URL, or None."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            return latest_version_id_for_url(cursor, url, dialect="sqlite")
        finally:
            conn.close()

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
        conn = get_connection(self.db_path)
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
                dialect="sqlite",
                pins=pins,
            )
            conn.commit()
            return run_id
        finally:
            conn.close()
    
    def extraction_run_started_at(self, run_id: str) -> Optional[str]:
        """UTC timestamp stored on extraction_runs.started_at, or None."""
        if not run_id:
            return None
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT started_at FROM extraction_runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            return None if row is None else row[0]
        finally:
            conn.close()

    def count_assertion_feature_values(self, excluded_roles) -> Dict[str, int]:
        """Distinct asserted values per field in each case's current run (feature count)."""
        from caselinker.storage.assertion_store import count_assertion_feature_values
        conn = get_connection(self.db_path)
        try:
            return count_assertion_feature_values(conn.cursor(), excluded_roles, dialect="sqlite")
        finally:
            conn.close()

    def get_case_assertions(self, case_id: str, field: Optional[str] = None) -> Dict[str, Any]:
        """Per-method assertions and the latest resolutions for one case (3.0)."""
        conn = get_connection(self.db_path)
        try:
            return read_case_assertions(conn.cursor(), case_id, field=field, dialect="sqlite")
        finally:
            conn.close()

    def get_field_disagreements(
        self, field: Optional[str] = None, status: Optional[str] = None, limit: int = 50, offset: int = 0
    ) -> Dict[str, Any]:
        """Cases whose latest resolution is needs_review / disagreement / partial."""
        conn = get_connection(self.db_path)
        try:
            return read_disagreements(
                conn.cursor(), field=field, status=status, limit=limit, offset=offset, dialect="sqlite"
            )
        finally:
            conn.close()

    def load_case_assertions(self, case_id: str) -> Tuple[Optional[str], List[Dict[str, Any]]]:
        """(current run_id, assertions) as resolution inputs."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            run_id = latest_run_id(cursor, case_id, "sqlite")
            return run_id, load_assertions(cursor, case_id, run_id=run_id, dialect="sqlite")
        finally:
            conn.close()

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
        conn = _conn if _conn is not None else get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            if new_assertions:
                write_case_assertions(cursor, case_id=case_id, run_id=run_id, assertions=new_assertions,
                                      resolutions=resolutions, dialect="sqlite")
            else:
                write_resolutions(cursor, case_id=case_id, run_id=run_id, resolutions=resolutions, dialect="sqlite")
            if own:
                conn.commit()
        finally:
            if own:
                conn.close()

    def apply_reresolve_batch(self, items: List[Dict[str, Any]]) -> int:
        """Write re-resolution rows for many cases in one transaction.

        Each item has case_id, run_id, resolutions, and optionally new_assertions and case.
        The case dict is the legacy re-derive and must not itself carry resolutions.
        """
        conn = get_connection(self.db_path)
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
            conn.rollback()
            raise
        finally:
            conn.close()
    
    def get_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve a single case by ID.
        
        Args:
            case_id: Case identifier
            
        Returns:
            Case dictionary or None if not found
        """
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('SELECT * FROM cases WHERE id = ?', (case_id,))
            row = cursor.fetchone()
            
            if not row:
                conn.close()
                return self.get_document_case(case_id)
            
            columns = [desc[0] for desc in cursor.description]
            case_dict = dict(zip(columns, row))
            
            # Parse JSON fields
            for json_field in ['platforms_used', 'severity_indicators', 'case_topics',
                             'tags', 'raw_data', 'extracted_features']:
                if case_dict.get(json_field):
                    try:
                        case_dict[json_field] = json.loads(case_dict[json_field])
                    except (json.JSONDecodeError, TypeError):
                        # Keep original value if JSON parsing fails
                        pass
            if not case_dict.get('source_url'):
                rd = case_dict.get('raw_data')
                if isinstance(rd, dict):
                    rd_url = rd.get('source_url')
                    if isinstance(rd_url, str) and rd_url.strip():
                        case_dict['source_url'] = rd_url.strip()
            
            # Get related data
            cursor.execute('SELECT * FROM victim_demographics WHERE case_id = ?', (case_id,))
            victim_rows = cursor.fetchall()
            if victim_rows:
                victim_cols = [desc[0] for desc in cursor.description]
                case_dict['victim_demographics'] = [dict(zip(victim_cols, row)) for row in victim_rows]
            
            cursor.execute('SELECT * FROM perpetrator_demographics WHERE case_id = ?', (case_id,))
            perp_rows = cursor.fetchall()
            if perp_rows:
                perp_cols = [desc[0] for desc in cursor.description]
                case_dict['perpetrator_demographics'] = [dict(zip(perp_cols, row)) for row in perp_rows]
            
            cursor.execute('SELECT * FROM prosecution_outcomes WHERE case_id = ?', (case_id,))
            prosecution_rows = cursor.fetchall()
            if prosecution_rows:
                prosecution_cols = [desc[0] for desc in cursor.description]
                case_dict['prosecution_outcomes'] = [dict(zip(prosecution_cols, row)) for row in prosecution_rows]
            
            # Reconstruct date_range - always create it, even if dates are None
            # This ensures the frontend always has a date_range object to work with
            case_dict['date_range'] = {
                'start': case_dict.get('date_start'),
                'end': case_dict.get('date_end')
            }
            
            merge_extracted_feature_fields(case_dict)

            # Also merge prosecution_outcome from prosecution_outcomes table if not already merged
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
            linked = document_store.read_press_links(cursor, case_id, "sqlite")
            if linked:
                case_dict['linked_cases'] = linked
            
            conn.close()
            return case_dict
            
        except Exception as e:
            print(f"Error retrieving case: {e}")
            return None
    
    def list_source_url_rows(self) -> List[Dict[str, str]]:
        """Slim ``id``, ``source``, ``source_url`` rows. No raw text."""
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source, source_url
                FROM cases
                WHERE source_url IS NOT NULL AND TRIM(source_url) != ''
                """
            )
            return [
                {"id": row[0] or "", "source": row[1] or "", "source_url": row[2] or ""}
                for row in cursor.fetchall()
            ]
        finally:
            conn.close()

    def get_source_date_rows(self) -> List[Tuple[str, Optional[str], Optional[str]]]:
        """(id, source, date_start) for every case; feeds /api/sources-stats."""
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute('SELECT id, source, date_start FROM cases')
            rows = [(r[0], r[1], r[2]) for r in cursor.fetchall()]
            conn.close()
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
        conn = get_connection(self.db_path)
        try:
            return conn.cursor().execute('SELECT COUNT(*) FROM cases').fetchone()[0]
        finally:
            conn.close()

    def get_cases_last_updated(self) -> Optional[str]:
        """Latest updated_at timestamp across stored cases (fast query for cache invalidation)."""
        conn = get_connection(self.db_path)
        try:
            row = conn.cursor().execute('SELECT MAX(updated_at) FROM cases').fetchone()
            val = row[0] if row else None
            return val.isoformat() if hasattr(val, 'isoformat') else (str(val) if val is not None else None)
        finally:
            conn.close()
    
    def get_all_cases(self, include_raw_data: bool = True) -> List[Dict[str, Any]]:
        """
        Retrieve all cases from the database.
        
        Args:
            include_raw_data: If False, exclude raw_data field to reduce payload size
        
        Returns:
            List of case dictionaries
        """
        try:
            # Check if database file exists
            db_path_obj = Path(_file_of(self.db_path))
            if not db_path_obj.exists():
                print(f"⚠️  Database file not found: {self.db_path}")
                return []
            
            # Check file size - if it's very small, might be empty or corrupted
            file_size = db_path_obj.stat().st_size
            if file_size < 1000:  # Less than 1KB is suspicious
                print(f"⚠️  Database file is very small ({file_size} bytes) - might be empty")
            
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            
            # Single query to get all cases - much faster than N+1 queries
            # Optimize: Only select raw_data if include_raw_data is True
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
                # Exclude raw_data from query for faster loading (saves 10-50KB per case)
                cursor.execute('''
                    SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                           source_url,
                           relationship_to_victim, platforms_used,
                           severity_indicators, case_topics, tags, notes,
                           '' as raw_data, extracted_features, created_at, updated_at
                    FROM cases
                    ORDER BY date_start, id
                ''')
            
            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            
            # Get all related data in bulk queries
            case_ids = [row[0] for row in rows]
            if not case_ids:
                conn.close()
                return []
            
            # Bulk fetch victim demographics
            placeholders = ','.join(['?'] * len(case_ids))
            cursor.execute(f'SELECT * FROM victim_demographics WHERE case_id IN ({placeholders})', case_ids)
            victim_data = {}
            for row in cursor.fetchall():
                victim_cols = [desc[0] for desc in cursor.description]
                case_id = dict(zip(victim_cols, row))['case_id']
                if case_id not in victim_data:
                    victim_data[case_id] = []
                victim_data[case_id].append(dict(zip(victim_cols, row)))
            
            # Bulk fetch perpetrator demographics
            cursor.execute(f'SELECT * FROM perpetrator_demographics WHERE case_id IN ({placeholders})', case_ids)
            perp_data = {}
            for row in cursor.fetchall():
                perp_cols = [desc[0] for desc in cursor.description]
                case_id = dict(zip(perp_cols, row))['case_id']
                if case_id not in perp_data:
                    perp_data[case_id] = []
                perp_data[case_id].append(dict(zip(perp_cols, row)))
            
            # Bulk fetch prosecution outcomes
            cursor.execute(f'SELECT * FROM prosecution_outcomes WHERE case_id IN ({placeholders})', case_ids)
            prosecution_data = {}
            for row in cursor.fetchall():
                prosecution_cols = [desc[0] for desc in cursor.description]
                case_id = dict(zip(prosecution_cols, row))['case_id']
                if case_id not in prosecution_data:
                    prosecution_data[case_id] = []
                prosecution_data[case_id].append(dict(zip(prosecution_cols, row)))
            
            conn.close()
            
            # Build case dictionaries
            cases = []
            for row in rows:
                case_dict = dict(zip(columns, row))
                
                # Parse JSON fields (skip raw_data if empty string from optimized query)
                for json_field in ['platforms_used', 'severity_indicators', 'case_topics', 'tags',
                                 'raw_data', 'extracted_features']:
                    if case_dict.get(json_field):
                        # Skip parsing if raw_data is empty string (from optimized query)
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
            raise  # an empty list would read as an empty database

    def get_cases_by_ids(self, case_ids: List[str], include_raw_data: bool = False) -> List[Dict[str, Any]]:
        """Load specific cases by id (same shape as get_all_cases). Preserves input id order."""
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
        if not Path(_file_of(self.db_path)).exists():
            raise FileNotFoundError("Case database is unavailable")
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            placeholders = ",".join(["?"] * len(ordered_unique))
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
            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            if not rows:
                return []
            found_ids = [row[0] for row in rows]
            ph2 = ",".join(["?"] * len(found_ids))
            cursor.execute(
                f"SELECT * FROM victim_demographics WHERE case_id IN ({ph2})", found_ids
            )
            victim_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                victim_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(victim_cols, row))
                cid = rec["case_id"]
                victim_data.setdefault(cid, []).append(rec)
            cursor.execute(
                f"SELECT * FROM perpetrator_demographics WHERE case_id IN ({ph2})", found_ids
            )
            perp_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                perp_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(perp_cols, row))
                cid = rec["case_id"]
                perp_data.setdefault(cid, []).append(rec)
            cursor.execute(
                f"SELECT * FROM prosecution_outcomes WHERE case_id IN ({ph2})", found_ids
            )
            prosecution_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                prosecution_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(prosecution_cols, row))
                cid = rec["case_id"]
                prosecution_data.setdefault(cid, []).append(rec)
            cases: List[Dict[str, Any]] = []
            for row in rows:
                case_dict = dict(zip(columns, row))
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
            conn.close()

    def get_ontology_lookup_rows(self) -> List[Dict[str, Any]]:
        """
        Minimal case rows for Ontology & Graphs Find-cases.

        Avoids get_all_cases demographics/prosecution joins and full feature merge —
        only id, source, platforms_used, agencies_involved, organizations.
        """
        try:
            db_path_obj = Path(_file_of(self.db_path))
            if not db_path_obj.exists():
                return []
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source, platforms_used, extracted_features
                FROM cases
                ORDER BY id
                """
            )
            rows = cursor.fetchall()
            conn.close()
            out: List[Dict[str, Any]] = []
            for cid, source, platforms_used, extracted_features in rows:
                platforms = platforms_used
                if isinstance(platforms, str):
                    try:
                        platforms = json.loads(platforms)
                    except (json.JSONDecodeError, TypeError):
                        platforms = []
                if not isinstance(platforms, list):
                    platforms = []
                feats = extracted_features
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
                        "id": cid,
                        "source": source or "",
                        "platforms_used": platforms,
                        "agencies_involved": agencies,
                        "organizations": organizations,
                    }
                )
            return out
        except Exception as e:
            print(f"Error get_ontology_lookup_rows: {e}")
            return []

    def get_cases_slim_chunk(self, offset: int, limit: int) -> List[Dict[str, Any]]:
        """Page through cases without raw_data."""
        offset = max(0, int(offset))
        limit = max(1, min(int(limit), 500))
        if not Path(_file_of(self.db_path)).exists():
            raise FileNotFoundError("Case database is unavailable")
        conn = get_connection(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, source, date_start, date_end, victim_count, perpetrator_count,
                       source_url,
                       relationship_to_victim, platforms_used,
                       severity_indicators, case_topics, tags, notes,
                       '' as raw_data, extracted_features, created_at, updated_at
                FROM cases
                ORDER BY date_start, id
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            )
            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()
            if not rows:
                return []
            case_ids = [dict(zip(columns, row))["id"] for row in rows]
            ph = ",".join(["?"] * len(case_ids))
            cursor.execute(
                f"SELECT * FROM victim_demographics WHERE case_id IN ({ph})", case_ids
            )
            victim_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                victim_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(victim_cols, row))
                cid = rec["case_id"]
                victim_data.setdefault(cid, []).append(rec)
            cursor.execute(
                f"SELECT * FROM perpetrator_demographics WHERE case_id IN ({ph})", case_ids
            )
            perp_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                perp_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(perp_cols, row))
                cid = rec["case_id"]
                perp_data.setdefault(cid, []).append(rec)
            cursor.execute(
                f"SELECT * FROM prosecution_outcomes WHERE case_id IN ({ph})", case_ids
            )
            prosecution_data: Dict[str, List] = {}
            for row in cursor.fetchall():
                prosecution_cols = [desc[0] for desc in cursor.description]
                rec = dict(zip(prosecution_cols, row))
                cid = rec["case_id"]
                prosecution_data.setdefault(cid, []).append(rec)
            cases: List[Dict[str, Any]] = []
            for row in rows:
                case_dict = dict(zip(columns, row))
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
            conn.close()

    def search_cases(self, query: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Search cases based on criteria.
        
        Args:
            query: Dictionary with search criteria (source, date_range, etc.)
            
        Returns:
            List of matching case dictionaries
        """
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            
            conditions = []
            params = []
            
            if query.get('source'):
                conditions.append('source = ?')
                params.append(query['source'])
            
            if query.get('date_start'):
                conditions.append('date_start >= ?')
                params.append(query['date_start'])
            
            if query.get('date_end'):
                conditions.append('date_start <= ?')
                params.append(query['date_end'])
            
            where_clause = ' AND '.join(conditions) if conditions else '1=1'
            
            cursor.execute(f'SELECT id FROM cases WHERE {where_clause} ORDER BY date_start', params)
            case_ids = [row[0] for row in cursor.fetchall()]
            
            conn.close()
            
            cases = []
            for case_id in case_ids:
                case = self.get_case(case_id)
                if case:
                    cases.append(case)
            
            return cases
            
        except Exception as e:
            print(f"Error searching cases: {e}")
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
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO cluster_groups_slim (case_count, data)
                VALUES (?, ?)
            ''', (case_count, dumps_json_safe(slim)))
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"Error storing cluster groups slim: {e}")
            return False

    def get_cluster_groups_slim(self, case_count: int) -> Optional[List[Dict[str, Any]]]:
        """Fetch slimmed cluster groups - small payload, fast."""
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute('SELECT data FROM cluster_groups_slim WHERE case_count = ?', (case_count,))
            row = cursor.fetchone()
            conn.close()
            if row:
                try:
                    import orjson
                    return orjson.loads(row[0])
                except ImportError:
                    return json.loads(row[0])
            return None
        except Exception as e:
            return None

    def store_technology_revolver_slim(self, payload: Dict[str, Any], case_count: int) -> bool:
        """Persist technology revolver JSON for fast GET when case_count matches."""
        storable = {k: v for k, v in payload.items() if k not in ("cached", "source")}
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO technology_revolver_slim (case_count, data)
                VALUES (?, ?)
                """,
                (case_count, dumps_json_safe(storable)),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"Error storing technology_revolver_slim: {e}")
            return False

    def get_technology_revolver_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted technology revolver payload if row exists for this case count."""
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT data FROM technology_revolver_slim WHERE case_count = ?",
                (case_count,),
            )
            row = cursor.fetchone()
            conn.close()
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
            return None

    def store_automated_analysis_slim(self, analysis: Dict[str, Any], case_count: int) -> bool:
        """Persist slim automated-analysis payload (IDs-only groups + top triaged + insights)."""
        if not isinstance(analysis, dict):
            return False
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR REPLACE INTO automated_analysis_slim (case_count, data)
                VALUES (?, ?)
                """,
                (case_count, dumps_json_safe(analysis)),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"Error storing automated_analysis_slim: {e}")
            return False

    def get_automated_analysis_slim(self, case_count: int) -> Optional[Dict[str, Any]]:
        """Load persisted slim automated analysis if row exists for this case count."""
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT data FROM automated_analysis_slim WHERE case_count = ?",
                (case_count,),
            )
            row = cursor.fetchone()
            conn.close()
            if not row:
                return None
            try:
                import orjson

                data = orjson.loads(row[0])
            except ImportError:
                data = json.loads(row[0])
            return data if isinstance(data, dict) else None
        except Exception as e:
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
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM precomputed_clusters WHERE case_count = ?",
                (case_count,),
            )
            conn.commit()
            conn.close()
        except Exception as e:
            print(f"Warning clearing legacy precomputed_clusters row: {e}")

        ok = self.store_cluster_groups_slim(case_groups, case_count)
        if not ok:
            print("Error storing precomputed clusters: slim write failed")
        return ok

    def clear_precomputed_clusters(self):
        """Clear legacy full-blob table and slim analysis/cluster caches."""
        try:
            conn = get_connection(self.db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM precomputed_clusters")
            cursor.execute("DELETE FROM cluster_groups_slim")
            cursor.execute("DELETE FROM automated_analysis_slim")
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"Error clearing precomputed clusters: {e}")
            return False


