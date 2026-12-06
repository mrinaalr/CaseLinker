"""caselinker analyze: schema, auto, sql, and sparql. Read-only, JSON, no names."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

from caselinker.cli import main


CASE_TEXT = "Rowan Quinn Brambleton pleaded guilty. Investigators used Kik."


def _store(tmp_path: Path) -> Path:
    db = tmp_path / "cases.db"
    cases = tmp_path / "cases.json"
    cases.write_text(
        json.dumps(
            [
                {
                    "id": "aa_2020_001",
                    "source": "TEST",
                    "platforms_used": ["Kik"],
                    "case_topics": ["possession"],
                    "raw_data": {"case_text": CASE_TEXT},
                }
            ]
        ),
        encoding="utf-8",
    )
    assert main(["store", str(cases), "--db", str(db)]) == 0
    return db


def _json(capsys) -> dict:
    out = capsys.readouterr().out
    return json.loads(out)


class _Oxigraph(threading.Thread):
    """Enough of Oxigraph's /query and /store for graph-load and analyze."""

    def __init__(self):
        super().__init__(daemon=True)
        self.quads = 0
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def _handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                path = self.path.split("?", 1)[0]
                if path == "/store":
                    owner.quads += len([line for line in body.splitlines() if line.strip()])
                    self.send_response(204)
                    self.end_headers()
                    return
                if path == "/query":
                    query = _query_of(body, self.headers.get("Content-Type") or "")
                    payload = _answer(query, owner.quads)
                    data = json.dumps(payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/sparql-results+json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, fmt, *args):
                return

        return Handler

    def run(self):
        self.httpd.serve_forever()

    def stop(self):
        self.httpd.shutdown()


def _query_of(body: bytes, content_type: str) -> str:
    text = body.decode()
    if "sparql-query" in content_type:
        return text
    return parse_qs(text).get("query", [""])[0]


def _answer(query: str, quads: int) -> dict:
    if " a ?type" in query:
        return {
            "head": {"vars": ["type", "n"]},
            "results": {
                "bindings": [
                    {
                        "type": {"type": "uri", "value": "http://example.test/Thing"},
                        "n": {"type": "literal", "value": "1"},
                    }
                ]
            },
        }
    if "GROUP BY ?p" in query:
        return {
            "head": {"vars": ["p", "n"]},
            "results": {
                "bindings": [
                    {
                        "p": {"type": "uri", "value": "http://example.test/p"},
                        "n": {"type": "literal", "value": "1"},
                    }
                ]
            },
        }
    if "COUNT(*)" in query:
        return {
            "head": {"vars": ["n"]},
            "results": {"bindings": [{"n": {"type": "literal", "value": str(quads)}}]},
        }
    return {
        "head": {"vars": ["s"]},
        "results": {"bindings": [{"s": {"type": "literal", "value": "aa_2020_001"}}]},
    }


@pytest.fixture
def oxigraph(monkeypatch, tmp_path):
    monkeypatch.setenv("SPARQL_REBUILD_LOCK", str(tmp_path / "rebuild.lock"))
    server = _Oxigraph()
    server.start()
    yield server
    server.stop()


def test_schema_sql_and_auto_on_a_fresh_store(tmp_path, capsys):
    db = _store(tmp_path)
    capsys.readouterr()

    assert main(["analyze", "schema", "--db", str(db)]) == 0
    schema = _json(capsys)
    tables = {table["name"]: [col["name"] for col in table["columns"]] for table in schema["sqlite"]["tables"]}
    assert "id" in tables["cases"]
    assert schema["graph"] is None

    assert main(["analyze", "sql", "--db", str(db), "SELECT id, source FROM cases"]) == 0
    rows = _json(capsys)["rows"]
    assert rows == [{"id": "aa_2020_001", "source": "TEST"}]

    assert main(["analyze", "sql", "--db", str(db), "DELETE FROM cases"]) == 1
    err = capsys.readouterr()
    assert err.out == ""
    assert "SELECT" in err.err
    assert main(["analyze", "sql", "--db", str(db), "SELECT COUNT(*) AS n FROM cases"]) == 0
    assert _json(capsys)["rows"] == [{"n": 1}]

    assert main(["analyze", "sql", "--db", str(db), "SELECT id FROM cases; DROP TABLE cases"]) == 1
    assert capsys.readouterr().out == ""

    assert main(["analyze", "auto", "--db", str(db)]) == 0
    auto = _json(capsys)
    blob = json.dumps(auto)
    assert "aa_2020_001" in blob
    assert "Kik" in blob
    assert "Brambleton" not in blob
    assert "brambleton" not in blob
    assert "Rowan" not in blob
    assert "[PERSON]" in blob

    assert main(["analyze", "auto", "--db", str(db), "--tags", "platforms_used:Kik"]) == 0
    threaded = _json(capsys)
    assert "aa_2020_001" in threaded["intersection_cases"]
    assert "Brambleton" not in json.dumps(threaded)


def test_sparql_against_a_graph_load_store(tmp_path, oxigraph, capsys):
    db = _store(tmp_path)
    capsys.readouterr()
    nq = tmp_path / "one.nq"
    nq.write_text(
        "<http://example.test/s> <http://example.test/p> <http://example.test/o> "
        "<http://example.test/g> .\n",
        encoding="utf-8",
    )
    assert main(["graph-load", "--oxigraph-url", oxigraph.url, str(nq)]) == 0
    capsys.readouterr()

    assert main(["analyze", "schema", "--db", str(db), "--oxigraph-url", oxigraph.url]) == 0
    schema = _json(capsys)
    assert schema["graph"]["classes"] == [{"iri": "http://example.test/Thing", "count": 1}]
    assert schema["graph"]["properties"] == [{"iri": "http://example.test/p", "count": 1}]

    assert main(
        ["analyze", "sparql", "--oxigraph-url", oxigraph.url, "SELECT ?s WHERE { ?s ?p ?o }"]
    ) == 0
    assert _json(capsys)["results"]["bindings"][0]["s"]["value"] == "aa_2020_001"

    assert main(
        ["analyze", "sparql", "--oxigraph-url", oxigraph.url, "INSERT DATA { <a> <b> <c> }"]
    ) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Update" in captured.err

    service = "SELECT ?s WHERE { SERVICE <http://example.test/sparql> { ?s ?p ?o } }"
    assert main(["analyze", "sparql", "--oxigraph-url", oxigraph.url, service]) == 1
    assert "SERVICE" in capsys.readouterr().err


def test_bad_sql_exits_1(tmp_path, capsys):
    db = _store(tmp_path)
    capsys.readouterr()
    assert main(["analyze", "sql", "--db", str(db), "SELEC"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip()
