"""Shipped code names an encoding for every text file, so Windows reads what a Mac wrote (#209)."""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import subprocess
import sys
import tomllib
from contextlib import closing
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _shipped_files():
    """Python files in the folders that pyproject.toml packages."""
    setup = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]
    roots = setup["package-dir"]
    for package in setup["packages"]:
        root = max((r for r in roots if package == r or package.startswith(r + ".")), key=len)
        folder = REPO / roots[root] / package[len(root):].lstrip(".").replace(".", "/")
        yield from sorted(folder.glob("*.py"))


def _text(node) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _reads_or_writes_text(call: ast.Call) -> bool:
    if isinstance(call.func, ast.Name) and call.func.id == "open":
        path_open = False
    elif isinstance(call.func, ast.Attribute):
        if call.func.attr in ("read_text", "write_text"):
            return True
        if call.func.attr != "open":
            return False
        if any(k.arg in ("stream", "filetype") for k in call.keywords):
            return False  # fitz.open(stream=...), a PDF in memory
        # path.open() or path.open("a"). Not pdfplumber.open(path), which takes a path first.
        path_open = not call.args or bool(_text(call.args[0]))
        if not path_open:
            return "t" in "".join(_text(a) for a in call.args[1:2])  # gzip.open(path, "rt")
    else:
        return False
    mode = next((k.value for k in call.keywords if k.arg == "mode"), None)
    if mode is None:
        position = 0 if path_open else 1
        mode = call.args[position] if len(call.args) > position else None
    return "b" not in _text(mode)


def _calls_without_encoding(source: str):
    for call in ast.walk(ast.parse(source)):
        if isinstance(call, ast.Call) and _reads_or_writes_text(call):
            if not any(k.arg == "encoding" for k in call.keywords):
                yield call.lineno


def test_the_check_tells_text_from_binary():
    without = ['open(p)', 'open(p, "w")', 'p.open("a")', 'p.read_text()', 'gzip.open(p, "rt")', 'open(p, mode="r")']
    fine = ['open(p, "rb")', 'p.open("wb")', 'pdfplumber.open(p)', 'fitz.open(stream=b)', 'gzip.open(p, "rb")', 'p.read_text(encoding="utf-8")']
    assert [s for s in without if not list(_calls_without_encoding(s))] == []
    assert [s for s in fine if list(_calls_without_encoding(s))] == []


def test_shipped_code_names_an_encoding_for_every_text_file():
    files = list(_shipped_files())
    assert REPO / "src" / "cli.py" in files and REPO / "run" / "main.py" in files
    missing = [
        f"{path.relative_to(REPO)}:{line}"
        for path in files
        for line in _calls_without_encoding(path.read_text(encoding="utf-8"))
    ]
    assert missing == []


def test_store_keeps_the_text_when_the_terminal_is_cp1252(tmp_path):
    text = "Police in San José said the man’s “cloud” account held the files."
    cases = tmp_path / "cases.json"
    cases.write_text(
        json.dumps([{"id": "case_a", "source": "TEST", "raw_data": {"case_text": text}}], ensure_ascii=False),
        encoding="utf-8",
    )
    db = tmp_path / "cases.db"
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "DATABASE_URL": ""}
    done = subprocess.run(
        [sys.executable, "-m", "caselinker.cli", "store", str(cases), "--db", str(db)],
        env=env, cwd=tmp_path, capture_output=True,
    )
    assert done.returncode == 0, done.stderr.decode("cp1252", "replace")
    with closing(sqlite3.connect(db)) as conn:
        (raw,) = conn.execute("SELECT raw_data FROM cases WHERE id = 'case_a'").fetchone()
    assert json.loads(raw)["case_text"] == text
