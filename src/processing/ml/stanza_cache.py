"""What Stanza found in each text, saved between runs.

One SQLite file, one row per text. The key is a hash of the exact text and of the
Stanza version and models, so a changed text or a new Stanza is read again. A row
holds only the type and position of each entity, never the words, so the file
contains no names. ``CASELINKER_STANZA_CACHE`` moves the file; ``0`` turns it off.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence


def cache_path() -> Optional[str]:
    chosen = os.environ.get("CASELINKER_STANZA_CACHE", "").strip()
    if chosen.lower() in ("0", "false", "no", "off"):
        return None
    return chosen or str(Path(__file__).resolve().parents[3] / "stanza_cache.db")


class StanzaCache:
    """A cache that cannot be read or written is skipped, with one warning. It never stops a run."""

    def __init__(self, path: str, model: str) -> None:
        self._path = path
        self._model = model
        self._conn: Optional[sqlite3.Connection] = None
        try:
            self._conn = sqlite3.connect(path)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS stanza_cache (cache_key TEXT PRIMARY KEY, entities_json TEXT NOT NULL)"
            )
            self._conn.commit()
        except sqlite3.Error as exc:
            self._give_up(exc)

    def _give_up(self, exc: Exception) -> None:
        print(f"⚠️  Saved Stanza results not used ({self._path}): {exc}", file=sys.stderr)
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _key(self, text: str) -> str:
        return hashlib.sha256(json.dumps([self._model, text]).encode()).hexdigest()

    def get(self, texts: Sequence[str]) -> Dict[str, List[Any]]:
        """The saved entities of each text that has a row."""
        found: Dict[str, List[Any]] = {}
        for text in texts:
            if self._conn is None:
                break
            try:
                row = self._conn.execute(
                    "SELECT entities_json FROM stanza_cache WHERE cache_key = ?", (self._key(text),)
                ).fetchone()
                if row:
                    found[text] = [
                        SimpleNamespace(type=kind, start_char=start, end_char=end, text=text[start:end])
                        for kind, start, end in json.loads(row[0])
                    ]
            except sqlite3.Error as exc:
                self._give_up(exc)
            except (TypeError, ValueError):
                pass  # a damaged row: Stanza reads the text again and put() replaces the row
        return found

    def put(self, found: Dict[str, Sequence[Any]]) -> None:
        """Save the entities of each text, in one transaction."""
        if self._conn is None:
            return
        rows = [
            (self._key(text), json.dumps([[e.type, e.start_char, e.end_char] for e in entities]))
            for text, entities in found.items()
        ]
        try:
            with self._conn:
                self._conn.executemany("INSERT OR REPLACE INTO stanza_cache VALUES (?, ?)", rows)
        except sqlite3.Error as exc:
            self._give_up(exc)
