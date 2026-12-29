"""The same store/load/assertion/resolution checks on SQLite and local Postgres.

Postgres is a throwaway database on 127.0.0.1. This file never reads DATABASE_URL
from the environment, so it cannot reach Railway.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for sub in ("src", "src/processing", "src/storage", "src/ingestion"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import caselinker.processing.processing as processing  # noqa: E402
from caselinker.storage.case_storage_utils import EXTRACTED_FEATURE_FIELDS  # noqa: E402

LOCAL_URL = "postgresql://127.0.0.1:5432/caselinker_parity"   # default; local_pg may start its own on another port
MARKERS = ("railway", "rlwy.net", "proxy.rlwy")


def _forbid_remote(url: str) -> None:
    lowered = url.lower()
    for marker in MARKERS:
        if marker in lowered:
            raise RuntimeError(f"refusing a non-local database url containing {marker}")
    if "127.0.0.1" not in url and "localhost" not in url:
        raise RuntimeError(f"refusing a database url that is not local: {url}")


def _pipeline_case() -> dict:
    text = (
        "LEXINGTON, Ky. – A Lexington man, Avery Rowan Ravensworth, 30, was sentenced to 50 years in prison. "
        "A 12-year-old victim met Ravensworth on Snapchat."
    )
    raw = {
        "case_text": text,
        "case_id": "parity_case",
        "source": "TEST",
        "source_file": "parity.pdf",
        "source_url": "https://example.test/parity",
        "year": "2025",
    }
    features = processing.extract_features(raw)
    case = processing.assign_comparison_values(processing.MergeProcessing().merge_features(features, None))
    case["id"] = "parity_case"
    case["perpetrator_gender"] = "male"
    case["press_digest_pollution"] = False
    return case


def _norm(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
        if isinstance(parsed, (dict, list)):
            return _norm(parsed)
        return value
    return value


def _logical_assertions(payload: dict) -> list[dict]:
    keep = ("field", "method", "family", "value", "role", "span_start", "span_end", "span_ok", "confidence")
    rows = []
    for assertion in payload.get("assertions") or []:
        row = {key: assertion.get(key) for key in keep}
        row["span_ok"] = int(bool(row["span_ok"]))
        row["extras_entity"] = (assertion.get("extras") or {}).get("defendant_entity")
        rows.append(row)
    return sorted(rows, key=lambda row: (row["field"] or "", row["span_start"] or 0, row["method"] or "", str(row["value"])))


def _logical_resolutions(payload: dict) -> dict:
    out = {}
    for field, res in (payload.get("resolutions") or {}).items():
        out[field] = {
            "status": res.get("status"),
            "rule_id": res.get("rule_id"),
            "rule_set_version": res.get("rule_set_version"),
            "final_value": _norm(res.get("final_value")),
            "disagreement": _norm(res.get("disagreement")),
        }
    return out


def _feature_view(case: dict) -> dict:
    return {key: _norm(case.get(key)) for key in EXTRACTED_FEATURE_FIELDS if key in case}


def exercise(storage) -> dict:
    case = _pipeline_case()
    assert storage.store_case(case)
    loaded = storage.get_case("parity_case")
    listed = storage.get_all_cases(include_raw_data=False)
    by_id = storage.get_cases_by_ids(["parity_case"], include_raw_data=False)
    slim = storage.get_cases_slim_chunk(0, 10)
    assertions = storage.get_case_assertions("parity_case")
    run_id, stored = storage.load_case_assertions("parity_case")
    storage.append_resolutions("parity_case", run_id, processing.assertions_module.resolve(stored))
    disagreements = storage.get_field_disagreements(field="age")
    return {
        "get_case": _feature_view(loaded or {}),
        "get_all_cases": _feature_view(next(c for c in listed if c["id"] == "parity_case")),
        "get_cases_by_ids": _feature_view(by_id[0]),
        "get_cases_slim_chunk": _feature_view(next(c for c in slim if c["id"] == "parity_case")),
        "assertions": _logical_assertions(assertions),
        "resolutions": _logical_resolutions(storage.get_case_assertions("parity_case")),
        "disagreement_ids": sorted(item["case_id"] for item in disagreements["items"]),
        "gender": {
            "get_case": (loaded or {}).get("perpetrator_gender"),
            "get_all_cases": next(c for c in listed if c["id"] == "parity_case").get("perpetrator_gender"),
            "get_cases_by_ids": by_id[0].get("perpetrator_gender"),
            "get_cases_slim_chunk": next(c for c in slim if c["id"] == "parity_case").get("perpetrator_gender"),
        },
    }


def _sqlite(tmp_path: Path):
    from caselinker.storage.storage import CaseStorage
    return CaseStorage(str(tmp_path / "parity.db"))


def _postgres(server: str, monkeypatch):
    url = f"{server}/caselinker_parity"
    _forbid_remote(url)
    import psycopg2
    admin = psycopg2.connect(f"{server}/postgres")
    admin.autocommit = True
    cur = admin.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = 'caselinker_parity'")
    if cur.fetchone() is None:
        cur.execute("CREATE DATABASE caselinker_parity")
    cur.close()
    admin.close()
    monkeypatch.setenv("DATABASE_URL", url)   # restored after the test; never leaks to later tests
    import caselinker.storage.storage_postgres as storage_postgres
    storage_postgres._pool = None
    storage = storage_postgres.CaseStorage()
    conn = storage_postgres.get_connection()
    try:
        cur = conn.cursor()
        for table in ("review_queue", "field_resolutions", "field_assertions", "prosecution_outcomes",
                      "perpetrator_demographics", "victim_demographics", "cases"):
            cur.execute(f"TRUNCATE TABLE {table} CASCADE")
        conn.commit()
    finally:
        cur.close()
        storage_postgres.return_connection(conn)
    return storage


def test_sqlite_loaders_share_the_field_list(tmp_path: Path):
    snap = exercise(_sqlite(tmp_path))
    assert snap["gender"] == {
        "get_case": "male",
        "get_all_cases": "male",
        "get_cases_by_ids": "male",
        "get_cases_slim_chunk": "male",
    }
    assert snap["get_case"]["perpetrator_age"] == [30]
    assert snap["assertions"]
    assert snap["resolutions"]["age"]["final_value"]["victims"] == [12]


@pytest.fixture(scope="module")
def local_pg(tmp_path_factory):
    """A Postgres on 127.0.0.1: the one already on 5432, or a throwaway cluster started here and
    stopped afterwards (initdb + pg_ctl from PATH or Homebrew). TCP only: a temp-dir Unix socket path
    can exceed macOS's 103-byte limit."""
    import shutil
    import socket
    import subprocess
    import psycopg2
    try:
        psycopg2.connect("postgresql://127.0.0.1:5432/postgres", connect_timeout=2).close()
        yield "postgresql://127.0.0.1:5432"
        return
    except Exception:
        pass
    bindirs = [None] + sorted(Path("/opt/homebrew/opt").glob("postgresql@*/bin"), reverse=True)
    initdb = next((shutil.which("initdb", path=str(d)) if d else shutil.which("initdb") for d in bindirs
                   if (shutil.which("initdb", path=str(d)) if d else shutil.which("initdb"))), None)
    assert initdb, "Postgres is not installed: install it (e.g. brew install postgresql@16) to run the parity test"
    pg_ctl = str(Path(initdb).with_name("pg_ctl"))
    data = tmp_path_factory.mktemp("pgdata")
    env = {**os.environ, "LC_ALL": "C", "LANG": "C"}   # postmaster refuses to start without a valid locale
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.run([initdb, "-D", str(data), "-U", os.environ.get("USER", "postgres"), "--auth=trust", "-E", "UTF8"],
                   check=True, capture_output=True, env=env)
    subprocess.run([pg_ctl, "-D", str(data), "-l", str(data / "log"), "-w", "-o",
                    f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''", "start"], check=True, capture_output=True, env=env)
    try:
        yield f"postgresql://127.0.0.1:{port}"
    finally:
        subprocess.run([pg_ctl, "-D", str(data), "-m", "fast", "-w", "stop"], capture_output=True, env=env)


def test_postgres_matches_sqlite(tmp_path: Path, local_pg, monkeypatch):
    left = exercise(_sqlite(tmp_path))
    right = exercise(_postgres(local_pg, monkeypatch))
    assert left == right


def _case_with_details() -> dict:
    return {
        "id": "restore_case_1",
        "source": "TEST",
        "source_url": "https://example.test/restore",
        "raw_data": {"source_file": "restore.pdf", "case_text": "initial text"},
        "case_demographics": {"ages": [12], "region": "Midwest"},
        "perpetrator_age": 34,
        "perpetrator_demographics": {"age": 34},
        "prosecution_outcome": {
            "booking_status": "sentenced",
            "charges": ["possession of CSAM"],
            "sentences": ["10 years in prison"],
        },
    }


def _case_without_details() -> dict:
    return {
        "id": "restore_case_1",
        "source": "TEST",
        "source_url": "https://example.test/restore",
        "raw_data": {"source_file": "restore.pdf", "case_text": "corrected text"},
    }


def _satellite_view(loaded: dict | None) -> dict:
    assert loaded is not None
    return {
        "victim_demographics": _norm(loaded.get("victim_demographics") or []),
        "perpetrator_demographics": _norm(loaded.get("perpetrator_demographics") or []),
        "prosecution_outcomes": _norm(loaded.get("prosecution_outcomes") or []),
        "prosecution_outcome": _norm(loaded.get("prosecution_outcome")),
    }


def _exercise_re_store_clears_removed_fields(storage) -> dict:
    assert storage.store_case(_case_with_details()) is True
    first = _satellite_view(storage.get_case("restore_case_1"))
    assert first["victim_demographics"]
    assert first["perpetrator_demographics"]
    assert first["prosecution_outcomes"]
    assert first["prosecution_outcome"] is not None

    # A failing second write must leave the first version completely intact.
    broken = _case_without_details()
    broken["prosecution_outcome"] = {"charges": [object()]}
    assert storage.store_case(broken) is False
    loaded_after_failure = storage.get_case("restore_case_1")
    after_failure = _satellite_view(loaded_after_failure)
    assert after_failure == first
    assert (loaded_after_failure.get("raw_data") or {}).get("case_text") == "initial text"

    # Re-storing without outcome or demographics clears all three satellite tables.
    assert storage.store_case(_case_without_details()) is True
    second = _satellite_view(storage.get_case("restore_case_1"))
    assert second == {
        "victim_demographics": [],
        "perpetrator_demographics": [],
        "prosecution_outcomes": [],
        "prosecution_outcome": None,
    }
    return {"first": first, "after_failure": after_failure, "second": second}


def test_re_store_clears_removed_fields_sqlite(tmp_path: Path):
    _exercise_re_store_clears_removed_fields(_sqlite(tmp_path))


def test_re_store_clears_removed_fields_postgres_matches_sqlite(
    tmp_path: Path, local_pg, monkeypatch
):
    left = _exercise_re_store_clears_removed_fields(_sqlite(tmp_path))
    right = _exercise_re_store_clears_removed_fields(_postgres(local_pg, monkeypatch))
    assert left == right
