"""Where the tools find code, the local database and a folder to write in.

In a clone everything sits beside this package. After ``pip install`` the same folders are
inside the ``caselinker`` package, the database is the one ``CASELINKER_DB`` names, and files
go to ``~/.caselinker``: nothing is written into site-packages.
"""

from __future__ import annotations

import os
from pathlib import Path

from caselinker.resources import packaged_dir, user_dir

REPO_ROOT = Path(__file__).resolve().parent.parent
IN_CLONE = (REPO_ROOT / "run" / "sparql_proxy.py").is_file()

# Repository folder -> the package that holds it after pip install. Longer paths first.
_PACKAGES = (
    ("ontology/pipeline", "caselinker.graphs"),
    ("ontology", "caselinker.ontology"),
    ("collector", "caselinker.collector"),
    ("data", "caselinker.data"),
    ("run", "caselinker.site"),
    ("src", "caselinker"),
)
NO_DATABASE = "This tool reads a local database. Set CASELINKER_DB to the path of your .db file."


def code_path(relative: str) -> Path:
    """A file or folder of the repository, such as ``src/processing``, where this copy has it."""
    if not IN_CLONE:
        for folder, package in _PACKAGES:
            if relative == folder or relative.startswith(folder + "/"):
                return packaged_dir(package, REPO_ROOT / folder) / relative[len(folder):].lstrip("/")
    return REPO_ROOT / relative


def work_dir() -> Path:
    """Base of relative paths and of everything the tools write."""
    return REPO_ROOT if IN_CLONE else user_dir()


def local_db() -> Path:
    """``CASELINKER_DB``, else the database of the clone. An installed copy has no default."""
    named = os.environ.get("CASELINKER_DB", "").strip()
    if named:
        return Path(named)
    if IN_CLONE:
        return REPO_ROOT / "caselinker.db"
    raise FileNotFoundError(NO_DATABASE)
