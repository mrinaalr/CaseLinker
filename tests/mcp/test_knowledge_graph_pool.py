import asyncio
from unittest.mock import AsyncMock

import pytest

from caselinker_mcp import server


@pytest.mark.parametrize("pool", ["full", "universee"])
def test_unknown_pool_does_not_request_another_graph(monkeypatch, pool):
    fetch = AsyncMock(return_value={})
    monkeypatch.setattr(server, "api_get", fetch)
    result = asyncio.run(server.get_knowledge_graph(pool))
    assert all(name in result["error"] for name in ("compare", "all", "universe", "analysis"))
    assert "/api/ontology/cases?pool=full" in result["error"]
    fetch.assert_not_awaited()


@pytest.mark.parametrize("pool, expected", [
    ("", "compare"), ("compare", "compare"), ("all", "all"),
    (" Universe ", "universe"), ("analysis", "analysis"),
])
def test_supported_pool_is_forwarded(monkeypatch, pool, expected):
    graph = {"nodes": [], "edges": []}
    fetch = AsyncMock(return_value=graph)
    monkeypatch.setattr(server, "api_get", fetch)
    assert asyncio.run(server.get_knowledge_graph(pool)) == graph
    fetch.assert_awaited_once_with("/api/ontology/merged", params={"pool": expected})
