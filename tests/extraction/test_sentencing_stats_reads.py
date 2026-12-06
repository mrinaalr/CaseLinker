"""``sentencing_stats_payload`` reads every case's sentence assertions on one connection (#150)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORAGE = ROOT / "src" / "storage"
for _p in (ROOT, STORAGE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from caselinker.storage.assertion_store import (  # noqa: E402
    read_case_assertions,
    write_case_assertions,
)
from caselinker.storage.storage import CaseStorage, get_connection  # noqa: E402
from caselinker_mcp.sentencing_stats import sentencing_stats_payload  # noqa: E402

CASE_IDS = ("case_old_and_new", "case_two", "case_three")


def _assertion(span_text: str) -> dict:
    return {
        "field": "sentence",
        "method": "regex",
        "method_version": "test",
        "family": "surface_pattern",
        "value": {"kind": "custodial", "months": 60},
        "role": "defendant",
        "span_start": 0,
        "span_end": len(span_text),
        "span_text": span_text,
        "span_ok": True,
        "confidence": 0.9,
        "extras": {},
    }


def _resolution(marker: str) -> dict:
    return {
        "sentence": {
            "rule_set_version": "resolve_v3.0",
            "status": "resolved",
            "rule_id": marker,
            "final_value": {"kind": "custodial", "months": 60},
            "winning_assertion_ids": [],
            "disagreement": {},
            "review": [],
        }
    }


def _build_db(tmp_path: Path) -> Path:
    db = tmp_path / "caselinker.db"
    storage = CaseStorage(str(db))
    for cid in CASE_IDS:
        storage.store_case(
            {
                "id": cid,
                "source": "DOJ SAFE CHILDHOOD",
                "source_url": "https://www.justice.gov/example",
                "raw_data": {
                    "source_file": "DOJ_SAFE_CHILDHOOD.pdf",
                    "case_text": "He was sentenced to 60 months in prison.",
                    "case_id": cid,
                },
            }
        )
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    # The first case carries an older sentence run that must keep losing to the current one.
    write_case_assertions(
        cur,
        case_id="case_old_and_new",
        run_id="run-old",
        assertions=[_assertion("OLD TERM")],
        resolutions=_resolution("old-run"),
        dialect="sqlite",
    )
    for cid in CASE_IDS:
        write_case_assertions(
            cur,
            case_id=cid,
            run_id="run-new",
            assertions=[_assertion("CURRENT TERM")],
            resolutions=_resolution("new-run"),
            dialect="sqlite",
        )
    conn.commit()
    conn.close()
    return db


def test_the_shared_read_returns_what_the_per_case_read_returned(tmp_path: Path, monkeypatch):
    db = _build_db(tmp_path)
    monkeypatch.setenv("CASELINKER_DB", str(db))
    storage = CaseStorage(str(db))
    conn = get_connection(str(db))
    try:
        cursor = conn.cursor()
        for cid in CASE_IDS:
            shared = read_case_assertions(cursor, cid, field="sentence", dialect="sqlite")
            per_case = storage.get_case_assertions(cid, field="sentence")
            assert shared == per_case
            assert shared["run_id"] == "run-new"
            assert [a["span_text"] for a in shared["assertions"]] == ["CURRENT TERM"]
    finally:
        conn.close()


def test_the_assertion_read_does_not_open_a_connection_per_case(tmp_path: Path, monkeypatch):
    db = _build_db(tmp_path)
    monkeypatch.setenv("CASELINKER_DB", str(db))

    opened: list = []
    real_connect = sqlite3.connect

    def counting_connect(*args, **kwargs):
        opened.append(args[0] if args else kwargs.get("database"))
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", counting_connect)

    sentencing_stats_payload([CASE_IDS[0]])
    one_id = len(opened)
    opened.clear()
    sentencing_stats_payload(list(CASE_IDS))
    three_ids = len(opened)

    assert one_id == three_ids, f"one id opened {one_id} connections, three ids opened {three_ids}"
