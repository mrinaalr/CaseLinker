"""Platform trends include every case year, not just 2010 to 2025 (#248)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def api(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "trends.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "")  # unset means the Redis of this machine
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("CASELINKER_NO_WARMUP", "1")
    name = "caselinker_trend_years_app"
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / "run" / "main.py")
    main = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, main)
    spec.loader.exec_module(main)
    for case_id, year, platform in (("a", "2008", "IRC"), ("b", "2025", "Discord"), ("c", "2026", "Telegram"), ("d", None, "Snapchat")):
        assert main.storage.store_case({
            "id": case_id, "source": "TEST", "platforms_used": [platform],
            "date_range": {"start": f"{year}-01-19", "end": f"{year}-01-19"} if year else {},
        })
    with TestClient(main.app) as client:
        yield client


def test_platform_trends_include_2008_2025_2026_and_skip_undated(api):
    trends = api.get("/api/stats-detailed").json()["platform_trends"]
    assert trends["years"] == ["2008", "2025", "2026"]
    assert trends["data"]["2008"]["IRC"] == trends["data"]["2025"]["Discord"] == trends["data"]["2026"]["Telegram"] == 1
    assert "Snapchat" not in trends["platforms"]
