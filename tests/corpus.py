"""Read-only helpers for tests that require cases from the local corpus database."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from pathlib import Path

import pytest


def missing_cases(db_path: Path, case_ids: Iterable[str]) -> list[str]:
    """Return case IDs absent from db_path, opening SQLite read-only."""
    ids = list(case_ids)
    if not db_path.is_file():
        return ids
    try:
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return ids
    try:
        found: set[str] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT id FROM cases WHERE id IN ({placeholders})", chunk
            ).fetchall()
            found.update(row[0] for row in rows)
    except sqlite3.Error:
        return ids
    finally:
        conn.close()
    return [cid for cid in ids if cid not in found]


def skip_unless_cases(db_path: Path, *case_ids: str) -> None:
    """Skip the current test if db_path is missing or lacks any required case ID."""
    if not db_path.is_file():
        pytest.skip(f"no local {db_path.name}")
    missing = missing_cases(db_path, case_ids)
    if missing:
        sample = ", ".join(missing[:3])
        extra = f" (+{len(missing) - 3} more)" if len(missing) > 3 else ""
        pytest.skip(f"{db_path.name} is missing required case(s): {sample}{extra}")
