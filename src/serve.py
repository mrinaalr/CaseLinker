"""Local API for `caselinker serve`.

Binds 127.0.0.1 only. The database is a new SQLite file, not the hosted corpus
and not the checkout's caselinker.db, unless --db names one. Railway keeps
starting run/main.py with HOST and PORT.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def serve_database_path(explicit: str = "") -> Path:
    """Path of the serve database. Creates the parent directory only."""
    raw = (explicit or os.environ.get("CASELINKER_SERVE_DB", "")).strip()
    path = Path(raw).expanduser() if raw else Path.home() / ".caselinker" / "serve.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def site_dir() -> Path:
    """Directory that holds main.py: the installed package, or this checkout's run/."""
    try:
        import caselinker.site as site
    except ImportError:
        site = None
    if site is not None and site.__file__:
        packaged = Path(site.__file__).resolve().parent
        if (packaged / "main.py").is_file():
            return packaged
    checkout = Path(__file__).resolve().parent.parent / "run"
    if (checkout / "main.py").is_file():
        return checkout
    raise FileNotFoundError("The CaseLinker site is not installed. pip install 'caselinker[web]'")


def load_app():
    """Import the FastAPI app. Caller has already set CASELINKER_SERVE*."""
    run_dir = site_dir()
    inserted = str(run_dir)
    if inserted not in sys.path:
        sys.path.insert(0, inserted)
    import main

    return main.app


def run_app(app, port: int) -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=port, reload=False)


def serve(port: int = 8000, db_path: str = "") -> int:
    try:
        import uvicorn  # noqa: F401
    except ImportError:
        print("caselinker serve needs the web extra: pip install 'caselinker[web]'", file=sys.stderr)
        return 1
    db = serve_database_path(db_path)
    previous = {
        "CASELINKER_SERVE": os.environ.get("CASELINKER_SERVE"),
        "CASELINKER_SERVE_DB": os.environ.get("CASELINKER_SERVE_DB"),
        "DATABASE_URL": os.environ.get("DATABASE_URL"),
    }
    os.environ["CASELINKER_SERVE"] = "1"
    os.environ["CASELINKER_SERVE_DB"] = str(db)
    # A checkout .env may name a hosted DATABASE_URL. serve does not use it.
    os.environ.pop("DATABASE_URL", None)
    try:
        try:
            app = load_app()
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        run_app(app, port)
        return 0
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
