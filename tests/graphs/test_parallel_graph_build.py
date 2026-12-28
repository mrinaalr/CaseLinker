"""Building with several processes gives the same files as building with one (#203)."""
from __future__ import annotations

import os
from concurrent.futures.process import BrokenProcessPool

import pytest

import caselinker.graphs.graph_generate as graph_generate
import caselinker.graphs.parallel as parallel
from caselinker.graphs.features_to_cac import AZICAC_2011_006_FIXTURE
from caselinker.storage.storage import CaseStorage

IDS = [f"aa_2020_{n:03d}" for n in range(1, 7)]


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "cases.db"
    storage = CaseStorage(str(path))
    for case_id in IDS:
        assert storage.store_case({**AZICAC_2011_006_FIXTURE, "id": case_id})
    return path


@pytest.fixture(scope="module")
def one_worker(tmp_path_factory, db):
    """Every file one process writes for the six cases."""
    out = tmp_path_factory.mktemp("one")
    assert graph_generate.generate_graphs(IDS, out, db_path=db)["generated"] == IDS
    files = _files(out)
    assert {"done.txt", "caselinker.nq", f"{IDS[0]}.ttl", f"{IDS[0]}.jsonld"} <= set(files)
    return files


def _files(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_two_workers_write_the_same_files_as_one(tmp_path, db, one_worker):
    before = db.read_bytes()
    result = graph_generate.generate_graphs(IDS + IDS[:2], tmp_path, db_path=db, workers=2)
    assert result["generated"] == IDS   # an id given twice is built once
    assert _files(tmp_path) == one_worker
    assert db.read_bytes() == before


def test_a_stopped_run_continues_and_builds_each_case_once(tmp_path, db, one_worker, monkeypatch):
    def stopped(*args, **kwargs):
        rows = map_in_order(*args, **kwargs)
        yield next(rows)
        yield next(rows)
        rows.close()
        raise KeyboardInterrupt

    map_in_order = parallel.map_in_order
    monkeypatch.setattr(parallel, "map_in_order", stopped)
    with pytest.raises(KeyboardInterrupt):
        graph_generate.generate_graphs(IDS, tmp_path, db_path=db, workers=2)
    assert (tmp_path / "done.txt").read_text().split() == IDS[:2]

    monkeypatch.setattr(parallel, "map_in_order", map_in_order)
    result = graph_generate.generate_graphs(IDS, tmp_path, db_path=db, workers=2)
    assert result["generated"] == IDS[2:]
    assert _files(tmp_path) == one_worker


@pytest.mark.parametrize("workers", [1, 2])
def test_one_broken_case_does_not_stop_the_others(tmp_path, db, workers):
    broken = IDS[2]
    (tmp_path / f"{broken}.ttl").mkdir()   # its file cannot be written
    result = graph_generate.generate_graphs(IDS, tmp_path, db_path=db, workers=workers)
    built = [case_id for case_id in IDS if case_id != broken]
    assert [row["case_id"] for row in result["failed"]] == [broken]
    assert result["generated"] == built
    assert (tmp_path / "done.txt").read_text().split() == built


def test_workers_do_not_share_a_connection(tmp_path, db):
    with pytest.raises(ValueError, match="db_path"):
        graph_generate.generate_graphs(IDS, tmp_path, storage=CaseStorage(str(db)), workers=2)


def test_a_wrong_database_path_is_an_error_and_makes_no_file(tmp_path):
    missing = tmp_path / "typo.db"
    with pytest.raises(FileNotFoundError, match="typo.db"):
        graph_generate.generate_graphs(IDS, tmp_path / "out", db_path=missing, workers=2)
    assert not missing.exists()


def test_opening_postgres_for_a_build_does_not_set_up_tables(monkeypatch):
    import caselinker.storage.storage_postgres as postgres
    from caselinker.graphs.features_to_cac import CaseToCAC

    set_up = []
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:1/none")
    monkeypatch.setattr(postgres, "get_connection", lambda: "connection")
    monkeypatch.setattr(postgres, "return_connection", lambda connection: None)
    monkeypatch.setattr(postgres.CaseStorage, "init_database", lambda self: set_up.append(self))
    assert isinstance(CaseToCAC._open_postgres(), postgres.CaseStorage)
    assert set_up == []


def test_a_case_that_was_not_read_makes_the_command_fail(tmp_path, db, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(graph_generate, "_load_dotenv", lambda: None)
    monkeypatch.setattr(graph_generate, "_open_storage", lambda *_: CaseStorage.read_only(str(db)))
    assert graph_generate.main(["--out", str(tmp_path), "--ids", IDS[0]]) == 0
    assert graph_generate.main(["--out", str(tmp_path), "--ids", IDS[0], "zz_1999_001"]) == 1
    assert "NOT_READ zz_1999_001" in capsys.readouterr().err


def test_a_worker_that_dies_raises_instead_of_hanging():
    with pytest.raises(BrokenProcessPool):
        list(parallel.map_in_order(os._exit, [1, 1, 1], 2))


def test_results_come_in_order_and_do_not_pile_up():
    handed_out = []

    def items():
        for number in range(200):
            handed_out.append(number)
            yield -number

    rows = parallel.map_in_order(abs, items(), 2)
    assert next(rows) == 0
    assert len(handed_out) <= 2 * parallel._AHEAD
    assert list(rows) == list(range(1, 200))
