"""Which kind of document a PDF is, and how that kind becomes cases.

A press release takes the route it always took: ``detect_source_from_content`` picks the agency and
``batching`` splits the file. Every other kind is one module in this folder. It says how to recognize
its files and how to batch them, and it is picked up by being here, so a fork adds a kind by adding a
file:

    from caselinker.processing.document_kinds import register_kind

    def batch(paths, workers):              # every PDF of this kind in the run, and the processes it may use
        return [{"id": "ticket_001", "source": "HELPDESK", "text": ...}]

    def read(record):                       # one record as the case to keep
        return {"id": record["id"], "source": record["source"], "platforms_used": [...]}

    register_kind(
        "ticket",
        file_name=lambda name: name.lower().startswith("ticket_"),
        first_page=lambda text: "TICKET NUMBER" in text,
        batch=batch,
        read=read,
    )

Without ``read`` the record itself is the case. With ``needs_release=True`` a case is stored only when a press
release in the database is about it.

The file name is asked first, for every kind, then the first page. A file no kind claims is a press
release, as before.
"""

from __future__ import annotations

import importlib
import pkgutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from caselinker.processing.field_assertions import detectors

PRESS_RELEASE = "press_release"


@dataclass(frozen=True)
class DocumentKind:
    name: str
    file_name: Callable[[str], bool]
    first_page: Callable[[str], bool]
    batch: Callable[..., List[Dict[str, Any]]]
    read: Callable[[Dict[str, Any]], Dict[str, Any]]
    needs_release: bool = False


_KINDS: Dict[str, DocumentKind] = {}
_loaded = False
_loading = threading.RLock()  # ingest asks from several threads at once


def register_kind(
    name: str,
    *,
    batch: Callable[..., List[Dict[str, Any]]],
    file_name: Callable[[str], bool] = lambda _name: False,
    first_page: Callable[[str], bool] = lambda _text: False,
    read: Callable[[Dict[str, Any]], Dict[str, Any]] = lambda record: record,
    needs_release: bool = False,
) -> None:
    """Add a document kind. The name is then valid for ``register_detector`` too."""
    if name == PRESS_RELEASE:
        raise ValueError("press releases keep their own route")
    if name in _KINDS:
        raise ValueError(f"document kind {name!r} is already registered")
    if name not in detectors.DOCUMENT_KINDS:
        detectors.DOCUMENT_KINDS = (*detectors.DOCUMENT_KINDS, name)
    _KINDS[name] = DocumentKind(name, file_name, first_page, batch, read, needs_release)


def _kinds() -> List[DocumentKind]:
    global _loaded
    with _loading:
        if not _loaded:
            for module in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
                importlib.import_module(f"{__name__}.{module.name}")
            _loaded = True
        return list(_KINDS.values())


def kind_of(file_name: str, first_page: str = "") -> str:
    """The kind of one PDF, from its name, then from its first page."""
    kinds = _kinds()
    for kind in kinds:
        if kind.file_name(file_name):
            return kind.name
    for kind in kinds:
        if kind.first_page(first_page):
            return kind.name
    return PRESS_RELEASE


def kind_of_pdf(path: Path) -> str:
    """The kind of a PDF that has not been ingested yet."""
    import pymupdf

    with pymupdf.open(path) as pdf:
        return kind_of(Path(path).name, pdf[0].get_text() if len(pdf) else "")


def batch_kind(name: str, paths: Sequence[Path], workers: int = 1) -> List[Dict[str, Any]]:
    """Records of one kind. Each says which kind it is."""
    _kinds()
    records = _KINDS[name].batch([Path(p) for p in paths], workers)
    for record in records:
        record["document_kind"] = name
    return records


def cases_of_kind(name: str, paths: Sequence[Path], workers: int = 1) -> List[Dict[str, Any]]:
    """The cases in the PDFs of one kind, read and ready to store."""
    cases = []
    for record in batch_kind(name, paths, workers):
        case = _KINDS[name].read(record)
        case["document_kind"] = name
        cases.append(case)
    return cases


def is_press_release(record: Dict[str, Any]) -> bool:
    kind: Optional[str] = record.get("document_kind")
    return not kind or kind == PRESS_RELEASE


def needs_release(case: Dict[str, Any]) -> bool:
    """Is this a kind of case that is kept only next to its press release?"""
    _kinds()
    kind = _KINDS.get(case.get("document_kind") or "")
    return bool(kind and kind.needs_release)
