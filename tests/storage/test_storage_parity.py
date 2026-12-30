"""The same store/load/assertion/resolution checks on SQLite and local Postgres.

Postgres is a throwaway database on 127.0.0.1. This file never reads DATABASE_URL
from the environment, so it cannot reach Railway.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, date, datetime, timedelta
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
    fresh = psycopg2.connect(url)   # no table and no row of an earlier test
    fresh.cursor().execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    fresh.commit()
    fresh.close()
    monkeypatch.setenv("DATABASE_URL", url)   # restored after the test; never leaks to later tests
    import caselinker.storage.storage_postgres as storage_postgres
    if storage_postgres._pool is not None:
        storage_postgres._pool.closeall()   # an open read would keep the next test from dropping the tables
    storage_postgres._pool = None
    return storage_postgres.CaseStorage()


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


class _Recorder:
    """A storage that notes which public methods the test itself called."""

    def __init__(self, storage):
        self._storage, self.called = storage, set()

    def __getattr__(self, name):
        self.called.add(name)
        return getattr(self._storage, name)


def _public_methods() -> set[str]:
    from caselinker.storage.storage import CaseStorage as Local
    from caselinker.storage.storage_postgres import CaseStorage as Live
    return {name for cls in (Local, Live) for name in dir(cls) if not name.startswith("_") and callable(getattr(cls, name))}


def _settled(value):
    """``_norm``, with the time of this run and the generated row ids taken out."""
    if isinstance(value, dict):
        return {k: _settled(v) for k, v in value.items() if k not in ("assertion_id", "resolution_id", "assertion_ids")}
    if isinstance(value, list):
        return [_settled(v) for v in value]
    if isinstance(value, str) and re.match(r"\d{4}-\d\d-\d\d[T ]", value) and value[:10] >= (date.today() - timedelta(days=1)).isoformat():
        return "now"
    return value


def _press(case_id: str, day: str | None, **fields) -> dict:
    text = f"Releases say CSAM and child pornography. {case_id}"
    return {
        "id": case_id, "source": "TEST", "source_url": f"https://example.test/{case_id}", "date_range": {"start": day, "end": None},
        "created_at": "2020-01-02T03:04:05", "raw_data": {"source_file": "a.pdf", "case_text": text}, "case_text": text, **fields,
    }


def _press_cases() -> list[dict]:
    return [
        _press("b_same_day", "2021-05-01", platforms_used=["Kik", "Snapchat"], agencies_involved=["Example PD"], organizations=["Example PD"],
               case_demographics={"ages": [9, 12], "region": "Midwest"}, perpetrator_age=34, previous_conviction=True, relationship_to_victim="stranger",
               prosecution_outcome={"booking_status": "sentenced", "charges": ["possession of CSAM"], "sentences": "10 years in prison"}),
        _press("a_same_day", "2021-05-01", source="OTHER", notes="Señor – “quoted” 100% sure?", severity_indicators=["infant"], tags=["t"], victim_count=2,
               victim_demographics={"age_range": {"min": 3, "max": 4}}, perpetrator_registered_sex_offender=True),
        _press("c_no_day", None, source_url=None, raw_data={"source_file": "a.pdf", "source_url": " https://example.test/raw ", "case_text": "x"},
               perpetrator_demographics={"age": 41, "previous_conviction": ["2009"]}),
        _press("d_later", "2023-01-01", source_url="   ", agencies_involved="not a list", organizations=None, platforms_used=None),
    ]


def exercise_every_method(storage, tmp_path: Path, court_cases: list[dict]) -> dict:
    """Call every public method and keep every answer."""
    from caselinker.storage.case_storage_utils import CaseIdCollision
    from caselinker.storage.provenance import FetchedCapture, write_provenance_sidecar

    out: dict = {}

    def keep(name, value):
        assert name not in out
        out[name] = _settled(_norm(value))

    ids = ["b_same_day", "a_same_day", "c_no_day", "d_later", "parity_case", "restore_case_1"]
    keep("empty", [storage.get_case_count(), storage.get_cases_last_updated(), storage.get_all_cases(), storage.get_case("x"),
                   storage.get_cases_by_ids(ids), storage.get_cases_slim_chunk(0, 5), storage.get_ontology_lookup_rows(), storage.list_source_url_rows(),
                   storage.get_source_date_rows(), storage.count_document_values(), storage.count_wording(), storage.get_field_disagreements()])
    storage.init_database()   # a second start changes nothing

    # where a release came from
    page = {"mime_type": "text/html", "normalized_text": "one", "retrieved_at": datetime(2022, 8, 22, tzinfo=UTC)}
    first, second = (FetchedCapture(url=f"https://agency.example/{n}", content=n.encode(), **page) for n in ("one", "two"))
    keep("persist_provenance_models", [storage.persist_provenance_models(*first.to_models()) for _ in range(2)])
    sidecar = write_provenance_sidecar(tmp_path / "two.pdf", [second.to_sidecar_row()])
    keep("import_provenance_sidecar", storage.import_provenance_sidecar(sidecar))
    keep("get_document_version_id_for_url", [storage.get_document_version_id_for_url(f"https://agency.example/{n}") for n in ("one", "two", "three")])
    keep("record_extraction_run", [
        storage.record_extraction_run(code_revision="abc", run_id=run, started_at=datetime(2022, 8, 22, tzinfo=UTC), source_files=["a.pdf"], rule_set_version="r1")
        for run in ("run-1", "run-2")])
    keep("extraction_run_started_at", [storage.extraction_run_started_at(run) for run in ("run-1", "none", "")])

    # press cases, stored alone and in a batch
    pipeline_case = {**_pipeline_case(), "created_at": "2020-01-02T03:04:05", "extraction_run_id": "run-1"}
    keep("store_case", [storage.store_case(pipeline_case), storage.store_case(_case_with_details()), storage.store_case(_case_without_details())])
    broken = _press("e_broken", "2021-01-01", prosecution_outcome={"charges": [object()]})
    keep("store_cases", [storage.store_cases([]), storage.store_cases([*_press_cases()[:2], broken, *_press_cases()[2:]])])
    later = {**_press_cases()[0], "created_at": "2019-01-01T00:00:00", "notes": "second reading", "document_version_id": first.to_models()[1].version_id}
    keep("store again", [storage.store_case(later), storage.store_case(_press_cases()[0])])   # the version it came from is kept
    other_file = _press("a_same_day", "2021-05-01", raw_data={"source_file": "b.pdf"})
    for store, cases in ((storage.store_case, other_file), (storage.store_cases, [_press("f_same_batch", None), other_file])):
        with pytest.raises(CaseIdCollision):
            store(cases)

    # reading them back
    keep("get_case_count", storage.get_case_count())
    keep("get_cases_last_updated", storage.get_cases_last_updated())
    keep("get_case", [storage.get_case(i) for i in [*ids, "e_broken", "f_same_batch"]])
    keep("get_all_cases", [storage.get_all_cases(), storage.get_all_cases(include_raw_data=False)])
    wanted = ["d_later", "parity_case", "none", "", None, "d_later", "a_same_day"]
    keep("get_cases_by_ids", [storage.get_cases_by_ids(wanted), storage.get_cases_by_ids(wanted, include_raw_data=True),
                              storage.get_cases_by_ids([]), storage.get_cases_by_ids([None]), storage.get_cases_by_ids(["none"])])
    keep("get_cases_slim_chunk", [storage.get_cases_slim_chunk(*page) for page in ((0, 4), (4, 4), (90, 4), (-1, 0))])
    keep("get_ontology_lookup_rows", storage.get_ontology_lookup_rows())
    keep("list_source_url_rows", sorted(storage.list_source_url_rows(), key=lambda row: row["id"]))
    keep("get_source_date_rows", sorted(storage.get_source_date_rows()))

    # assertions and resolutions
    run_id, stored = storage.load_case_assertions("parity_case")
    keep("load_case_assertions", [run_id, sorted(_norm(stored), key=str) != [], storage.load_case_assertions("none")])
    keep("loaded assertions", sorted(_settled(_norm(stored)), key=str))
    resolved = processing.assertions_module.resolve(stored)
    storage.append_resolutions("parity_case", run_id, resolved)
    storage.append_resolutions("parity_case", run_id, resolved, [{**stored[0], "assertion_id": "human-1", "method": "human"}])
    keep("apply_reresolve_batch", [storage.apply_reresolve_batch([]), storage.apply_reresolve_batch(
        [{"case_id": "parity_case", "run_id": run_id, "resolutions": resolved, "case": _press("parity_case", "2022-02-02", raw_data=pipeline_case["raw_data"])}])])
    with pytest.raises(RuntimeError, match="store_case failed for e_broken"):   # and the first of the two is taken back
        storage.apply_reresolve_batch([
            {"case_id": "parity_case", "run_id": run_id, "resolutions": resolved, "case": _press("parity_case", "1999-09-09", raw_data=pipeline_case["raw_data"])},
            {"case_id": "e_broken", "run_id": run_id, "resolutions": {}, "case": broken}])
    keep("after a batch that failed", [storage.get_case("parity_case")["date_start"], storage.get_case("e_broken")])
    keep("get_case_assertions", [[_logical_assertions(got), _logical_resolutions(got)] for got in (
        storage.get_case_assertions("parity_case"), storage.get_case_assertions("parity_case", field="age"), storage.get_case_assertions("none"))])
    keep("get_field_disagreements", [storage.get_field_disagreements(), storage.get_field_disagreements(field="age"),
                                     storage.get_field_disagreements(status="partial", limit=1, offset=1)])
    keep("count_assertion_feature_values", [storage.count_assertion_feature_values(()), storage.count_assertion_feature_values(("victim",))])

    # one id for one source file
    index = storage.load_fingerprint_index()
    keep("load_fingerprint_index", {k: sorted(v) if isinstance(v, (set, frozenset)) else v for k, v in vars(index).items()})
    keep("fingerprint_rows", sorted(storage.fingerprint_rows(), key=str))
    keep("backfill_fingerprints", storage.backfill_fingerprints())

    # stored analysis
    groups = [{"id": 1, "cases": [{"id": "a"}, "b", {}], "internal_groups": [{"cases": [{"id": "a"}], "size": 1}], "size": 2}]
    keep("cluster_groups_slim", [storage.get_cluster_groups_slim(6), storage.store_cluster_groups_slim(groups, 6), storage.get_cluster_groups_slim(6),
                                 storage.store_cluster_groups_slim([], 6), storage.get_cluster_groups_slim(6)])
    keep("store_precomputed_clusters", [storage.store_precomputed_clusters({"case_groups": groups}, 7), storage.get_cluster_groups_slim(7),
                                        storage.store_precomputed_clusters("nothing", 7), storage.get_cluster_groups_slim(7)])
    keep("technology_revolver_slim", [storage.get_technology_revolver_slim(6), storage.store_technology_revolver_slim({"chambers": [1], "cached": True}, 6),
                                      storage.get_technology_revolver_slim(6), storage.store_technology_revolver_slim({"other": 1}, 6), storage.get_technology_revolver_slim(6)])
    keep("automated_analysis_slim", [storage.get_automated_analysis_slim(6), storage.store_automated_analysis_slim({"n": 1, "at": date(2020, 1, 1)}, 6),
                                     storage.get_automated_analysis_slim(6), storage.store_automated_analysis_slim(["no"], 6), storage.get_automated_analysis_slim(6)])

    # court cases
    storage.store_case(_press("tx_ag_2021_001", "2021-04-01", case_text=COURT_RELEASE, raw_data={"case_text": COURT_RELEASE},
                              legal_context={"federal_districts": ["Western District of Texas"]}, person_spans=[[28, 42]]))
    left_out: list[str] = []
    keep("store_document_cases", [storage.store_document_cases(court_cases, left_out), left_out])
    court = court_cases[0]["id"]
    keep("get_document_cases", [storage.get_document_cases(), storage.get_document_cases([court]), storage.get_document_cases([])])
    keep("get_document_case", [storage.get_document_case(court), storage.get_document_case("tx_ag_2021_001"), storage.get_case(court), storage.get_case("tx_ag_2021_001")])
    keep("get_document_sequences", storage.get_document_sequences())
    keep("get_document_links", storage.get_document_links())
    keep("count_document_values", storage.count_document_values())
    keep("count_wording", storage.count_wording())
    return out


COURT_RELEASE = "WESTERN DISTRICT OF TEXAS - Quillon Marden, 41, was charged with enticing a minor on Kik."


def _court_cases(tmp_path: Path) -> list[dict]:
    from caselinker.processing.document_kinds import cases_of_kind
    from test_document_store import INDICTMENT, JUDGMENT, pdf   # that file imports this one
    return cases_of_kind("pacer", [pdf(tmp_path / f"pacer_x_case_001_{kind}.pdf", text) for kind, text in (("indictment", INDICTMENT), ("judgment", JUDGMENT))])


def test_every_public_method_answers_the_same_on_both_databases(tmp_path: Path, local_pg, monkeypatch):
    court = _court_cases(tmp_path)
    local, live = _Recorder(_sqlite(tmp_path)), _Recorder(_postgres(local_pg, monkeypatch))
    left, right = exercise_every_method(local, tmp_path, court), exercise_every_method(live, tmp_path, court)
    assert left.keys() == right.keys()
    assert {name for name in left if left[name] != right[name]} == set()
    for storage, reader in ((local, local.read_only(str(tmp_path / "parity.db"))), (live, live.read_only())):
        assert reader.get_all_cases() == storage.get_all_cases()
    assert local.called == live.called == _public_methods()   # a new method is not covered until it is called above
