"""Directories the package ships, with the repo tree as the fallback."""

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
