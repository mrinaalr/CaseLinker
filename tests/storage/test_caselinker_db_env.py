"""CASELINKER_DB selects the local SQLite database for the web app and graph builder (#202).

DATABASE_URL and ``caselinker serve --db`` keep their place ahead of it. For
the graph builder, a CASELINKER_DB naming a missing file is an error rather
than a silent fallback to another database; the web app creates it empty,
as it does the fallback path. With the setting off, the paths are what
they were.
"""

from __future__ import annotations

import importlib.util
import itertools
import sys
from pathlib import Path

import pytest

import caselinker.graphs.features_to_cac as features_to_cac
import caselinker.graphs.graph_generate as graph_generate
from caselinker.graphs.features_to_cac import CaseToCAC
from caselinker.storage.storage import CaseStorage

ROOT = Path(__file__).resolve().parents[2]
CASE_IDS = ["xx_2022_001", "xx_2022_002"]

_module_counter = itertools.count()


def _make_db(path: Path) -> Path:
    storage = CaseStorage(str(path))
    for case_id in CASE_IDS:
        stored = storage.store_case(
            {
                "id": case_id,
                "source": "FICTIONAL",
                "raw_data": {
                    "case_id": case_id,
                    "case_text": "Fictional case text.",
                    "source_file": "2022 compilation.pdf",
                    # Stored year disagrees with the case-id and file years,
                    # so _year_fixes() has a correction to report.
                    "year": 1992,
                },
            }
        )
        assert stored
    return path


@pytest.fixture()
def env_db(tmp_path, monkeypatch) -> Path:
    path = _make_db(tmp_path / "env.db")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("CASELINKER_SERVE", raising=False)
    monkeypatch.delenv("CASELINKER_SERVE_DB", raising=False)
    monkeypatch.setenv("CASELINKER_DB", str(path))
    return path


def _import_web_main():
    """Import run/main.py fresh, so its import-time storage setup re-runs."""
    name = f"caselinker_run_main_db_env_{next(_module_counter)}"
    spec = importlib.util.spec_from_file_location(name, ROOT / "run" / "main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def test_web_app_and_graph_builder_open_caselinker_db(env_db):
    # Graph builder: ids, year corrections, and the export storage.
    assert graph_generate.load_all_case_ids() == CASE_IDS
    fixes = graph_generate._year_fixes()
    assert {cid: fix["corrected"] for cid, fix in fixes.items()} == {
        case_id: 2022 for case_id in CASE_IDS
    }
    storage, source = graph_generate._open_export_storage()
    assert source == "sqlite"
    assert storage.get_case(CASE_IDS[0])["id"] == CASE_IDS[0]
    assert CaseToCAC._load_from_local_sqlite(CASE_IDS[1])["id"] == CASE_IDS[1]

    # Web app.
    main = _import_web_main()
    assert Path(main.db_path) == env_db
    assert main.storage.get_case_count() == len(CASE_IDS)

    from fastapi.testclient import TestClient

    response = TestClient(main.app).get(f"/api/cases/{CASE_IDS[0]}")
    assert response.status_code == 200
    assert response.json()["id"] == CASE_IDS[0]


def test_missing_caselinker_db_is_an_error_for_the_graph_builder(tmp_path, monkeypatch):
    missing = tmp_path / "absent.db"
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("CASELINKER_SERVE", raising=False)
    monkeypatch.delenv("CASELINKER_SERVE_DB", raising=False)
    monkeypatch.setenv("CASELINKER_DB", str(missing))

    with pytest.raises(FileNotFoundError, match="CASELINKER_DB"):
        graph_generate.load_all_case_ids()
    with pytest.raises(FileNotFoundError, match="CASELINKER_DB"):
        graph_generate._year_fixes()
    with pytest.raises(FileNotFoundError, match="CASELINKER_DB"):
        graph_generate._open_export_storage()
    with pytest.raises(FileNotFoundError, match="CASELINKER_DB"):
        CaseToCAC._open_local_sqlite()
    assert not missing.exists()

    # The web app instead creates the named file empty, as it does the
    # fallback path (and as src/main.py's get_database_path allows).
    main = _import_web_main()
    assert Path(main.db_path) == missing
    assert main.storage.get_case_count() == 0
    assert missing.is_file()


def test_database_url_and_serve_db_stay_ahead_of_caselinker_db(env_db, tmp_path, monkeypatch):
    # DATABASE_URL: the graph builder opens Postgres and never looks at
    # CASELINKER_DB, even when it names a missing file.
    sentinel = object()
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:5432/example")
    monkeypatch.setenv("CASELINKER_DB", str(tmp_path / "absent.db"))
    monkeypatch.setattr(
        CaseToCAC, "_open_postgres", staticmethod(lambda db_url=None: sentinel)
    )
    assert graph_generate._open_export_storage() == (sentinel, "postgres")

    # An explicit db_path argument also stays ahead of the setting.
    assert graph_generate.load_all_case_ids(env_db) == CASE_IDS

    # caselinker serve --db: the web app opens the serve database, not
    # the 2-case CASELINKER_DB.
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("CASELINKER_DB", str(env_db))
    serve_db = tmp_path / "serve.db"
    monkeypatch.setenv("CASELINKER_SERVE", "1")
    monkeypatch.setenv("CASELINKER_SERVE_DB", str(serve_db))
    main = _import_web_main()
    assert Path(main.db_path) == serve_db.resolve()
    assert main.storage.get_case_count() == 0


def test_without_caselinker_db_the_fallback_paths_are_unchanged(tmp_path, monkeypatch):
    fallback_db = _make_db(tmp_path / "caselinker.db")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.delenv("CASELINKER_SERVE", raising=False)
    monkeypatch.delenv("CASELINKER_SERVE_DB", raising=False)
    # Empty/blank counts as unset; it also stops run/main.py's .env loading
    # from supplying a value for this import.
    monkeypatch.setenv("CASELINKER_DB", "  ")

    monkeypatch.setattr(graph_generate, "REPO_ROOT", tmp_path)
    assert graph_generate.load_all_case_ids() == CASE_IDS
    assert set(graph_generate._year_fixes()) == set(CASE_IDS)

    monkeypatch.setattr(features_to_cac, "_REPO_ROOT", tmp_path)
    storage = CaseToCAC._open_local_sqlite()
    assert storage is not None
    assert storage.get_case(CASE_IDS[0])["id"] == CASE_IDS[0]
    assert fallback_db.is_file()

    monkeypatch.setenv("CASELINKER_DB", "")
    import config

    main = _import_web_main()
    assert Path(main.db_path) == ROOT / config.DATABASE_PATH
