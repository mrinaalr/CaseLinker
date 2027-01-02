"""What ``pip install`` puts on disk is enough for the site and the MCP tools.

The files the package lists in pyproject.toml are laid out in a temporary site-packages, and a
fresh interpreter uses them from an empty folder with an empty home. The cases are made up.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from caselinker.storage.storage import CaseStorage
from caselinker_mcp import facet_local, paths

ROOT = Path(__file__).resolve().parents[2]
SETUPTOOLS = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
CASE = "other_0000_001"
PAGES = ("/", "/analysis", "/patterns", "/explore", "/lifecycle", "/visualization", "/search", "/audit", "/sources",
         "/under-the-hood", "/crash-course", "/patterns/graph", "/patterns/questions/q01", "/patterns/questions/q02",
         "/patterns/questions/q03", "/api/lifecycle/cases", "/api/lifecycle/cases?source=court", "/api/ontology/pacer",
         "/api/ontology/merged?pool=compare")

OPEN_PAGES = """
import json, re, sys
from fastapi.testclient import TestClient
from caselinker.serve import load_app
client = TestClient(load_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
status, assets = {}, set()
for page in json.loads(sys.argv[1]):
    answer = client.get(page)
    status[page] = answer.status_code
    assets.update(re.findall(r'"(/viz-assets/[^"?]+)', answer.text))
status.update({asset: client.get(asset).status_code for asset in sorted(assets)})
print(json.dumps(status))
"""
CALL_TOOLS = """
import asyncio, json, sys
from caselinker_mcp.server import mcp
async def call(name, args):
    try:
        answer = await mcp.call_tool(name, args)
        return json.loads(answer.content[0].text)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
async def main():
    return {name: await call(name, args) for name, args in json.loads(sys.argv[1]).items()}
print(json.dumps(asyncio.run(main())))
"""


def _package_dir(name: str) -> Path:
    """The folder setuptools maps a package to: its own entry, or its parent's plus the last part."""
    mapped = SETUPTOOLS["package-dir"].get(name)
    if mapped or "." not in name:
        return ROOT / (mapped or name)
    parent, _, last = name.rpartition(".")
    return _package_dir(parent) / last


def _package_files() -> dict[str, Path]:
    """Installed path to source file, for every file the package holds."""
    files = {}
    for name in SETUPTOOLS["packages"]:
        source, target = _package_dir(name), Path(*name.split("."))
        for pattern in ["*.py", *SETUPTOOLS["package-data"].get(name, [])]:
            for path in source.glob(pattern):
                if path.is_file():
                    files[(target / path.relative_to(source)).as_posix()] = path
    return files


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    base = tmp_path_factory.mktemp("installed")
    site = base / "site-packages"
    for target, source in _package_files().items():
        (site / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, site / target)
    CaseStorage(str(base / "cases.db")).store_case(
        {"id": CASE, "source": "Other", "case_text": "Corin Ashcombe, 34, was sentenced to 5 years in prison."})
    return base


def _run(base: Path, code: str, argument, **extra: str):
    """Run code on the installed files from an empty folder. Nothing may be written beside them."""
    site, work = base / "site-packages", base / "work"
    work.mkdir(exist_ok=True)
    env = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}
    env.update(HOME=str(base / "home"), USERPROFILE=str(base / "home"), PYTHONPATH=str(site), DATABASE_URL="", REDIS_URL="",
               PYTHON_DOTENV_DISABLED="1", PYTHONDONTWRITEBYTECODE="1", CASELINKER_NO_WARMUP="1", **extra)
    before = {p for p in site.rglob("*")}
    done = subprocess.run([sys.executable, "-c", code, json.dumps(argument)], cwd=work, env=env, capture_output=True,
                          text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
    assert sorted(str(p.relative_to(site)) for p in set(site.rglob("*")) - before) == []
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_every_page_and_its_styles_open(installed):
    status = _run(installed, OPEN_PAGES, PAGES, CASELINKER_SERVE="1", CASELINKER_SERVE_DB=str(installed / "serve.db"))
    assert {address: code for address, code in status.items() if code != 200} == {}
    assert sum(address.startswith("/viz-assets/") for address in status) > 10


def test_tools_answer_from_the_named_database(installed):
    calls = {
        "describe_pipeline": {}, "diagnose_case": {"case_id": CASE}, "filter_cases_by_jurisdiction": {"case_ids": [CASE]},
        "get_sentencing_stats": {"case_ids": [CASE]}, "record_links": {"case_id": CASE}, "find_ingested_duplicates": {},
        "verify_duplicate_pdf_pages": {}, "get_facet_tree": {"case_ids": [CASE]}, "tree_traversal": {"case_ids": [CASE]},
        "scaffold_extension": {"name": "probe", "field": "probe_field", "value_type": "number"},
    }
    answers = _run(installed, CALL_TOOLS, calls, CASELINKER_DB=str(installed / "cases.db"))
    assert {name: answer["error"] for name, answer in answers.items() if answer.get("error")} == {}
    assert [row["path"] for row in answers["describe_pipeline"]["layers"] if not row["exists"]] == []


def test_tools_say_what_they_need(installed):
    reads_a_database = ("diagnose_case", "filter_cases_by_jurisdiction", "get_sentencing_stats", "record_links",
                        "find_ingested_duplicates", "verify_duplicate_pdf_pages", "get_facet_tree", "tree_traversal")
    takes_an_id = {"diagnose_case", "record_links"}
    takes_ids = set(reads_a_database) - takes_an_id - {"find_ingested_duplicates", "verify_duplicate_pdf_pages"}
    calls = {name: {"case_id": CASE} if name in takes_an_id else {"case_ids": [CASE]} if name in takes_ids else {}
             for name in reads_a_database}
    answers = _run(installed, CALL_TOOLS, {**calls, "run_gate": {}})
    for name in reads_a_database:
        assert "Set CASELINKER_DB to the path of your .db file." in answers[name]["error"], name
    assert "needs a clone" in answers["run_gate"]["error"]


def test_sparql_tool_reads_a_local_file(installed):
    graph = installed / "one.nq"
    graph.write_text('<http://e.org/a> <http://e.org/b> "c" .\n', encoding="utf-8")
    query = {"query": "SELECT ?s WHERE { ?s ?p ?o }", "backend": "nq", "nq_path": str(graph)}
    answer = _run(installed, CALL_TOOLS, {"sparql_query": query})["sparql_query"]
    assert not answer.get("error") and "http://e.org/a" in json.dumps(answer)


def test_extraction_keeps_its_caches_outside_the_package(installed):
    code = """
import json
from caselinker.processing.ml.llm_extraction import llm_config
from caselinker.processing.ml.stanza_cache import StanzaCache, cache_path
StanzaCache(cache_path(), "made-up model").close()
print(json.dumps([cache_path(), llm_config()["cache_path"]]))
"""
    folder = installed / "home" / ".caselinker"
    assert _run(installed, code, None) == [str(folder / "stanza_cache.db"), str(folder / "llm_cache.db")]


def test_the_package_holds_no_cases_graphs_or_pdfs():
    names = [n for n in _package_files() if not n.startswith("caselinker/graphs/vendor/")]
    assert [n for n in names if n.endswith((".pdf", ".db", ".jsonld", ".joblib"))] == []
    assert [n for n in names if "graph_output" in n or "case_stud" in n or n.startswith("state_machines/data")] == []


def test_a_clone_keeps_its_own_folders(monkeypatch):
    monkeypatch.delenv("CASELINKER_DB", raising=False)
    assert paths.IN_CLONE
    assert paths.code_path("run/case_jurisdiction.py") == ROOT / "run" / "case_jurisdiction.py"
    assert paths.code_path("ontology/pipeline") == ROOT / "ontology" / "pipeline"
    assert paths.work_dir() == ROOT
    assert paths.local_db() == ROOT / "caselinker.db"


def test_tree_traversal_ends_when_the_cohort_is_smaller_than_the_sample(monkeypatch):
    case = {"id": CASE, "source": "Other"}
    monkeypatch.setattr(facet_local, "load_cases_by_ids", lambda ids: [dict(case)])
    answer = facet_local.tree_traversal_payload(case_ids=[CASE], targeted_count=25, seed=1)
    assert answer["targeted_sample"]["selected"] == [CASE]
