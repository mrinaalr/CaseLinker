"""Read-only analysis for the caselinker command.

schema, auto, sql, and sparql write JSON for a local database or Oxigraph.
Nothing here writes the corpus. auto output is case ids and features, with
person-name tokens from the stored text masked.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import urlencode

import httpx
from rdflib.plugins.sparql.algebra import translateQuery
from rdflib.plugins.sparql.parser import parseQuery, parseUpdate
from rdflib.plugins.sparql.parserutils import CompValue

from caselinker.analysis.analysis import run_automated_analysis, tag_threader
from caselinker.analysis.scope import court_cases, join
from caselinker.processing.field_assertions import people_mask
from caselinker.storage.storage import CaseStorage, get_connection


class AnalyzeFailure(Exception):
    """A query or store the command cannot run. The message is safe for stderr."""


_WRITE_SQL = re.compile(
    r"(?is)\b(insert|update|delete|drop|alter|create|attach|detach|replace|vacuum|"
    r"reindex|begin|commit|rollback|pragma|load_extension)\b"
)


def sqlite_schema(db_path: str) -> Dict[str, Any]:
    """Tables and columns of an existing SQLite file, opened read-only."""
    conn = _ro_connection(db_path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        described = []
        for name in tables:
            columns = [
                {"name": col[1], "type": col[2] or ""}
                for col in conn.execute(f"PRAGMA table_info({_quote_ident(name)})")
            ]
            described.append({"name": name, "columns": columns})
        return {"tables": described}
    finally:
        conn.close()


def graph_schema(oxigraph_url: str, *, timeout_s: float = 60.0) -> Dict[str, Any]:
    """Classes and predicates present in the Oxigraph at oxigraph_url."""
    classes = _sparql_json(
        oxigraph_url,
        "SELECT ?type (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a ?type } "
        "GROUP BY ?type ORDER BY DESC(?n)",
        timeout_s=timeout_s,
    )
    properties = _sparql_json(
        oxigraph_url,
        "SELECT ?p (COUNT(*) AS ?n) WHERE { ?s ?p ?o } GROUP BY ?p ORDER BY DESC(?n)",
        timeout_s=timeout_s,
    )
    return {
        "classes": _counted(classes, "type"),
        "properties": _counted(properties, "p"),
    }


def schema(db_path: str, oxigraph_url: str = "") -> Dict[str, Any]:
    payload: Dict[str, Any] = {"sqlite": sqlite_schema(db_path), "graph": None}
    url = (oxigraph_url or "").strip()
    if url:
        payload["graph"] = graph_schema(url)
    return payload


def sql_query(db_path: str, query: str) -> Dict[str, Any]:
    """One read-only SELECT. The connection is SQLite mode=ro."""
    statement = _validate_select(query)
    conn = _ro_connection(db_path)
    try:
        conn.row_factory = sqlite3.Row
        try:
            cursor = conn.execute(statement)
        except sqlite3.Error as exc:
            raise AnalyzeFailure(str(exc)) from exc
        rows = [dict(row) for row in cursor.fetchall()]
        columns = list(rows[0].keys()) if rows else [d[0] for d in cursor.description or ()]
        return {"columns": columns, "rows": rows}
    finally:
        conn.close()


def auto(db_path: str, tags: Sequence[str] = (), scope: str = "all") -> Dict[str, Any]:
    """run_automated_analysis, or tag_threader when tags are category:value, over one scope of the corpus."""
    cases = _load_cases(db_path, scope)
    texts = _case_texts(cases)
    if tags:
        selected = [_parse_tag(item) for item in tags]
        payload: Dict[str, Any] = tag_threader(cases, selected)
    else:
        payload = run_automated_analysis(cases)
    return _scrub(payload, _name_words(texts))


def wording(db_path: str) -> Dict[str, Any]:
    """What releases and court filings call child sexual abuse material, and how often."""
    if not Path(db_path).is_file():
        raise AnalyzeFailure(f"Database not found: {db_path}")
    return CaseStorage.read_only(db_path).count_wording()


def sparql_query(oxigraph_url: str, query: str, *, timeout_s: float = 60.0) -> Dict[str, Any]:
    """SELECT or ASK against oxigraph_url. Update, SERVICE, and other forms are rejected."""
    text = _validate_sparql(query)
    return _sparql_json(oxigraph_url, text, timeout_s=timeout_s)


def read_query(query: str, file_path: str) -> str:
    """Positional query, --file, or '-' for stdin. The caller passes stdin text for '-'."""
    if query and file_path:
        raise AnalyzeFailure("Pass a query or --file, not both.")
    if file_path:
        path = Path(file_path)
        if not path.is_file():
            raise AnalyzeFailure(f"Query file not found: {file_path}")
        return path.read_text(encoding="utf-8")
    if not query:
        raise AnalyzeFailure("Missing query. Pass one, --file, or '-'.")
    return query


def _ro_connection(db_path: str) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.is_file():
        raise AnalyzeFailure(f"Database not found: {db_path}")
    storage = CaseStorage.read_only(str(path))
    try:
        return get_connection(storage.db_path)
    except sqlite3.Error as exc:
        raise AnalyzeFailure(str(exc)) from exc


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _validate_select(query: str) -> str:
    text = (query or "").strip()
    if not text:
        raise AnalyzeFailure("Missing SQL query.")
    if "--" in text or "/*" in text:
        raise AnalyzeFailure("SQL comments are not allowed.")
    core = text.rstrip().rstrip(";")
    if ";" in core:
        raise AnalyzeFailure("Multiple SQL statements are not allowed.")
    if not re.match(r"(?is)^\s*(select|with)\b", core):
        raise AnalyzeFailure("Only a single SELECT statement is allowed.")
    if _WRITE_SQL.search(core):
        raise AnalyzeFailure("Only a read-only SELECT is allowed.")
    if re.match(r"(?is)^\s*with\b", core) and not re.search(r"(?is)\bselect\b", core):
        raise AnalyzeFailure("Only a single SELECT statement is allowed.")
    return core


def _validate_sparql(query: str) -> str:
    text = (query or "").strip()
    if not text:
        raise AnalyzeFailure("Missing SPARQL query.")
    try:
        parsed = parseQuery(text)
    except Exception as query_exc:
        try:
            parseUpdate(text)
        except Exception:
            raise AnalyzeFailure(f"Could not parse SPARQL query: {query_exc}") from query_exc
        raise AnalyzeFailure("SPARQL Update is not allowed. Submit SELECT or ASK.") from query_exc
    kind = str(parsed[1].name)
    if kind not in ("SelectQuery", "AskQuery"):
        raise AnalyzeFailure("Only SELECT and ASK are allowed.")
    try:
        algebra = translateQuery(parsed).algebra
    except Exception as exc:
        raise AnalyzeFailure(f"Could not compile SPARQL query: {exc}") from exc
    if _has_service(algebra):
        raise AnalyzeFailure("SPARQL SERVICE is not allowed.")
    return text


def _has_service(node: object) -> bool:
    if isinstance(node, CompValue):
        if node.name == "ServiceGraphPattern":
            return True
        return any(_has_service(value) for value in node.values())
    if isinstance(node, (list, tuple)):
        return any(_has_service(value) for value in node)
    return False


def _sparql_json(oxigraph_url: str, query: str, *, timeout_s: float) -> Dict[str, Any]:
    base = (oxigraph_url or "").strip().rstrip("/")
    if not base:
        raise AnalyzeFailure("sparql requires --oxigraph-url.")
    try:
        response = httpx.post(
            f"{base}/query",
            content=urlencode({"query": query}),
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/sparql-results+json",
            },
            timeout=timeout_s,
        )
    except httpx.HTTPError as exc:
        raise AnalyzeFailure(f"Oxigraph request failed: {type(exc).__name__}") from exc
    if response.status_code >= 400:
        detail = response.text[:300].replace("\n", " ")
        raise AnalyzeFailure(f"Oxigraph HTTP {response.status_code}: {detail}")
    try:
        payload = response.json()
    except json.JSONDecodeError as exc:
        raise AnalyzeFailure("Oxigraph did not return JSON.") from exc
    if not isinstance(payload, dict):
        raise AnalyzeFailure("Oxigraph did not return a JSON object.")
    return payload


def _counted(payload: Dict[str, Any], var: str) -> List[Dict[str, Any]]:
    rows = ((payload.get("results") or {}).get("bindings") or [])
    out = []
    for binding in rows:
        iri = ((binding.get(var) or {}).get("value") or "").strip()
        if not iri:
            continue
        raw = (binding.get("n") or {}).get("value")
        try:
            count = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            count = None
        out.append({"iri": iri, "count": count})
    return out


def _load_cases(db_path: str, scope: str = "all") -> List[Dict[str, Any]]:
    court = court_cases(CaseStorage.read_only(db_path)) if scope != "press" and Path(db_path).is_file() else []
    if scope == "pacer":
        return court
    conn = _ro_connection(db_path)
    try:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT id, source, source_url, date_start, date_end, victim_count, "
                "relationship_to_victim, platforms_used, severity_indicators, case_topics, "
                "tags, notes, raw_data, extracted_features FROM cases ORDER BY id"
            ).fetchall()
        except sqlite3.Error as exc:
            raise AnalyzeFailure(str(exc)) from exc
    finally:
        conn.close()
    cases = []
    for row in rows:
        case = dict(row)
        for key in ("platforms_used", "severity_indicators", "case_topics", "tags"):
            case[key] = _json_list(case.get(key))
        raw = _json_object(case.get("raw_data"))
        features = _json_object(case.get("extracted_features"))
        case["raw_data"] = raw
        case["extracted_features"] = features
        text = ""
        if isinstance(raw, dict):
            text = raw.get("case_text") or raw.get("text") or ""
        if not text and isinstance(features, dict):
            stored = features.get("case_text")
            text = stored if isinstance(stored, str) else ""
        case["case_text"] = text if isinstance(text, str) else ""
        if isinstance(features, dict):
            for key, value in features.items():
                case.setdefault(key, value)
        cases.append(case)
    return join(cases, court)


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value.strip():
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _json_object(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _case_texts(cases: Sequence[Dict[str, Any]]) -> List[str]:
    texts = []
    for case in cases:
        for key in ("case_text", "notes"):
            value = case.get(key)
            if isinstance(value, str) and value:
                texts.append(value)
        raw = case.get("raw_data")
        if isinstance(raw, dict):
            for value in raw.values():
                if isinstance(value, str):
                    texts.append(value)
    return texts


def _name_words(texts: Iterable[str]) -> set[str]:
    words: set[str] = set()
    for text in texts:
        words.update(people_mask.person_surnames(text))
        for pattern in people_mask._PERSON_CUES:
            for match in pattern.finditer(text or ""):
                for token in people_mask._person_tokens(match.group(1)):
                    core = token.strip(".,’'").strip(".")
                    if len(core) > 2 and not core.isupper():
                        words.add(core)
    return {word for word in words if word}


def _scrub(value: Any, words: set[str]) -> Any:
    if not words:
        return value
    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True)) + r")\b",
        re.IGNORECASE,
    )

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            return pattern.sub("[PERSON]", item)
        if isinstance(item, list):
            return [walk(part) for part in item]
        if isinstance(item, dict):
            return {key: walk(part) for key, part in item.items()}
        return item

    return walk(value)


def _parse_tag(item: str) -> Dict[str, str]:
    text = (item or "").strip()
    if ":" not in text:
        raise AnalyzeFailure("Each --tags value must be category:tag.")
    category, tag = text.split(":", 1)
    category, tag = category.strip(), tag.strip()
    if not category or not tag:
        raise AnalyzeFailure("Each --tags value must be category:tag.")
    return {"category": category, "tag": tag}
