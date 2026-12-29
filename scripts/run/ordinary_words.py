#!/usr/bin/env python3
"""Rebuild the list of ordinary words that court snippets may show (src/processing/court/ordinary_words.txt).

A word is on it when at least 5 press releases from at least 3 sources write it in small letters, so a handle
or a name typed in small letters never is. Reads the releases of a local database; writes only the list.

    python scripts/run/ordinary_words.py --db caselinker.db
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import Iterable, List, Tuple

OUT = Path(__file__).resolve().parents[2] / "src" / "processing" / "court" / "ordinary_words.txt"
RELEASES, SOURCES = 5, 3
_SMALL = re.compile(r"(?<![\w@#./'’-])[a-z]+(?:['’][a-z]+)?(?![\w@/])")


def words(releases: Iterable[Tuple[str, str]]) -> List[str]:
    """``releases`` yields (source, text)."""
    seen, sources = Counter(), defaultdict(set)
    for source, text in releases:
        for word in set(_SMALL.findall(text)):
            seen[word] += 1
            sources[word].add(source)
    return sorted(word for word, n in seen.items() if n >= RELEASES and len(sources[word]) >= SOURCES)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path("caselinker.db"))
    with closing(sqlite3.connect(parser.parse_args().db)) as db:
        found = words((source, (json.loads(raw or "{}") or {}).get("case_text") or "") for source, raw in db.execute("SELECT source, raw_data FROM cases"))
    OUT.write_text("\n".join(found) + "\n", encoding="utf-8")
    print(f"{len(found)} words -> {OUT}")


if __name__ == "__main__":
    main()
