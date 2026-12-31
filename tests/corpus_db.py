"""Read-only helpers for tests that need specific cases from the local corpus.

A fresh `caselinker serve` creates an empty `caselinker.db`. Tests that pin
corpus numbers must skip when the case they ask for is absent, not when the
file happens to exist.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

import pytest


def has_case(db: Path, case_id: str) -> bool:
    """Return True if *case_id* is in the read-only `cases` table of *db*."""
    if not db.is_file():
        return False
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute("SELECT 1 FROM cases WHERE id = ?", (case_id,)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def require_cases(db: Path, case_ids: Iterable[str]) -> None:
    """Skip the calling test with a reason naming every missing case id."""
    wanted = list(case_ids)
    missing = [cid for cid in wanted if not has_case(db, cid)]
    if missing:
        state = "no local caselinker.db" if not db.is_file() else "local caselinker.db"
        pytest.skip(f"{state} is missing case(s): {', '.join(missing)}")
