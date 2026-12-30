"""Platform trends include every numeric case year, not just 2010 to 2025."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from pathlib import Path


def _extract_year_gate_source() -> str:
    src = Path("run/main.py").read_text()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "get_detailed_stats":
            for child in ast.walk(node):
                if isinstance(child, ast.If):
                    cond = ast.unparse(child.test)
                    if "year and year.isdigit()" in cond:
                        return cond
    raise AssertionError("Could not find platform trend year check in run/main.py")


def _compute_platform_trend_years(cases):
    """Mirror the year-filtering loop in get_detailed_stats using the real condition."""
    cond = _extract_year_gate_source()
    platform_by_year = defaultdict(Counter)
    for case in cases:
        date_range = case.get("date_range") or {}
        start = str(date_range.get("start") or "")
        year = start[:4] if len(start) >= 4 else ""
        if eval(cond, {"year": year}):
            for platform in case.get("platforms_used") or []:
                platform_by_year[year][platform] += 1
    return sorted(platform_by_year.keys()), {y: dict(c) for y, c in platform_by_year.items()}


def test_platform_trends_include_2008_2025_2026_and_skip_undated():
    cases = [
        {"date_range": {"start": "2008-03-14"}, "platforms_used": ["IRC"]},
        {"date_range": {"start": "2025-07-01"}, "platforms_used": ["Discord"]},
        {"date_range": {"start": "2026-01-19"}, "platforms_used": ["Telegram"]},
        {"date_range": {}, "platforms_used": ["Snapchat"]},
    ]
    years, by_year = _compute_platform_trend_years(cases)
    assert years == ["2008", "2025", "2026"]
    assert by_year["2008"] == {"IRC": 1}
    assert by_year["2025"] == {"Discord": 1}
    assert by_year["2026"] == {"Telegram": 1}
    assert "Snapchat" not in str(by_year)
