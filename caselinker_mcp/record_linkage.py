"""Per-case record links. Local sqlite, read-only, one case at a time."""

from __future__ import annotations

from typing import Any, Optional

from caselinker.linkage.engine import PRECISION, links_for_case
from caselinker_mcp.paths import IN_CLONE, local_db


def record_links(case_id: str, *, limit: int = 20, db_path: Optional[str] = None) -> dict[str, Any]:
    """Candidates for one case. The full-corpus recall is the report script, not this call."""
    if not (case_id or "").strip():
        return {
            "error": "case_id is required",
            "write": False,
            "tool_kind": "READ",
            "precision": PRECISION,
        }
    from pathlib import Path
    # In a clone the engine finds the database, also from a worktree that has none of its own.
    path = Path(db_path) if db_path else None if IN_CLONE else local_db()
    return links_for_case(case_id.strip(), db_path=path, limit=limit)
