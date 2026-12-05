"""Redacted PDF → case snapshot. Source text is hashed. Clock fields are frozen."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

from rdflib import Graph, Literal
from rdflib.compare import to_canonical_graph

ROOT = Path(__file__).resolve().parents[2]
PDFS = ("SACSO_ICAC_All.pdf", "IADCI_ICAC_All.pdf", "LVMPD_ICAC_All.pdf")
FIXTURE = Path(__file__).resolve().parent / "pdf_pipeline.json"
CORPUS_DB = (ROOT / "caselinker.db").resolve()

DROP_KEYS = {"created_at", "updated_at"}
HASH_KEYS = {"case_text", "extracted_text", "quote", "context", "span_text", "notes", "sentence"}
# list(set(...)) follows the process hash seed. The snapshot sorts those lists.
SORT_KEYS = {
    "case_topics",
    "topic_vector",
    "severity_indicators",
    "severity_vector",
    "severity_phrases",
}
_CLOCK = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"
)
_RUN = re.compile(r"run_[0-9a-f]{32}")
_mask = None


def missing_sample_pdfs() -> list[str]:
    return [name for name in PDFS if not (ROOT / name).is_file()]


def _people_mask():
    global _mask
    if _mask is None:
        path = ROOT / "src" / "processing" / "field_assertions" / "people_mask.py"
        spec = importlib.util.spec_from_file_location("pdf_case_people_mask", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        _mask = module
    return _mask


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def banned_fragments(case: dict) -> list[str]:
    text = case.get("case_text") or ""
    raw = case.get("raw_data")
    if not text and isinstance(raw, dict):
        text = raw.get("case_text") or ""
    found = []
    for pair in case.get("person_spans") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        start, end = pair
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if not (0 <= start < end <= len(text)):
            continue
        frag = text[start:end].strip()
        if len(frag) >= 3:
            found.append(frag)
    return found


def _unsafe(text: str, key, banned: list[str]) -> bool:
    if key in HASH_KEYS or len(text) >= 80:
        return True
    if any(frag in text for frag in banned):
        return True
    return bool(_people_mask().person_spans(text, ()))


def redact(obj, banned: list[str], key=None):
    if isinstance(obj, dict):
        return {
            name: redact(value, banned, name)
            for name, value in sorted(obj.items())
            if name not in DROP_KEYS
        }
    if isinstance(obj, list):
        items = [redact(value, banned, key) for value in obj]
        if key in SORT_KEYS and all(isinstance(item, str) for item in items):
            items = sorted(items)
        if key == "ages" and items and all(isinstance(item, (int, float)) for item in items):
            items = sorted(items)
        return items
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, str):
        if key == "extraction_run_id":
            return "RUN"
        return _sha(obj) if _unsafe(obj, key, banned) else obj
    return obj


def _sort_gate_logs(case: dict) -> dict:
    """The gate log follows input order. Stored agency lists are left as the pipeline wrote them."""
    features = case.get("ml_features")
    if not isinstance(features, dict):
        return case
    gate = features.get("agency_context_gate")
    if not isinstance(gate, dict):
        return case
    for key in ("kept", "rejected", "review", "relabeled"):
        rows = gate.get(key)
        if isinstance(rows, list):
            rows.sort(key=lambda row: json.dumps(row, sort_keys=True, default=str))
    return case


def redact_case(case: dict) -> dict:
    return _sort_gate_logs(redact(case, banned_fragments(case)))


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


def assert_no_span_text(payload: str, cases: list[dict]) -> None:
    for case in cases:
        for frag in banned_fragments(case):
            if frag in payload:
                raise AssertionError(f"span text from {case.get('id')} is in the snapshot")


def diff_paths(left, right, prefix=""):
    """Paths whose redacted values differ. Values are not included."""
    if type(left) is not type(right):
        return [prefix or "$"]
    if isinstance(left, dict):
        paths = []
        for key in sorted(set(left) | set(right)):
            child = f"{prefix}.{key}" if prefix else key
            if key not in left or key not in right:
                paths.append(child)
            else:
                paths.extend(diff_paths(left[key], right[key], child))
        return paths
    if isinstance(left, list):
        paths = []
        if len(left) != len(right):
            paths.append(f"{prefix}[]")
        for index, (a, b) in enumerate(zip(left, right)):
            paths.extend(diff_paths(a, b, f"{prefix}[{index}]"))
        return paths
    if left != right:
        return [prefix or "$"]
    return []


def _src_main():
    spec = importlib.util.spec_from_file_location("caselinker_src_main", ROOT / "src" / "main.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["caselinker_src_main"] = module
    spec.loader.exec_module(module)
    return module


def _graph_mod():
    pipeline = ROOT / "ontology" / "pipeline"
    if str(pipeline) not in sys.path:
        sys.path.insert(0, str(pipeline))
    import caselinker.graphs.graph_generate as graph_generate

    return graph_generate


def run_once(tag: str) -> dict:
    """Ingest, process, and store on a scratch SQLite file, then write graphs beside it."""
    os.environ["DATABASE_URL"] = ""
    os.environ["CASELINKER_LLM"] = "0"
    db = Path(f"/tmp/caselinker-pdf-case-{tag}.db")
    out = Path(f"/tmp/caselinker-pdf-case-{tag}")
    assert db.resolve() != CORPUS_DB
    if db.exists():
        db.unlink()
    if out.exists():
        for child in out.glob("*"):
            child.unlink()
    else:
        out.mkdir(parents=True)
    src_main = _src_main()
    storage = src_main.CaseStorage(str(db))
    index = storage.load_fingerprint_index()
    from caselinker.ingestion.ingestion import ingest_file

    by_pdf = {}
    cases = []
    for name in PDFS:
        frame = ingest_file(str(ROOT / name), file_type="pdf")
        batch = src_main.process_cases(frame, fingerprint_index=index)
        src_main.store_cases(batch, str(db), ingest_paths=[str(ROOT / name)])
        by_pdf[name] = [case.get("id") for case in batch]
        cases.extend(batch)
    stored = src_main.CaseStorage(str(db))
    ids = [case["id"] for case in cases]
    report = _graph_mod().graph(ids, out, storage=stored, resume=False)
    if report["failed"]:
        failed = [row["case_id"] for row in report["failed"]]
        raise AssertionError(f"graph failed for {failed}")
    graphs = {}
    for case_id in ids:
        graphs[case_id] = {
            "case": canonical_graph((out / f"{case_id}.ttl").read_text(encoding="utf-8")),
            "provenance": canonical_graph(
                (out / f"{case_id}.provenance.ttl").read_text(encoding="utf-8")
            ),
        }
    redacted = {case["id"]: redact_case(case) for case in cases}
    payload = json.dumps(
        {"by_pdf": by_pdf, "cases": redacted, "graphs": graphs},
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
    )
    assert_no_span_text(payload, cases)
    return {"by_pdf": by_pdf, "cases": redacted, "graphs": graphs, "out": out}


def snapshot() -> dict:
    return run_once("snapshot")
