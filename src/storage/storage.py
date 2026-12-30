"""
storage

SQLite: the database of a local copy. What it does is in ``case_storage_base``; this file adds how the file is opened.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from caselinker.storage.case_storage_base import CaseStorageBase, Dialect
from caselinker.storage.provenance import apply_sqlite_provenance_schema


def _file_of(db_path: str) -> str:
    """The file behind a path or a ``file:...?mode=ro`` URI."""
    db_path = str(db_path)
    return db_path[5:].split("?", 1)[0] if db_path.startswith("file:") else db_path


def get_connection(db_path: str, encryption_key: Optional[str] = None):
    """Get database connection. A ``file:...?mode=ro`` URI opens the file read-only."""
    if str(db_path).startswith("file:"):
        return sqlite3.connect(db_path, uri=True)
    return sqlite3.connect(db_path)


def _add_source_url_column(cursor: Any) -> None:
    try:
        cursor.execute("ALTER TABLE cases ADD COLUMN source_url TEXT")
    except sqlite3.OperationalError:
        pass   # it is there


SQLITE = Dialect(
    name="sqlite",
    placeholder="?",
    counted_key="INTEGER PRIMARY KEY AUTOINCREMENT",
    detail_key="TEXT",
    detail_reference="",
    apply_provenance_schema=apply_sqlite_provenance_schema,
    add_source_url_column=_add_source_url_column,
)


class CaseStorage(CaseStorageBase):
    """Cases in a SQLite file."""

    dialect = SQLITE

    def __init__(self, db_path: str = "caselinker.db", encryption_key: Optional[str] = None):
        """``encryption_key`` is ignored and kept for older callers."""
        self.db_path = db_path
        self.init_database()

    @classmethod
    def read_only(cls, db_path: str) -> "CaseStorage":
        """Storage over an existing file opened with SQLite ``mode=ro``: no schema setup, no writes.
        Used by the AfH numbers, which must never change their input database."""
        obj = cls.__new__(cls)
        obj.db_path = f"file:{Path(db_path).resolve()}?mode=ro"
        return obj

    @contextmanager
    def _connection(self):
        conn = get_connection(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def _database_missing(self) -> bool:
        """Opening a file that is not there would create an empty one."""
        return not Path(_file_of(self.db_path)).exists()

    def _read_documents(self, read, missing=None):
        try:
            return super()._read_documents(read, missing)
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):   # a file opened read-only that predates these tables
                return missing
            raise
