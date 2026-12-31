"""CaseLinker package."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
import tomllib


def get_version() -> str:
    """Return the installed package version, or read pyproject.toml in an uninstalled clone."""
    try:
        return importlib.metadata.version("caselinker")
    except importlib.metadata.PackageNotFoundError:
        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        if pyproject.is_file():
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            project_version = data.get("project", {}).get("version")
            if isinstance(project_version, str) and project_version:
                return project_version
        return "(not installed)"


__version__ = get_version()

__all__ = ["__version__", "get_version"]
