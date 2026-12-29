#!/usr/bin/env python3
"""Shared CaseLinker → JSON-LD/TTL graph generation (features_to_cac).

Writes a case graph and, by default, its provenance sidecar. Turtle is taken
from the mapped triples, not from a Dataset's empty default graph. When
DATABASE_URL is set, cases are read from Postgres; otherwise the local
SQLite file is CASELINKER_DB when set, else ``caselinker.db`` in the repo
root. A ``done.txt`` in the output directory lets a stopped run continue.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from concurrent.futures.process import BrokenProcessPool
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY = REPO_ROOT / "ontology"
DEFAULT_GRAPH_DIR = ONTOLOGY / "graph_output"
RESOURCE_IRI = "w3id.org/caselinker/resource"
# Hosts that must not be minted as CaseLinker names. The CAC ontology
# (cacontology.projectvic.org) is a different vocabulary and is allowed.
_REJECTED_IRIS = (
    ("caselinker.projectvic.org", "projectvic IRI"),
    ("caselinker.up.railway.app/resource", "railway resource IRI"),
    ("caselinker.up.railway.app/ns/provenance", "railway provenance IRI"),
)



def _local_sqlite_path() -> Path:
    """The local SQLite file: CASELINKER_DB when set, else repo-root caselinker.db.

    A CASELINKER_DB naming a missing file raises FileNotFoundError instead
    of opening another database.
    """
    env_db = os.getenv("CASELINKER_DB", "").strip()
    if env_db:
        db_path = Path(env_db)
        if not db_path.is_file():
            raise FileNotFoundError(f"CASELINKER_DB does not exist: {db_path}")
        return db_path
    return REPO_ROOT / "caselinker.db"


def _open_export_storage(*, postgres_only: Optional[bool] = None) -> Tuple[Any, str]:
    """Postgres when DATABASE_URL is set, otherwise the local SQLite file.

    A local SQLite file must not hide the production corpus while
    DATABASE_URL is set. Pass ``postgres_only=False`` to force SQLite
    (CASELINKER_DB when set, else repo-root caselinker.db).
    """
    from caselinker.graphs.features_to_cac import CaseToCAC  # noqa: E402

    use_postgres = postgres_only if postgres_only is not None else bool(os.getenv("DATABASE_URL"))
    if use_postgres:
        storage = CaseToCAC._open_postgres()
        if storage is None:
            raise RuntimeError("DATABASE_URL is set but Postgres did not open")
        return storage, "postgres"
    storage = CaseToCAC._open_local_sqlite()
    if storage is None:
        raise FileNotFoundError(
            "No local caselinker.db and neither DATABASE_URL nor CASELINKER_DB is set"
        )
    return storage, "sqlite"


def _open_storage(db_path: Optional[Path], postgres_only: Optional[bool]) -> Any:
    """The database a build reads: ``db_path`` read-only, or the default one."""
    if db_path is None:
        return _open_export_storage(postgres_only=postgres_only)[0]
    if not Path(db_path).is_file():
        raise FileNotFoundError(f"Database not found: {db_path}")
    from caselinker.storage.storage import CaseStorage

    return CaseStorage.read_only(str(db_path))


def _reject_bad_iris(text: str, case_id: str, kind: str) -> None:
    for needle, label in _REJECTED_IRIS:
        if needle in text:
            raise RuntimeError(f"{label} in {kind} for {case_id}")
    if RESOURCE_IRI not in text:
        raise RuntimeError(f"missing w3id resource IRI in {kind} for {case_id}")


def _build_case(
    cid: str,
    *,
    out_dir: Path,
    mapper: Any,
    storage: Any,
    validate_shacl: bool,
    provenance: bool,
    year_fixes: Optional[Dict[str, Dict[str, Any]]],
) -> Dict[str, Any]:
    """Write one case's files and say how it went. Never raises for a bad case."""
    from caselinker.graphs.features_to_cac import flatten_dataset, _write_serialized  # noqa: E402
    from caselinker.graphs.provenance_export import evidence_coverage, export_stored_case  # noqa: E402

    row: Dict[str, Any] = {"case_id": cid, "status": "generated"}
    try:
        case = storage.get_case(cid)
        if case is None:
            return {**row, "status": "skipped", "reason": "not in DB"}
        from caselinker.contracts import require_graph_case

        require_graph_case(case)
        if year_fixes and cid in year_fixes:
            # Publication-year correction at load (afhq1.labels.year_corrections). The graph date comes from
            # date_range/date_start; replace it only when its year disagrees with the corrected year (then
            # the corrected value is known to the year only); a date already in the right year keeps its precision.
            year = str(year_fixes[cid]["corrected"])
            dr = case.get("date_range") if isinstance(case.get("date_range"), dict) else {}
            start = str((dr or {}).get("start") or case.get("date_start") or "")
            if start[:4] != year:
                case = {**case, "date_start": year, "date_range": {"start": year, "end": None}}

        graph, _warnings = mapper.map_case(case)
        if validate_shacl:
            conforms, shacl_report = mapper.validate(graph)
            if not conforms:
                row["shacl_report"] = (shacl_report or "")[:4000]
                raise RuntimeError("case SHACL failed: " + (shacl_report or "")[:300])

        flat = flatten_dataset(graph)
        ttl_path = out_dir / f"{cid}.ttl"
        jsonld_path = out_dir / f"{cid}.jsonld"
        _write_serialized(flat, jsonld_path, "json-ld")
        _write_serialized(flat, ttl_path, "turtle")
        turtle = ttl_path.read_text(encoding="utf-8")
        _reject_bad_iris(turtle, cid, "case graph")

        if provenance:
            prov = export_stored_case(cid, out_dir, storage, evidence_nodes=getattr(mapper, "evidence_nodes", None))
            if prov is None:
                row["no_provenance"] = True
            else:
                prov_text = Path(prov).read_text(encoding="utf-8")
                _reject_bad_iris(prov_text, cid, "provenance")
                from rdflib import Graph as _Graph  # noqa: E402

                covered, coverage_report = evidence_coverage(flat, _Graph().parse(data=prov_text, format="turtle"))
                if not covered:
                    row["coverage_gap"] = coverage_report[:2000]
    except Exception as exc:
        row.update(status="failed", reason=str(exc), traceback=traceback.format_exc()[-1500:])
    return row


_WORKER: Dict[str, Any] = {}


def _set_up_worker(db_path: Optional[Path], postgres_only: Optional[bool], options: Dict[str, Any]) -> None:
    """Give a worker process its own mapper and database connection."""
    from caselinker.graphs.features_to_cac import CaseToCAC  # noqa: E402

    _WORKER.update(options, mapper=CaseToCAC(), storage=_open_storage(db_path, postgres_only))


def _build_in_worker(cid: str) -> Dict[str, Any]:
    return _build_case(cid, **_WORKER)


def generate_graphs(
    ids: List[str],
    out_dir: Path,
    *,
    validate_shacl: bool = True,
    provenance: bool = True,
    resume: bool = True,
    postgres_only: Optional[bool] = None,
    storage: Any = None,
    db_path: Optional[Path] = None,
    year_fixes: Optional[Dict[str, Dict[str, Any]]] = None,
    workers: int = 1,
) -> Dict[str, Any]:
    """Write every case's files, in ``workers`` processes.

    A connection cannot be shared between processes, so more than one worker
    needs ``db_path`` or the default database instead of ``storage``. Only this
    process writes ``done.txt``, after a case is finished, so a run that was
    stopped continues where it left off.
    """
    from caselinker.graphs.features_to_cac import CaseToCAC  # noqa: E402
    from caselinker.parallel import map_in_order  # noqa: E402

    if workers < 1:
        raise ValueError("workers must be 1 or more")
    if workers > 1 and storage is not None:
        raise ValueError("each worker opens its own connection: pass db_path, not storage")
    if storage is None:
        storage = _open_storage(db_path, postgres_only)
    out_dir.mkdir(parents=True, exist_ok=True)
    done_path = out_dir / "done.txt"
    already = set()
    if resume and done_path.is_file():
        already = {line.strip() for line in done_path.read_text(encoding="utf-8").splitlines() if line.strip()}

    generated: List[str] = []
    skipped: List[Dict[str, str]] = [
        {"case_id": cid, "reason": "already in done.txt"} for cid in ids if cid in already
    ]
    failed: List[Dict[str, str]] = []
    no_provenance: List[str] = []
    shacl_ok: List[str] = []
    shacl_fail: List[Dict[str, Any]] = []
    # Cases whose age, sentence or CyberTip nodes lack a linked annotation (#73).
    # Reported, not fatal: an old resolution without winning ids links nothing.
    coverage_gaps: List[Dict[str, str]] = []

    todo = [cid for cid in dict.fromkeys(ids) if cid not in already]
    options = {"out_dir": out_dir, "validate_shacl": validate_shacl, "provenance": provenance, "year_fixes": year_fixes}
    if workers > 1:
        rows = map_in_order(
            _build_in_worker, todo, workers, setup=_set_up_worker, setup_args=(db_path, postgres_only, options)
        )
    else:
        mapper = CaseToCAC()
        rows = (_build_case(cid, mapper=mapper, storage=storage, **options) for cid in todo)

    with closing(rows):
        for i, row in enumerate(rows, len(skipped) + 1):
            cid = row["case_id"]
            if row.get("no_provenance"):
                no_provenance.append(cid)
                print(f"  NO_PROV {cid}", flush=True)
            if "coverage_gap" in row:
                coverage_gaps.append({"case_id": cid, "report": row["coverage_gap"]})
            if "shacl_report" in row:
                shacl_fail.append({"case_id": cid, "shacl_report": row["shacl_report"]})
            if row["status"] == "skipped":
                skipped.append({"case_id": cid, "reason": row["reason"]})
            elif row["status"] == "failed":
                failed.append({"case_id": cid, "reason": row["reason"], "traceback": row["traceback"]})
                print(f"  FAIL {cid}: {row['reason']}", file=sys.stderr)
            else:
                with done_path.open("a", encoding="utf-8") as fh:
                    fh.write(cid + "\n")
                shacl_ok.append(cid)
                generated.append(cid)

            if i % 50 == 0:
                print(
                    f"  [{i}/{len(ids)}] generated={len(generated)} "
                    f"shacl_ok={len(shacl_ok)} fail={len(failed)}",
                    flush=True,
                )

    ready = already.union(generated)
    result = {
        "generated": generated,
        "skipped": skipped,
        "failed": failed,
        "no_provenance": no_provenance,
        "shacl_ok": shacl_ok,
        "shacl_fail": shacl_fail,
        "coverage_gaps": coverage_gaps,
        "out_dir": str(out_dir),
        "nquads": write_load_file(out_dir, [cid for cid in ids if cid in ready], workers=workers),
    }
    return result


def write_load_file(out_dir: Path, case_ids: List[str], *, workers: int = 1) -> str:
    """Write the N-Quads file ``graph-load`` posts. Empty when no Turtle exists."""
    from caselinker.graphs.oxigraph_rebuild import build_nquads

    ttl_by_id = {}
    for case_id in case_ids:
        path = Path(out_dir) / f"{case_id}.ttl"
        if path.is_file():
            ttl_by_id[case_id] = path
    if not ttl_by_id:
        return ""
    destination = Path(out_dir) / "caselinker.nq"
    built = build_nquads(ttl_by_id, destination, workers=workers)
    for row in built["failed"] + built["provenance_failed"]:
        print(f"  NOT_IN_LOAD_FILE {row['path']}: {row['reason']}", file=sys.stderr)
    return str(destination)


def _sqlite_storage(db_path: Path):
    """Open the SQLite file at ``db_path``. Does not read ``DATABASE_URL``."""
    import caselinker.storage.storage as storage_mod

    return storage_mod.CaseStorage(str(db_path))


def graph(
    case_ids: List[str],
    out_dir: Path,
    *,
    storage: Any = None,
    db_path: Optional[Path] = None,
    validate_shacl: bool = True,
    provenance: bool = True,
    resume: bool = False,
) -> Dict[str, Any]:
    """Write case graphs and provenance sidecars under ``out_dir``.

    Does not contact a triplestore and does not read ``DATABASE_URL``.
    Pass ``storage``, or ``db_path`` for a SQLite file. Loading the files
    into Oxigraph is ``graph_load``. The ``caselinker graph`` command calls
    this function. It does not call ``main()``.
    """
    if out_dir is None or not str(out_dir).strip():
        raise ValueError("graph() needs an output directory")
    if storage is None:
        if db_path is None:
            raise ValueError("graph() needs storage or db_path")
        storage = _sqlite_storage(Path(db_path))
    from caselinker.contracts import require_graph_result

    return require_graph_result(generate_graphs(
        list(case_ids),
        Path(out_dir),
        validate_shacl=validate_shacl,
        provenance=provenance,
        resume=resume,
        storage=storage,
    ))


def generate_graph_for_ids(case_ids: List[str]) -> Dict[str, Any]:
    """
    Build a merged in-memory CAC ontology graph for specific case IDs.

    Uses the same DB loaders and CaseToCAC mapper as the batch pipeline but
    does not write JSON-LD/TTL files or mutate the database.

    When a case is missing locally, falls back to GET /api/cases/{id} when
    CASELINKER_API_URL is set (aligns MCP stdio dev with the remote corpus).
    """
    import json
    import os

    import requests

    from caselinker.graphs.features_to_cac import CaseToCAC, _load_case_with_fallback  # noqa: E402
    from caselinker.graphs.graph_utils import flat_nodes_to_nodes_edges  # noqa: E402
    from caselinker.graphs.merge_graph_cache import merge_case_into_store  # noqa: E402

    def _load_case(case_id: str) -> Tuple[Optional[Dict[str, Any]], str]:
        case, src = _load_case_with_fallback(case_id)
        if case is not None:
            return case, src
        api_url = os.getenv("CASELINKER_API_URL", "").strip().rstrip("/")
        if not api_url:
            return None, "missing"
        headers = {"Accept": "application/json"}
        key = os.getenv("CASELINKER_KEY", "").strip()
        if key:
            headers["CaseLinker-Key"] = key
        try:
            resp = requests.get(f"{api_url}/api/cases/{case_id}", headers=headers, timeout=30)
            if resp.status_code == 200:
                return resp.json(), "api"
        except requests.RequestException:
            pass
        return None, "missing"

    requested = [str(cid).strip() for cid in case_ids if cid and str(cid).strip()]
    mapper = CaseToCAC()
    store: Dict[str, Dict[str, Any]] = {}
    mapped: List[str] = []
    skipped: List[Dict[str, str]] = []

    for cid in requested:
        case, src = _load_case(cid)
        if case is None:
            skipped.append({"case_id": cid, "reason": "not in DB or API"})
            continue
        graph, _warnings = mapper.map_case(case)
        jsonld_str = graph.serialize(format="json-ld")
        doc = json.loads(jsonld_str)
        merge_case_into_store(store, cid, doc)
        mapped.append(cid)

    flat = list(store.values())
    for node in flat:
        node["_isShared"] = len(node.get("_cases") or []) > 1

    nodes, edges = flat_nodes_to_nodes_edges(flat)
    metadata = {
        "requested_count": len(requested),
        "cases_mapped": mapped,
        "skipped": skipped,
        "node_count": len(nodes),
        "edge_count": len(edges),
    }
    return {"nodes": nodes, "edges": edges, "metadata": metadata, "flat_nodes": flat}


_COURT_IDS = "SELECT id FROM document_cases ORDER BY id"


def load_all_case_ids(db_path: Optional[Path] = None, *, postgres_only: Optional[bool] = None) -> List[str]:
    """Case ids in storage order: press cases, then court cases.

    Postgres when DATABASE_URL is set; otherwise the SQLite file at
    ``db_path``, else CASELINKER_DB, else repo-root caselinker.db.
    """
    use_postgres = postgres_only if postgres_only is not None else bool(os.getenv("DATABASE_URL"))
    if use_postgres and db_path is None:
        from caselinker.graphs.features_to_cac import CaseToCAC  # noqa: E402

        CaseToCAC._storage_layer_dir()
        from caselinker.storage.storage_postgres import get_connection, return_connection  # type: ignore

        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM cases ORDER BY id")
            ids = [row[0] for row in cursor.fetchall()]
            cursor.execute("SELECT to_regclass('document_cases') IS NOT NULL")  # absent until this version opens the database
            if cursor.fetchone()[0]:
                cursor.execute(_COURT_IDS)
                ids += [row[0] for row in cursor.fetchall()]
            return ids
        finally:
            return_connection(conn)
    import sqlite3

    db = db_path or _local_sqlite_path()
    if not db.is_file():
        raise FileNotFoundError(f"Database not found: {db}")
    conn = sqlite3.connect(str(db))
    try:
        ids = [r[0] for r in conn.execute("SELECT id FROM cases ORDER BY id")]
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'document_cases'").fetchone():
            ids += [r[0] for r in conn.execute(_COURT_IDS)]
        return ids
    finally:
        conn.close()


def _year_fixes() -> Dict[str, Dict[str, Any]]:
    """Publication-year corrections from the local corpus (same rule as the AfH numbers).

    Reads CASELINKER_DB when set, else repo-root caselinker.db.
    """
    import sqlite3
    sys.path.insert(0, str(ONTOLOGY / "platform_affordance_evidence" / "afh_manifest"))
    from afhq1.labels import year_corrections  # noqa: E402
    db_path = _local_sqlite_path()
    if not db_path.is_file():
        raise FileNotFoundError(f"Database not found: {db_path}")
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return year_corrections(conn)
    finally:
        conn.close()


def _load_dotenv() -> None:
    env = REPO_ROOT / ".env"
    if not env.is_file() or os.getenv("DATABASE_URL"):
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("DATABASE_URL="):
            os.environ["DATABASE_URL"] = line.split("=", 1)[1].strip().strip('"').strip("'")
            return


def main(argv: Optional[List[str]] = None) -> int:
    """Export case graphs and provenance sidecars. Resumes from ``done.txt``."""
    import argparse

    from caselinker.parallel import default_workers

    _load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_GRAPH_DIR, help="output directory")
    parser.add_argument("--ids", nargs="*", help="case ids (default: every case in the database)")
    parser.add_argument("--sqlite", action="store_true", help="read the local SQLite database (CASELINKER_DB or caselinker.db) even if DATABASE_URL is set")
    parser.add_argument("--no-provenance", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--no-shacl", action="store_true")
    parser.add_argument("--workers", type=int, help="processes to build with "
                        f"(default: up to {default_workers()} here, from the cores and memory)")
    args = parser.parse_args(argv)
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be 1 or more")
    postgres_only = False if args.sqlite else None
    ids = args.ids or load_all_case_ids(postgres_only=postgres_only)
    year_fixes = _year_fixes() if args.sqlite else None
    print(f"Exporting {len(ids)} cases to {args.out}", flush=True)
    try:
        result = generate_graphs(
            ids,
            args.out,
            validate_shacl=not args.no_shacl,
            provenance=not args.no_provenance,
            resume=not args.no_resume,
            postgres_only=postgres_only,
            year_fixes=year_fixes,
            workers=args.workers or max(1, min(default_workers(), len(ids) // 20)),
        )
    except (KeyboardInterrupt, BrokenProcessPool) as exc:
        reason = "Stopped." if isinstance(exc, KeyboardInterrupt) else "A worker process died."
        print(f"{reason} Finished cases are in done.txt. Run it again to continue.", file=sys.stderr)
        return 1
    # Storage also answers None when a read fails, so a case it did not return is not a success.
    not_read = [row["case_id"] for row in result["skipped"] if row["reason"] == "not in DB"]
    for cid in not_read[:20]:
        print(f"  NOT_READ {cid}", file=sys.stderr)
    print(
        f"DONE generated={len(result['generated'])} skipped={len(result['skipped'])} "
        f"fail={len(result['failed'])} not_read={len(not_read)} no_provenance={len(result['no_provenance'])} "
        f"coverage_gaps={len(result['coverage_gaps'])}",
        flush=True,
    )
    for gap in result["coverage_gaps"][:20]:
        print(f"  COVERAGE {gap['case_id']}", flush=True)
    return 1 if result["failed"] or not_read else 0


if __name__ == "__main__":
    raise SystemExit(main())
