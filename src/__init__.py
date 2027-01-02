"""CaseLinker package."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
import tomllib


def get_version() -> str:
    """The version in pyproject.toml when running from a clone, otherwise the installed package's."""
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    if pyproject.is_file():
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        if project.get("name") == "caselinker":
            return project["version"]
    try:
        return importlib.metadata.version("caselinker")
    except importlib.metadata.PackageNotFoundError:
        return "(not installed)"


__version__ = get_version()

__all__ = ["__version__", "get_version"]
