"""
PostgreSQL storage

Postgres: the database of the live site. What it does is in ``case_storage_base``; this file adds the connection pool,
and the retry of a batch whose connection the server dropped.
"""

import os
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

import psycopg2
from psycopg2.pool import SimpleConnectionPool

from caselinker.storage.case_storage_base import CaseStorageBase, Dialect
from caselinker.storage.provenance import apply_postgres_provenance_schema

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


def _add_source_url_column(cursor: Any) -> None:
    # Looks first: ADD COLUMN IF NOT EXISTS would lock the table at every start.
    cursor.execute("""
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
    """)


POSTGRES = Dialect(
    name="postgres",
    placeholder="%s",
    counted_key="SERIAL PRIMARY KEY",
    detail_key="TEXT PRIMARY KEY",
    detail_reference=" ON DELETE CASCADE",
    apply_provenance_schema=apply_postgres_provenance_schema,
    add_source_url_column=_add_source_url_column,
)


class CaseStorage(CaseStorageBase):
    """Cases in the Postgres database that DATABASE_URL names."""

    dialect = POSTGRES

    def __init__(self, db_path: str = None, encryption_key: Optional[str] = None):
        """Both arguments are ignored. They are there so that both classes are called the same way."""
        if not os.getenv("DATABASE_URL"):
            raise ValueError("DATABASE_URL environment variable must be set for PostgreSQL storage")
        self.init_database()

    @classmethod
    def read_only(cls) -> "CaseStorage":
        """Storage over an existing database, for callers that only read: no schema setup."""
        return_connection(get_connection())   # raises when the database cannot be reached
        return cls.__new__(cls)

    @contextmanager
    def _connection(self):
        conn = get_connection()
        try:
            yield conn
        finally:
            return_connection(conn)   # the pool rolls back what was not committed

    def _store_batch(self, batch: List[Dict[str, Any]]) -> int:
        """
        A connection the server dropped mid-batch fails every case after it. Reconnect and store the batch
        again, an upsert by id.
        """
        conn = get_connection()
        try:
            stored = self._commit_case_batch(conn, conn.cursor(), batch)
            if not conn.closed or stored == len(batch):
                return stored
            print("  … connection dropped; reconnecting and retrying the batch")
            dropped, conn = conn, None
            get_pool().putconn(dropped, close=True)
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
                landed.update(row[0] for row in cursor.fetchall())
            conn.rollback()
            retry = [c for c in batch if c.get("id") not in landed]
            return len(batch) - len(retry) + self._commit_case_batch(conn, cursor, retry)
        finally:
            if conn is not None:
                return_connection(conn)
