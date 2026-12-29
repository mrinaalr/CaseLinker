"""Layer functions. Each one runs with the website unstarted.

Collection writes a merged PDF and its provenance sidecar on disk.
Processing reads a PDF and returns case dicts. Storage writes those dicts.
Graphs are caselinker.graphs.graph_generate.graph and
caselinker.graphs.oxigraph_rebuild.graph_load.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


def collect(url_file: str, out_dir: str, *, out_name: str = "collected.pdf", limit: Optional[int] = None) -> Dict[str, Any]:
    """Build a merged press-release PDF and its provenance sidecar.

    Does not start the website. Does not charge PACER. Free CourtListener
    and RECAP stay the court-record path. A PACER purchase is a separate
    command and stays off unless that command is given --charge-pacer.
    """
    from caselinker.collector import build_press_pdf as builder

    argv = [
        "build_press_pdf",
        "--url-file",
        str(url_file),
        "--out-dir",
        str(out_dir),
        "--out-name",
        out_name,
    ]
    if limit is not None:
        argv.extend(["--limit", str(limit)])
    previous = sys.argv
    try:
        sys.argv = argv
        builder.main()
    except SystemExit as exc:
        if exc.code not in (0, None):
            raise
    finally:
        sys.argv = previous
    from caselinker.storage.provenance import provenance_sidecar_path

    pdf = Path(out_dir) / out_name
    sidecar = provenance_sidecar_path(pdf)
    return {
        "pdf": str(pdf),
        "sidecar": str(sidecar) if sidecar.is_file() else None,
    }


def process_frame(frame: Any, fingerprint_index: Any = None, workers: int = 1) -> List[Dict[str, Any]]:
    """Press releases go through the processing wrapper, in ``workers`` processes.

    A PDF of another kind (``caselinker.processing.document_kinds``) goes to that kind's batcher and reader.
    """
    from caselinker.processing.processing import process_cases

    if "document_kind" not in getattr(frame, "columns", ()):
        return process_cases(frame, fingerprint_index=fingerprint_index, workers=workers)
    from caselinker.processing.document_kinds import cases_of_kind

    other = frame[frame["document_kind"].notna()]
    press = frame[frame["document_kind"].isna()].drop(columns=["document_kind", "source_path"]).reset_index(drop=True)
    cases = process_cases(press, fingerprint_index=fingerprint_index, workers=workers) if len(press) else []
    for kind, rows in other.groupby("document_kind", sort=True):
        cases.extend(cases_of_kind(str(kind), list(rows["source_path"]), workers))
    return cases


def process(pdf_path: str, *, fingerprint_index: Any = None, workers: int = 1) -> List[Dict[str, Any]]:
    """Ingest one PDF and return case dicts. Does not write a database."""
    from caselinker.ingestion.ingestion import ingest_file

    frame = ingest_file(pdf_path, file_type="pdf")
    return process_frame(frame, fingerprint_index=fingerprint_index, workers=workers)


def store(
    cases: Sequence[Dict[str, Any]],
    db_path: Optional[str],
    *,
    ingest_paths: Optional[Sequence[str]] = None,
    counts: Optional[Dict[str, int]] = None,
) -> int:
    """Write case dicts. The caller names the database."""
    from caselinker.main import store_cases

    return store_cases(list(cases), db_path, ingest_paths=ingest_paths, counts=counts)
