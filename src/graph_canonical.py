"""Lock-test graph canonicalizer, shared with signing.

Clock literals and the per-run id are frozen. Blank nodes are renamed by
rdflib's canonical graph. The case id is replaced only for the signing
digest; the stored Turtle keeps the real id.
"""

from __future__ import annotations

import hashlib
import re

from rdflib import Graph, Literal
from rdflib.compare import to_canonical_graph

_CLOCK = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
)
_RUN = re.compile(r"run_[0-9a-f]{32}")
CASE_PLACEHOLDER = "CASE"


def canonical_graph(turtle: str) -> str:
    """Sorted N-Triples. Clock literals and the per-run id are frozen."""
    turtle = _RUN.sub("RUN", turtle)
    graph = Graph()
    graph.parse(data=turtle, format="turtle")
    frozen = Graph()
    for subject, predicate, obj in graph:
        if isinstance(obj, Literal) and _CLOCK.search(str(obj)):
            obj = Literal("TIME")
        frozen.add((subject, predicate, obj))
    canonical = to_canonical_graph(frozen)
    text = canonical.serialize(format="nt")
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    lines = sorted(line.strip() for line in text.splitlines() if line.strip())
    return "\n".join(lines) + "\n"


def signing_canonical(turtle: str, case_id: str) -> str:
    """Canonical N-Triples with the case id replaced. Signing only."""
    text = canonical_graph(turtle)
    if case_id:
        text = text.replace(case_id, CASE_PLACEHOLDER)
    return text


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
