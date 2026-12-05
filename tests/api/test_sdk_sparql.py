"""The POST the CASE-UCO SDK sends, and the three bodies it knows how to read."""

from __future__ import annotations

import json

from tests.api.test_api_surface import load_app

SDK_ACCEPT = "application/sparql-results+json, application/ld+json;q=0.9, text/turtle;q=0.8"
SDK_HEADERS = {
    "Accept": SDK_ACCEPT,
    "Content-Type": "application/sparql-query; charset=utf-8",
    "User-Agent": "CASE-UCO-SDK-MCP/1.0",
}


class _Response:
    def __init__(self, content: bytes, status_code: int, media_type: str):
        self.content = content
        self.status_code = status_code
        self.headers = {"content-type": media_type}


class _Client:
    calls = []
    queue = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def aclose(self):
        return None

    async def post(self, url, content=None, headers=None):
        _Client.calls.append({"url": url, "headers": dict(headers or {}), "body": content})
        content_bytes, status, media = _Client.queue.pop(0)
        return _Response(content_bytes, status, media)


def _post(client, query: str):
    return client.post(
        "/sparql",
        content=query.encode("utf-8"),
        headers=SDK_HEADERS,
    )


def test_sdk_post_returns_the_three_shapes_the_sdk_parses(monkeypatch):
    from contextlib import asynccontextmanager

    module = load_app()
    # /sparql does not use the MCP session. Starting that manager twice in one
    # process raises, so this test does not run the app lifespan.
    @asynccontextmanager
    async def _no_lifespan(_application):
        yield

    monkeypatch.setattr(module.app.router, "lifespan_context", _no_lifespan)
    monkeypatch.setattr(module, "_OXIGRAPH_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(module.httpx, "AsyncClient", _Client)
    _Client.calls = []
    _Client.queue = [
        (
            json.dumps(
                {
                    "head": {"vars": ["s"]},
                    "results": {"bindings": [{"s": {"type": "uri", "value": "http://example.org/s"}}]},
                }
            ).encode(),
            200,
            "application/sparql-results+json",
        ),
        (json.dumps({"head": {}, "boolean": True}).encode(), 200, "application/sparql-results+json"),
        (b'{"@id": "http://example.org/s"}', 200, "application/ld+json"),
        (b"<http://example.org/s> <http://example.org/p> <http://example.org/o> .\n", 200, "text/turtle"),
    ]
    from fastapi.testclient import TestClient

    with TestClient(module.app) as client:
        select = _post(client, "SELECT ?s WHERE { ?s ?p ?o }")
        ask = _post(client, "ASK { ?s ?p ?o }")
        construct = _post(client, "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }")
        describe = _post(client, "DESCRIBE ?s WHERE { ?s ?p ?o }")
        update = client.post(
            "/sparql",
            content=b"INSERT DATA { <http://example.org/s> <http://example.org/p> <http://example.org/o> }",
            headers={**SDK_HEADERS, "Content-Type": "application/sparql-update"},
        )

    assert select.status_code == 200
    assert select.headers["content-type"].startswith("application/sparql-results+json")
    body = select.json()
    assert body["head"]["vars"] == ["s"]
    assert isinstance(body["results"]["bindings"], list)

    assert ask.status_code == 200
    assert ask.json()["boolean"] is True

    assert construct.status_code == 200
    assert construct.headers["content-type"].startswith("application/ld+json")
    assert construct.json()["@id"] == "http://example.org/s"

    assert describe.status_code == 200
    assert describe.headers["content-type"].startswith("text/turtle")
    assert b"example.org/s" in describe.content

    assert update.status_code == 405
    assert len(_Client.calls) == 4

    for call in _Client.calls:
        assert call["url"] == "http://127.0.0.1:9/query"
        assert call["headers"]["Accept"] == SDK_ACCEPT
        assert call["headers"]["Content-Type"] == "application/sparql-query"
    assert b"LIMIT 1000" in _Client.calls[0]["body"]
