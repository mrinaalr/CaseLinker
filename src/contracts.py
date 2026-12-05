"""Open records at the layer handoffs.

A missing required key fails. Extra keys stay on the record.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping


class ContractError(ValueError):
    """A handoff record is missing a key the next layer reads."""


def require_keys(record: Mapping[str, Any], keys: Iterable[str], *, where: str) -> Mapping[str, Any]:
    """Return the same record when every required key is present."""
    if not isinstance(record, Mapping):
        raise ContractError(f"{where} must be a mapping")
    missing = [key for key in keys if key not in record]
    if missing:
        raise ContractError(f"{where} missing {', '.join(missing)}")
    return record


def require_ingestion_frame(frame: Any) -> Any:
    """Ingestion hands processing a frame with these columns. Extra columns stay."""
    columns = getattr(frame, "columns", None)
    if columns is None:
        raise ContractError("ingestion frame must be a table")
    missing = [name for name in ("extracted_text", "source", "source_file") if name not in columns]
    if missing:
        raise ContractError(f"ingestion frame missing {', '.join(missing)}")
    return frame


def require_stored_case(case: Mapping[str, Any]) -> Mapping[str, Any]:
    """Processing hands storage a case dict. Extra keys stay."""
    return require_keys(case, ("id", "source"), where="case")


def require_graph_case(case: Mapping[str, Any]) -> Mapping[str, Any]:
    """Storage hands graphs the case it loaded. Extra keys stay."""
    return require_keys(case, ("id",), where="graph case")


def require_graph_result(result: Mapping[str, Any]) -> Mapping[str, Any]:
    """graph() returns this record. Extra keys stay."""
    return require_keys(result, ("generated", "skipped", "failed", "out_dir"), where="graph result")


def require_analysis(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """Analysis hands storage this payload. Extra keys stay."""
    return require_keys(
        payload,
        ("case_groups", "triaged_cases", "insights", "summary"),
        where="analysis",
    )
