"""scripts/run/local_oxigraph.sh, run with a stand-in for the Oxigraph program that prints its arguments."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from caselinker.graphs.oxigraph_rebuild import DEFAULT_NQ

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run" / "local_oxigraph.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash script")


def _run(tmp_path, *args):
    cli = tmp_path / "oxigraph"
    cli.write_text('#!/bin/sh\necho "ran: $@"\n')
    cli.chmod(0o755)
    store = tmp_path / "store"
    store.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "CASELINKER_NQ"}
    env.update(CASELINKER_OXIGRAPH_CLI=str(cli), CASELINKER_OXIGRAPH_STORE=str(store))
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)


def test_serve_reads_every_named_graph_by_default(tmp_path):
    done = _run(tmp_path, "serve")
    assert done.returncode == 0
    ran = done.stdout.splitlines()[-1]
    assert ran.startswith("ran: serve-read-only") and "--union-default-graph" in ran.split()


def test_load_defaults_to_the_file_rebuild_oxigraph_writes(tmp_path):
    done = _run(tmp_path, "load")
    assert str(DEFAULT_NQ) in done.stdout + done.stderr


def test_load_stops_when_the_file_is_missing(tmp_path):
    done = _run(tmp_path, "load", str(tmp_path / "none.nq"))
    assert done.returncode == 1
    assert "none.nq" in done.stderr and "rebuild_oxigraph.py --no-load" in done.stderr
    assert "ran:" not in done.stdout
