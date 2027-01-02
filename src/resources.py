"""Directories the package ships, with the repo tree as the fallback, and where an installed copy writes."""

from __future__ import annotations

import os
from importlib.resources import files
from pathlib import Path


def packaged_dir(package: str, fallback: Path) -> Path:
    """Return the installed copy of ``package`` when it is a real directory.

    A checkout that has not been installed, or a zip import, uses ``fallback``.
    """
    try:
        root = files(package)
        path = Path(os.fspath(root))
    except (ModuleNotFoundError, TypeError, ValueError, OSError, ImportError):
        return fallback
    if path.is_dir():
        return path
    return fallback


def user_dir() -> Path:
    """Where an installed CaseLinker writes: beside the database of ``caselinker serve``, never in site-packages."""
    return Path.home() / ".caselinker"


def cache_dir() -> Path:
    """Where extraction keeps results between runs: the main folder of a clone, else ``user_dir``."""
    package = Path(__file__).resolve().parent
    if package.name == "src":
        return package.parent
    folder = user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder
