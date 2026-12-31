"""CaseLinker MCP server — structured tools over the CaseLinker REST API."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from caselinker_mcp.client import BULK_TIMEOUT, DEFAULT_TIMEOUT, api_get, api_post, require_caselinker_key
from caselinker_mcp.tag_categories import (
    UnknownTagError,
    ingest_unique_tags,
    live_tag_categories,
    resolve_tags,
    unknown_tag_error_payload,
)

PORT = int(os.getenv("PORT", 8001))
MCP_TRANSPORT = os.getenv("MCP_TRANSPORT", "stdio")


def collector_disk_write_enabled() -> bool:
    """Collector WRITE tools write to the MCP host disk.

    Local stdio / local FastAPI mounts: enabled (PDFs land on the researcher's machine).
    Railway hosted MCP: disabled (ephemeral FS; callers never see the files).

    Override with MCP_COLLECTOR_WRITE=1|0.
    """
    flag = os.getenv("MCP_COLLECTOR_WRITE", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return True
    if flag in {"0", "false", "no", "off"}:
        return False
    # Railway injects these on every hosted service.
    if os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_NAME"):
        return False
    return True


_COLLECTOR_WRITE_ENABLED = collector_disk_write_enabled()

_GRAPH_TTL = 7200
_GRAPH_KEY_PREFIX = "caselinker:mcp:graph:"
_graph_store: dict[str, dict[str, Any]] = {}

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ONTOLOGY_DIR = _REPO_ROOT / "ontology"
_RUN_DIR = _REPO_ROOT / "run"
if str(_ONTOLOGY_DIR / "pipeline") not in sys.path:
    sys.path.insert(0, str(_ONTOLOGY_DIR / "pipeline"))
if str(_RUN_DIR) not in sys.path:
    sys.path.insert(0, str(_RUN_DIR))

_redis_available = False
try:
    from redis_cache import REDIS_AVAILABLE as _redis_available
    from redis_cache import get_cached as _redis_get_cached
    from redis_cache import set_cached as _redis_set_cached
except ImportError:
    _redis_get_cached = None
    _redis_set_cached = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [caselinker_mcp] %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("caselinker_mcp")

# mcp 2.x: transport paths/security are passed to sse_app()/streamable_http_app(), not the ctor.
# message_path without trailing slash: Mount("/messages/") 307-redirects POST /messages,
# which breaks MCP clients that strip the slash when parsing the SSE endpoint event.
mcp = MCPServer("CaseLinker")
_mcp_transport_security: TransportSecuritySettings | None = None
_MCP_SSE_MESSAGE_PATH = "/messages"
_MCP_STREAMABLE_HTTP_PATH = "/"
_MCP_SSE_PATH = "/sse"

_SOURCES: list[dict[str, str]] = [
    {"code": "AZICAC", "name": "Arizona ICAC", "description": "Annual case reports and arrests"},
    {"code": "NCMEC", "name": "National Center for Missing & Exploited Children", "description": "Case summaries and CyberTipline-related publications"},
    {"code": "GBI", "name": "Georgia Bureau of Investigation", "description": "CEACC / Georgia ICAC press releases"},
    {"code": "IDAHO ICAC", "name": "Idaho Office of the Attorney General", "description": "ICAC newsroom press releases"},
    {"code": "TEXAS AG", "name": "Texas Office of the Attorney General", "description": "Cyber Crimes / ICAC-related press releases"},
    {"code": "MICHIGAN ICAC", "name": "Michigan State Police", "description": "MSP newsroom ICAC releases"},
    {"code": "SVICAC", "name": "Silicon Valley ICAC", "description": "Regional In The News articles"},
    {"code": "TBI ICAC", "name": "Tennessee Bureau of Investigation", "description": "TBI newsroom ICAC search results"},
    {"code": "SCAG ICAC", "name": "South Carolina Attorney General", "description": "ICAC-tagged news releases"},
    {"code": "NEWYORK SP", "name": "New York State Police", "description": "NYSP newsroom ICAC keyword search"},
    {"code": "ILLINOIS AG", "name": "Illinois Attorney General", "description": "ICAC press release search"},
    {"code": "PA AG", "name": "Pennsylvania Office of the Attorney General", "description": "Child Predator / ICAC-related releases"},
    {"code": "NJ AG", "name": "New Jersey Office of the Attorney General", "description": "ICAC site search"},
    {"code": "WCSO", "name": "Washoe County Sheriff's Office", "description": "Nevada ICAC newsroom search"},
    {"code": "DOJ CEOS", "name": "U.S. DOJ CEOS", "description": "Child Exploitation and Obscenity Section press releases (includes CEOS archives harvest)"},
    {"code": "DOJ SAFE CHILDHOOD", "name": "U.S. DOJ Project Safe Childhood", "description": "USAO/OPA Project Safe Childhood prosecutions (includes AI-CSAM topic harvest under PSC)"},
    {"code": "USSS", "name": "U.S. Secret Service", "description": "ICAC-related newsroom press releases"},
    {"code": "US MARSHALS", "name": "U.S. Marshals Service", "description": "Press releases on child predators and recovered minors"},
    {"code": "NCIS", "name": "Naval Criminal Investigative Service", "description": "Child exploitation investigation press releases"},
    {"code": "ICE", "name": "U.S. Immigration and Customs Enforcement", "description": "HSI child-exploitation press releases"},
    {"code": "CBP", "name": "U.S. Customs and Border Protection", "description": "Child sexual exploitation border enforcement releases"},
    {"code": "ARMY CID", "name": "U.S. Army Criminal Investigation Division", "description": "ICAC releases"},
    {"code": "AF OSI", "name": "U.S. Air Force Office of Special Investigations", "description": "CSAM and exploitation press releases"},
    {"code": "AFP", "name": "Australian Federal Police", "description": "Child exploitation media releases"},
    {"code": "QPS", "name": "Queensland Police Service", "description": "Child exploitation news posts"},
    {"code": "BRAZIL PF", "name": "Brazil Federal Police", "description": "Child sexual abuse operation press releases, translated locally from Portuguese"},
    {"code": "EUROPOL", "name": "Europol", "description": "Child sexual exploitation operation press releases"},
    {"code": "NCA", "name": "National Crime Agency", "description": "Child sexual abuse prosecution press releases"},
    {"code": "ALERT ICE", "name": "Alberta Law Enforcement Response Teams, Internet Child Exploitation Unit", "description": "Charge, arrest, and sentencing releases"},
    {"code": "MDSP", "name": "Maryland State Police", "description": "Child Exploitation Unit arrest releases"},
    {"code": "SCOTLAND POLICE", "name": "Police Scotland", "description": "Child sexual abuse and indecent-image sentencing releases"},
    {"code": "NOVA ICAC", "name": "Northern Virginia–DC Internet Crimes Against Children Task Force", "description": "Task force press releases"},
    {"code": "MN BCA", "name": "Minnesota Bureau of Criminal Apprehension", "description": "Predatory-crimes and ICAC releases"},
    {"code": "NBI", "name": "Philippines National Bureau of Investigation", "description": "Child sexual abuse and exploitation arrest releases"},
    {"code": "GARDA", "name": "An Garda Síochána", "description": "Online Child Exploitation Unit and Child Trafficking and Pornography Act releases"},
]


async def _ensure_live_tag_categories() -> dict[str, str]:
    """Warm the live tag→category cache from GET /api/tags (best-effort)."""
    cached = live_tag_categories()
    if cached:
        return cached
    try:
        result = await api_get("/api/tags")
        if isinstance(result, dict):
            return ingest_unique_tags(result)
    except Exception:
        logger.exception("Failed to warm live tag categories from /api/tags")
    return live_tag_categories()


async def _tags_to_api_payload(tags: list[str]) -> list[dict[str, str]]:
    """Resolve plain MCP tags to API payload; raises UnknownTagError on unknowns."""
    live = await _ensure_live_tag_categories()
    return resolve_tags(tags, live=live)


def _truthy_env(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _public_base_url() -> str | None:
    """Resolve the public HTTPS base URL for MCP host/origin allowlists."""
    for key in ("MCP_PUBLIC_URL", "CASELINKER_API_URL", "RAILWAY_STATIC_URL"):
        raw = os.getenv(key, "").strip()
        if raw:
            return raw if "://" in raw else f"https://{raw}"
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if domain:
        return f"https://{domain}"
    return None


def configure_mcp_deployment() -> TransportSecuritySettings | None:
    """Build TransportSecuritySettings for reverse-proxy deployment (Railway, etc.).

    mcp 2.x no longer stores transport_security on ``mcp.settings`` — callers pass the
    returned object into ``sse_app()`` / ``streamable_http_app()``. Session POST paths are
    relative and built from ASGI root_path + message_path. Railway 421 comes from
    transport_security rejecting Host headers outside the allowlist.
    """
    global _mcp_transport_security

    if _truthy_env("MCP_DISABLE_DNS_REBINDING"):
        _mcp_transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False,
        )
        logger.info("MCP DNS rebinding protection disabled")
        return _mcp_transport_security

    allowed_hosts: list[str] = [
        h.strip() for h in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()
    ]
    allowed_origins: list[str] = [
        o.strip() for o in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if o.strip()
    ]

    if not allowed_hosts:
        base = _public_base_url()
        if base:
            parsed = urlparse(base)
            host = parsed.hostname
            if host:
                allowed_hosts = [host, f"{host}:*"]
                if not allowed_origins:
                    scheme = parsed.scheme or "https"
                    port = f":{parsed.port}" if parsed.port else ""
                    allowed_origins = [f"{scheme}://{host}{port}", f"{scheme}://{host}:*"]

    if allowed_hosts:
        _mcp_transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        )
        logger.info("MCP transport_security hosts=%s origins=%s", allowed_hosts, allowed_origins)
    else:
        # Mounted apps default host=127.0.0.1 which auto-enables localhost-only
        # DNS protection — pass an explicit disable when no public host is known.
        _mcp_transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False,
        )
        logger.info("MCP transport_security: DNS rebinding off (no public host configured)")
    return _mcp_transport_security


def _fix_mcp_message_post_routes(starlette_app: Any) -> Any:
    """Serve POST /messages?session_id=... without a 307 trailing-slash redirect.

    MCPServer may register Mount("/messages/", ...) which redirects bare /messages.
    Normalize to Mount("/messages", ...) so the ASGI handler is invoked directly.

    With ``redirect_slashes=False`` on the inner router, Starlette no longer 307s
    bare ``/messages`` to ``/messages/``, but the Mount regex still only fully
    matches ``/messages/...``. Prepend an exact ``Route("/messages", …)`` so the
    URL advertised in the SSE ``endpoint`` event is handled without a redirect.

    The Route wrapper must not return a Starlette Response — ``handle_post_message``
    is an ASGI app that sends the response itself (same pattern as MCPServer's Mount).
    """
    from starlette.routing import Mount, Route

    messages_handler: Any | None = None
    patched: list[Any] = []
    for route in starlette_app.routes:
        if isinstance(route, Mount) and route.path.rstrip("/") == "/messages":
            messages_handler = route.app
            patched.append(Mount("/messages", app=route.app))
        else:
            patched.append(route)

    if messages_handler is not None:

        async def _messages_exact(request: Any) -> None:
            await messages_handler(request.scope, request.receive, request._send)

        patched.insert(0, Route("/messages", endpoint=_messages_exact, methods=["POST"]))

    starlette_app.router.routes = patched
    return starlette_app


_SSE_STREAM_PATH = "/sse"
_NON_SSE_STREAM_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _sse_misroute_response_body(scope: dict[str, Any]) -> dict[str, Any]:
    """Build JSON body for POST (etc.) mistakenly sent to the SSE stream URL."""
    root_path = scope.get("root_path", "").rstrip("/")
    messages_example = f"{root_path}/messages?session_id=<from SSE endpoint event>"
    base = _public_base_url()
    streamable_url = f"{base.rstrip('/')}/mcp-http/" if base else f"{root_path.replace('/mcp', '/mcp-http')}/"
    return {
        "detail": "POST is not accepted on the SSE stream endpoint.",
        "hint": (
            "SSE uses two URLs: open GET …/sse, read the endpoint event, then POST JSON-RPC to "
            "…/messages?session_id=…. Or use Streamable HTTP (single URL for GET+POST)."
        ),
        "sse_messages_url": messages_example,
        "streamable_http_url": streamable_url,
    }


def _is_sse_stream_path(path: str) -> bool:
    """True when the request targets the SSE stream URL (not /messages).

    FastAPI ``app.mount("/mcp", …)`` forwards the full path ``/mcp/sse`` when the
    mounted target is a bare ASGI callable; Starlette TestClient uses ``/sse`` only.
    """
    normalized = path.rstrip("/") or "/"
    return normalized == _SSE_STREAM_PATH or normalized.endswith(_SSE_STREAM_PATH)


def _wrap_sse_misroute_hint(asgi_app: Any) -> Any:
    """Return 405 with transport hints when clients POST to /sse instead of /messages."""
    from starlette.responses import JSONResponse
    from starlette.types import Receive, Scope, Send

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path = scope.get("path", "").rstrip("/") or "/"
            method = scope.get("method", "GET").upper()
            if method in _NON_SSE_STREAM_METHODS and _is_sse_stream_path(path):
                response = JSONResponse(
                    _sse_misroute_response_body(scope),
                    status_code=405,
                    headers={"Allow": "GET, HEAD"},
                )
                await response(scope, receive, send)
                return
        await asgi_app(scope, receive, send)

    return middleware


def build_mcp_sse_app(mount_path: str | None = None) -> Any:
    """Build the MCP SSE Starlette app with deployment + auth middleware.

    When mounted under FastAPI at ``/mcp``, do not pass a mount_path (removed in mcp 2.x).
    ASGI ``root_path`` from the FastAPI mount (``/mcp``) completes the client URL:
    ``/mcp/messages?session_id=...``. Routes stay at ``/sse`` and ``/messages``.
    """
    if mount_path is not None:
        logger.warning(
            "build_mcp_sse_app(mount_path=...) is ignored under mcp 2.x; "
            "ASGI root_path from the FastAPI mount supplies the prefix"
        )
    security = configure_mcp_deployment()
    # host="0.0.0.0" avoids auto localhost-only DNS protection when security is None;
    # we always pass an explicit TransportSecuritySettings from configure_mcp_deployment.
    sse_app = mcp.sse_app(
        sse_path=_MCP_SSE_PATH,
        message_path=_MCP_SSE_MESSAGE_PATH,
        transport_security=security,
        host="0.0.0.0",
    )
    # Starlette Router default redirect_slashes=True 307s POST /messages → /messages/
    # before the Mount handler runs; the SSE endpoint event advertises bare /messages.
    sse_app.router.redirect_slashes = False
    sse_app = _fix_mcp_message_post_routes(sse_app)
    return _wrap_sse_misroute_hint(wrap_mcp_with_auth(sse_app))


_mcp_streamable_manager: Any | None = None


def build_mcp_streamable_app() -> Any:
    """Build the MCP Streamable HTTP Starlette app with deployment + auth middleware.

    When mounted under FastAPI at ``/mcp-http``, set ``streamable_http_path`` to ``/`` so the
    public client URL is ``/mcp-http/`` (GET + POST on one endpoint). Do not set it to
    ``/mcp-http`` here — FastAPI's mount supplies the outer prefix, same as SSE.

    The Streamable HTTP session manager lifespan is **not** started here. When mounted under
    FastAPI, call :func:`get_mcp_streamable_session_manager` from the main app startup hook
    (see ``run/main.py``).

    Each call builds a new session manager. The MCP library lets ``run()`` start only once
    per manager, and the test suite loads ``run/main.py`` more than once in one process.
    """
    global _mcp_streamable_manager

    security = configure_mcp_deployment()
    inner = mcp.streamable_http_app(
        streamable_http_path=_MCP_STREAMABLE_HTTP_PATH,
        transport_security=security,
        host="0.0.0.0",
    )
    # Mounted sub-app lifespans are not run by FastAPI; main startup runs session_manager.run().
    inner.router.lifespan_context = None
    _mcp_streamable_manager = mcp.session_manager
    wrapped = wrap_mcp_with_auth(inner)
    wrapped.caselinker_session_manager = _mcp_streamable_manager
    return wrapped


def get_mcp_streamable_session_manager() -> Any:
    """Return the session manager built for the current Streamable HTTP mount."""
    if _mcp_streamable_manager is None:
        build_mcp_streamable_app()
    return _mcp_streamable_manager


def _header_from_scope(scope: dict[str, Any], name: str) -> str:
    """Read a request header from an ASGI HTTP scope (case-insensitive)."""
    target = name.lower().encode("latin-1")
    for key, val in scope.get("headers", []):
        if key.lower() == target:
            return val.decode("latin-1")
    return ""


def _wrap_mcp_request_context(asgi_app: Any) -> Any:
    """Bind inbound CaseLinker-Key header to per-request context for REST API calls."""
    from starlette.types import Receive, Scope, Send

    from caselinker_mcp.client import bind_request_caselinker_key, reset_request_caselinker_key

    async def middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await asgi_app(scope, receive, send)
            return
        inbound = _header_from_scope(scope, "CaseLinker-Key").strip() or None
        token = bind_request_caselinker_key(inbound)
        try:
            await asgi_app(scope, receive, send)
        finally:
            reset_request_caselinker_key(token)

    return middleware


def wrap_mcp_with_auth(asgi_app: Any) -> Any:
    """Per-request CaseLinker-Key forwarding + optional MCP_ACCESS_KEY bearer gate."""
    wrapped = _wrap_mcp_request_context(asgi_app)

    access_key = os.getenv("MCP_ACCESS_KEY", "").strip()
    if not access_key:
        return wrapped

    from starlette.responses import JSONResponse
    from starlette.types import Receive, Scope, Send

    async def auth_middleware(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await wrapped(scope, receive, send)
            return
        auth = _header_from_scope(scope, "Authorization")
        if auth != f"Bearer {access_key}":
            response = JSONResponse({"detail": "Unauthorized"}, status_code=401)
            await response(scope, receive, send)
            return
        await wrapped(scope, receive, send)

    return auth_middleware


def _graph_key(graph_id: str) -> str:
    return f"{_GRAPH_KEY_PREFIX}{graph_id.strip()}"


def _graph_get(graph_id: str) -> dict[str, Any] | None:
    gid = graph_id.strip()
    if not gid:
        return None
    if _redis_available and _redis_get_cached:
        hit = _redis_get_cached(_graph_key(gid))
        if hit is not None:
            return hit
    return _graph_store.get(gid)


def _graph_put(graph_id: str, stored: dict[str, Any]) -> None:
    gid = graph_id.strip()
    if _redis_available and _redis_set_cached:
        if _redis_set_cached(_graph_key(gid), stored, ttl=_GRAPH_TTL):
            return
        logger.warning("Redis graph store write failed; using in-memory fallback for %s", gid)
    _graph_store[gid] = stored


def _store_graph_payload(payload: dict[str, Any]) -> str:
    from caselinker.graphs.graph_utils import build_adjacency  # noqa: E402

    graph_id = str(uuid.uuid4())
    nodes = payload.get("nodes") or []
    node_index = {n["node_id"]: n for n in nodes if n.get("node_id")}
    stored = {
        "nodes": nodes,
        "edges": payload.get("edges") or [],
        "flat_nodes": payload.get("flat_nodes") or [],
        "metadata": payload.get("metadata") or {},
        "node_index": node_index,
        "adjacency": build_adjacency(payload.get("edges") or []),
    }
    _graph_put(graph_id, stored)
    return graph_id


@mcp.tool()
async def get_corpus_stats(scope: str = "all") -> dict[str, Any]:
    """Return corpus-wide statistics: total cases, sources, and feature counts.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/stats", params={"scope": scope})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_corpus_stats failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case(case_id: str) -> dict[str, Any]:
    """Fetch full detail for one case by ID (features, platforms, severity, charges, demographics, agencies, narrative).

    Public responses omit raw_data unless CASELINKER_KEY is a trusted key on the server.
    prosecution_outcome.sentences is a flat list of strings that mixes imposed terms with
    statutory maximums, supervised release, probation and fines: do not average it. Use
    get_sentencing_stats for imposed terms.     jurisdiction (federal / state / unknown) and
    jurisdiction_basis are derived at read time from prosecutor and court wording.
    platforms_used is an alphabetical set, not a pathway. Stated moves are
    get_platform_transitions.
    Example case_id values: 'azicac_2011_001', 'doj_ceos_2020_042' (format varies by source).
    """
    try:
        result = await api_get(f"/api/cases/{case_id.strip()}")
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_case failed")
        return {"error": str(e)}


@mcp.tool()
async def get_platform_transitions(
    case_id: str = "",
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Stated platform moves only. Mention order and co-occurrence are not pathways.

    Pass case_id for one release: platform_events (first mention of each named
    platform, with a role only when the sentence states contact, distribution,
    storage, or detection), transitions (a stated move), and platforms_used
    (the stored alphabetical set). Pass case_ids (max 500) for a cohort graph
    of those stated edges. If both are set, case_id is used. This does not
    scan the corpus and does not infer a move because two platforms appear
    in the same release.

    Computed from case text on the API, so existing rows work without a
    re-extract. Excerpts are people-masked. online, internet, chat, social
    media, and webcam are not events.

    interpretation_kind is "stated_platform_transitions".
    """
    try:
        one = (case_id or "").strip()
        if one:
            result = await api_get(f"/api/cases/{one}/platform-transitions")
            return result if isinstance(result, dict) else {"data": result}
        ids: list[str] = []
        seen: set[str] = set()
        for cid in case_ids or []:
            cid = (cid or "").strip()
            if cid and cid not in seen:
                seen.add(cid)
                ids.append(cid)
        if not ids:
            return {
                "error": (
                    "Pass case_id or case_ids. This tool does not scan the corpus "
                    "and does not treat co-occurrence as a pathway."
                ),
                "interpretation_kind": "stated_platform_transitions",
            }
        if len(ids) > 500:
            return {
                "error": f"Too many case_ids ({len(ids)}); max 500.",
                "n_requested": len(ids),
            }
        result = await api_post(
            "/api/platform-transitions",
            {"case_ids": ids},
            timeout=BULK_TIMEOUT,
        )
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_platform_transitions failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case_assertions(case_id: str, field: str = "") -> dict[str, Any]:
    """Per-method evidence behind one case's extracted values, not just the collapsed finals.

    Returns every field assertion (method, method_version, evidence family, role, value,
    character span into the case text, confidence) plus the latest resolution per field
    (status: agreed | resolved | partial | disagreement | needs_review | empty, final value,
    winning assertion ids, contested mentions). field: age | sentence | investigation_type | date
    (empty = all). Use it to see what regex vs spaCy vs Stanza vs the LLM said, and why a value
    finalized or stayed contested. Same daily limit as get_case.
    """
    try:
        params = {"field": field.strip()} if field and field.strip() else None
        result = await api_get(f"/api/cases/{case_id.strip()}/assertions", params=params)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_case_assertions failed")
        return {"error": str(e)}


@mcp.tool()
async def get_field_disagreements(
    field: str = "", status: str = "", limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """List cases whose extraction methods disagree or left a field unresolved.

    status: needs_review | disagreement | partial (empty = all three). field: age | sentence |
    investigation_type | date (empty = all). Each item has the case_id, resolution status, the
    settled part of the final value, and the contested mentions with which evidence families
    asserted which role. status_counts is always corpus-wide per field (it ignores the
    field/status filters on this call). limit capped at 500.
    """
    try:
        params: dict[str, Any] = {"limit": min(max(limit, 1), 500), "offset": max(offset, 0)}
        if field and field.strip():
            params["field"] = field.strip()
        if status and status.strip():
            params["status"] = status.strip()
        result = await api_get("/api/assertions/disagreements", params=params)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_field_disagreements failed")
        return {"error": str(e)}


@mcp.tool()
async def get_sentencing_stats(case_ids: list[str], by_jurisdiction: bool = True, scope: str = "all") -> dict[str, Any]:
    """Imposed-only sentencing summary for a case_id list (MCP-only, reads the local DB).

    Uses the persisted sentence-kind buckets (imposed / exposure / supervised_release /
    probation / fine), never the flat prosecution_outcome.sentences strings. Each case gets
    one outcome: custodial (longest single imposed term, months), life, or non_custodial
    (an imposed probation term or fine); or one drop reason: not_found, kind_unknown (resolver
    left a span unlabelled or under review), unparseable_term, doubtful_imposed_context (span
    has no sentencing context, or is a plea term, recommendation, what the law provides, an
    earlier sentence, restitution or a payment), multi_defendant_suspected,
    split_or_suspended_term, multiple_terms_ambiguous (several imposed terms that differ
    twofold or more), indeterminate_term, statutory_max (exposure or statutory fine
    only), pending (pre-sentence booking_status, heuristic) or no_sentence. Returns n_used, n_dropped, the
    count per drop reason, custodial_months {n, median, mean, min, max}, per-case results
    and interpretation_kind "imposed_sentence_summary". With by_jurisdiction (default) each
    case also carries jurisdiction / jurisdiction_basis (as filter_cases_by_jurisdiction) and
    by_jurisdiction repeats the counts and custodial_months for federal, state and unknown;
    unknown is never folded into either. Descriptive only; not a validated disparity claim.
    Hard cap: 1000 case_ids.

    scope: with all (the default), a case whose release gives no usable term takes the prison term from the
    judgment in its court case, when the filings state one term; it then carries court_case_ids, and
    from_court_filings counts such cases. press reads releases only. pacer reads judgments only.
    """
    try:
        ids = [c.strip() for c in case_ids or [] if c and c.strip()]
        if not ids:
            return {"error": "Provide case_ids (from filter or cohort tools).", "n_requested": 0}
        if len(ids) > 1000:
            return {"error": f"Too many case_ids ({len(ids)}); max 1000.", "n_requested": len(ids)}
        from caselinker_mcp.sentencing_stats import sentencing_stats_payload

        return await asyncio.to_thread(sentencing_stats_payload, ids, by_jurisdiction, scope)
    except Exception as e:
        logger.exception("get_sentencing_stats failed")
        return {"error": f"{type(e).__name__}: {e}" if str(e) else type(e).__name__}


@mcp.tool()
async def get_cases_page(limit: int = 50, offset: int = 0, scope: str = "press") -> dict[str, Any]:
    """Return a paginated page of case summaries (slim fields, no full narratives). limit capped at 500.

    scope: press (the default) or pacer, the court cases.
    """
    try:
        capped = min(max(limit, 1), 500)
        result = await api_get("/api/cases-summaries-chunk", params={"limit": capped, "offset": max(offset, 0), "scope": scope})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_cases_page failed")
        return {"error": str(e)}


@mcp.tool()
async def get_cases_by_ids(case_ids: list[str]) -> dict[str, Any]:
    """Batch-fetch summaries for specific case IDs (max 500 per call).

    `not_found` lists the ids that match no case. More than 500 ids is an error, so split the list.
    """
    try:
        ids = [cid.strip() for cid in case_ids if cid and cid.strip()]
        if not ids:
            return {"error": "Provide at least one case id"}
        result = await api_post("/api/cases-summaries-by-ids", {"ids": ids})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_cases_by_ids failed")
        return {"error": str(e)}


@mcp.tool()
async def filter_cases_by_tags(tags: list[str], scope: str = "all") -> dict[str, Any]:
    """Return cases matching ALL supplied tags (intersection logic).

    Tag dimensions (pass plain tag strings; category is inferred automatically):
      - case_topics: csam, production, possession, distribution, sextortion,
                     trafficking, ai_csam, project_safe_childhood, online_only,
                     hands_on, multi_state, international, family, stranger
      - severity_indicators: infant, very_young, under_12, grooming,
                             sexual_abuse, multiple_perpetrators
      - platforms_used: facebook, discord, kik, telegram, roblox, snapchat,
                        whatsapp, tor, dark_web, and others from get_unique_tags.
        online, internet, social media, and chat are stored here as generic tags.
        They are not named platforms: rankings and app queries leave them out.
      - investigation_types: proactive, reactive, undercover, cybertip (alias: cybertipline)
      - perpetrator_relationships: father, stranger, teacher, coach, etc.
      - perpetrator_status: registered_sex_offender

    Unknown tags fail closed with an error (they are never treated as platforms).
    Response includes resolved_tags showing the inferred {tag, category} pairs.
    Cases carry extracted fields. Read the text of one case with get_case.

    Example: filter_cases_by_tags(["discord", "infant"]) returns cases involving
    Discord where an infant was a victim.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        payload = await _tags_to_api_payload(tags)
        if not payload:
            return {
                "cases": [],
                "count": 0,
                "resolved_tags": [],
                "note": "No tags provided; returning empty result.",
            }
        result = await api_post("/api/return-tagged-cases", payload, params={"scope": scope})
        if not isinstance(result, dict):
            return {"data": result, "resolved_tags": payload, "count": 0}
        cases = result.get("cases")
        if isinstance(cases, list):
            out = dict(result)
            out["count"] = len(cases)
            out["resolved_tags"] = payload
            return out
        out = dict(result)
        out["resolved_tags"] = payload
        return out
    except UnknownTagError as e:
        return unknown_tag_error_payload(e)
    except Exception as e:
        logger.exception("filter_cases_by_tags failed")
        return {"error": str(e)}


@mcp.tool()
async def get_facet_tree(
    max_depth: int = 4,
    facet_constraints_json: str = "",
    include_facets: str = "",
    case_ids: list[str] | None = None,
    scope: str = "all",
) -> dict[str, Any]:
    """Return the facet decision tree showing how cases partition across structured dimensions.

    Full corpus (default): calls GET /api/facet-tree with optional prune filters.
    Sub-corpus: pass case_ids to build the tree locally from caselinker.db (MCP-only, no API).

    facet_constraints_json: JSON object mapping facet field keys to allowed value lists, e.g.
      {"source": ["DOJ CEOS", "ICE"], "case_topics": ["online_only"]}
    include_facets: comma-separated field keys to split on (subset of DEFAULT_FACET_ORDER).
    max_depth: 1-11 for local builds; API path caps at 6 unless case_ids is set.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        if case_ids:
            from caselinker_mcp.facet_local import (
                _parse_constraints,
                _parse_include_facets,
                build_facet_tree_payload,
                load_cases_by_ids,
            )

            ids = [c.strip() for c in case_ids if c and c.strip()]
            if not ids:
                return {"error": "case_ids is empty"}
            cases = await asyncio.to_thread(load_cases_by_ids, ids, scope)
            if not cases:
                return {"error": "No matching cases in database", "requested": len(ids)}
            depth = max_depth if max_depth > 0 else None
            payload = await asyncio.to_thread(
                build_facet_tree_payload,
                cases,
                max_depth=depth,
                facet_constraints=_parse_constraints(facet_constraints_json),
                include_facets=_parse_include_facets(include_facets),
            )
            payload.pop("_root_node", None)
            payload.pop("_cases", None)
            payload["mode"] = "local_subset"
            payload["input_case_ids"] = len(ids)
            return payload

        depth = min(max(max_depth, 1), 6)
        params: dict[str, str] = {"max_depth": str(depth), "scope": scope}
        if facet_constraints_json.strip():
            params["facet_constraints"] = facet_constraints_json.strip()
        if include_facets and include_facets.strip():
            params["include_facets"] = include_facets.strip()
        result = await api_get("/api/facet-tree", params=params)
        out = result if isinstance(result, dict) else {"data": result}
        out["mode"] = "api_corpus"
        return out
    except Exception as e:
        logger.exception("get_facet_tree failed")
        return {"error": str(e)}


@mcp.tool()
async def get_cohort_members(
    path: list[dict[str, str]],
    facet_constraints_json: str = "",
    case_ids: list[str] | None = None,
    scope: str = "all",
) -> dict[str, Any]:
    """Return case IDs for a facet-tree cohort path.

    Each step: {"facet": "<dimension>", "value": "<value>"} (or use "field" instead of "facet").

    Example path:
      [{"facet": "platforms_used", "value": "discord"},
       {"facet": "severity_indicators", "value": "infant"}]

  Pass case_ids to resolve cohort membership locally (MCP-only). Otherwise uses the API.
  facet_constraints_json: same prune JSON as get_facet_tree (applied before path matching).

    Small cohorts (<3 cases) on the API path may omit case_ids unless a demo access key is set.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        if case_ids:
            from caselinker_mcp.facet_local import (
                _parse_constraints,
                cohort_members_payload,
                load_cases_by_ids,
            )

            ids = [c.strip() for c in case_ids if c and c.strip()]
            cases = await asyncio.to_thread(load_cases_by_ids, ids, scope)
            if not cases:
                return {"error": "No matching cases in database", "requested": len(ids)}
            out = await asyncio.to_thread(
                cohort_members_payload,
                cases,
                path,
                _parse_constraints(facet_constraints_json),
            )
            out["mode"] = "local_subset"
            return out

        body: dict[str, Any] = {"facet_path": path, "scope": scope}
        constraints = facet_constraints_json.strip()
        if constraints:
            try:
                parsed = json.loads(constraints)
                if isinstance(parsed, dict):
                    body["facet_constraints"] = parsed
            except json.JSONDecodeError:
                return {"error": "facet_constraints_json must be valid JSON"}
        result = await api_post("/api/facet-cohort-members", body)
        out = result if isinstance(result, dict) else {"data": result}
        out["mode"] = "api_corpus"
        return out
    except Exception as e:
        logger.exception("get_cohort_members failed")
        return {"error": str(e)}


@mcp.tool()
async def filter_cases_by_jurisdiction(case_ids: list[str], jurisdiction: str = "") -> dict[str, Any]:
    """Label each case federal / state / unknown and optionally keep one label (MCP-only, local DB).

    Prosecuting jurisdiction, derived at read time (never stored) from the source and the
    release's prosecutor, court and charging language (e.g. U.S. District Court, Assistant
    U.S. Attorney, U.S.C. vs District Attorney, State's Attorney, Superior/Circuit Court).
    Investigating agencies are not used. Both or neither signal, non-US sources and
    courts-martial are "unknown"; unknown is never folded into federal or state. Returns
    counts per label, each case's label and jurisdiction_basis (signal names), and case_ids
    filtered to `jurisdiction` when given. Hard cap: 1000 case_ids.

    A court case is federal: its filings are from a federal court.
    """
    try:
        from case_jurisdiction import JURISDICTIONS, derive_jurisdiction
        from caselinker_mcp.facet_local import CaseStorage, _db_path

        ids = list(dict.fromkeys(c.strip() for c in case_ids or [] if c and c.strip()))
        want = jurisdiction.strip().lower()
        if not ids:
            return {"error": "Provide case_ids (from filter or cohort tools)."}
        if len(ids) > 1000:
            return {"error": f"Too many case_ids ({len(ids)}); max 1000."}
        if want and want not in JURISDICTIONS:
            return {"error": f"jurisdiction must be one of {list(JURISDICTIONS)} or empty"}
        db = _db_path()
        if not db.exists():
            return {"error": f"Database not found: {db}"}
        cases = await asyncio.to_thread(
            lambda: CaseStorage(str(db)).get_cases_by_ids(ids, include_raw_data=True) or []
        )
        found = {c["id"]: c for c in cases}
        labels = {cid: derive_jurisdiction(found[cid]) for cid in ids if cid in found}
        filed = await asyncio.to_thread(CaseStorage(str(db)).get_document_cases, [i for i in ids if i not in found])
        # RECAP and PACER hold the dockets of federal courts only.
        labels.update({c["id"]: {"jurisdiction": "federal", "jurisdiction_basis": ["federal_court_filing"]} for c in filed})
        counts = {j: sum(1 for v in labels.values() if v["jurisdiction"] == j) for j in JURISDICTIONS}
        return {
            "counts": counts,
            "not_found": [cid for cid in ids if cid not in labels],
            "cases": [{"case_id": cid, **v} for cid, v in labels.items()],
            "case_ids": [cid for cid, v in labels.items() if not want or v["jurisdiction"] == want],
            "jurisdiction_filter": want or None,
        }
    except Exception as e:
        logger.exception("filter_cases_by_jurisdiction failed")
        return {"error": f"{type(e).__name__}: {e}" if str(e) else type(e).__name__}


@mcp.tool()
async def tree_traversal(
    case_ids: list[str] | None = None,
    use_pacer_pool: bool = False,
    pacer_min_confidence: str = "low",
    random_count: int = 25,
    targeted_count: int = 25,
    max_depth: int = 0,
    facet_constraints_json: str = "",
    include_facets: str = "",
    targeted_path: list[dict[str, str]] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """MCP-only facet tree traversal over a case subset (not the full corpus).

    Builds a 10-level facet tree (search UI order) directly from caselinker.db — no REST API.
    Returns random_count cases from random tree walks plus targeted_count from diverse
    leaf cohorts (or an explicit targeted_path).

    Typical workflow for the 50-case PACER lookup:
      1. python collector/pacer/corpus2pacer.py  →  ontology/PACER/pacer_cases.json
      2. tree_traversal(use_pacer_pool=true, random_count=25, targeted_count=25)

    use_pacer_pool: load IDs from ontology/PACER/pacer_cases.json instead of case_ids.
    pacer_min_confidence: low | medium | high when use_pacer_pool is true.
    max_depth: 0 = full facet depth for the included dimensions; else cap levels.
    targeted_path: optional explicit facet path for the targeted half; else auto-diverse leaves.
    seed: optional RNG seed for reproducible samples.
    """
    try:
        from caselinker_mcp.facet_local import tree_traversal_payload

        depth = None if max_depth <= 0 else max_depth
        return await asyncio.to_thread(
            tree_traversal_payload,
            case_ids=case_ids,
            use_pacer_pool=use_pacer_pool,
            pacer_min_confidence=pacer_min_confidence,
            random_count=max(random_count, 0),
            targeted_count=max(targeted_count, 0),
            max_depth=depth,
            facet_constraints_json=facet_constraints_json,
            include_facets=include_facets,
            targeted_path=targeted_path,
            seed=seed,
        )
    except FileNotFoundError as e:
        return {"error": str(e)}
    except Exception as e:
        logger.exception("tree_traversal failed")
        return {"error": str(e)}


@mcp.tool()
async def run_automated_analysis(scope: str = "all") -> dict[str, Any]:
    """Run automated corpus analysis: similarity groups, top-priority cases, platform insights, patterns, top keywords.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/automated-analysis", params={"scope": scope})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("run_automated_analysis failed")
        return {"error": str(e)}


@mcp.tool()
async def triage_text(text: str) -> dict[str, Any]:
    """Score external case narrative text in memory only (nothing written to the database).

    Returns priority tier (1-3), rule-based dimension scores, and ML classification when the
    triage bundle is loaded on the server.
    """
    try:
        if not text.strip():
            return {"error": "text is required"}
        result = await api_post("/api/triage-live", {"raw": text})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("triage_text failed")
        return {"error": str(e)}


@mcp.tool()
async def get_triage_eval_metrics() -> dict[str, Any]:
    """Return stratified train/test metrics for the triage classifier on the live corpus (precision, recall, F1 per tier)."""
    try:
        result = await api_get("/api/triage-eval")
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_triage_eval_metrics failed")
        return {"error": str(e)}


@mcp.tool()
async def get_knowledge_graph(pool: str = "compare") -> dict[str, Any]:
    """Return the merged CAC ontology knowledge graph.

    pool options:
      - "compare": stratified compare pool (universe subset)
      - "all": big_bang pool merged
      - "universe": graph_output/universe/ pool
      - "analysis": bridge-dense ~1000 case pool

    Nodes represent cases, entities, and ontology classes; edges encode relationships.
    """
    try:
        pool_val = (pool or "").strip().lower() or "compare"
        if pool_val not in ("compare", "all", "universe", "analysis"):
            return {"error": (
                "Merged pools are compare, all, universe, and analysis. "
                "The full staging catalog is available at /api/ontology/cases?pool=full."
            )}
        result = await api_get("/api/ontology/merged", params={"pool": pool_val})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_knowledge_graph failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case_graph_manifest() -> dict[str, Any]:
    """Return per-case ontology graph metadata: which cases are encoded, class mappings, entity counts.

    Call this before get_knowledge_graph to understand graph coverage.
    """
    try:
        result = await api_get("/api/ontology/cases")
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_case_graph_manifest failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case_studies() -> dict[str, Any]:
    """Return era-based narrative case studies across four technological eras of ICAC work."""
    try:
        result = await api_get("/api/case-studies")
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_case_studies failed")
        return {"error": str(e)}


@mcp.tool()
async def platform_affordance_evidence(
    platform: str | None = None,
    tier: str | None = None,
    require_fresh: bool = False,
) -> dict[str, Any]:
    """Query a precomputed platform affordance evidence snapshot, not a live cohort.

    Every response includes top-level freshness. stale is true unless the
    snapshot recorded the corpus case count and extraction-run fingerprint and
    both still match this database. Equal case counts alone do not prove
    freshness. live_case_count and coverage_pct are filled when the database
    can be counted. Prefer filter_cases_by_tags for current cohorts.

    require_fresh=true asks the API to error instead of returning a snapshot
    that is stale, over the db_gaps warning threshold, or under the coverage bar.

    Without platform: platform index with case_count and per-tier counts (stated, inferred, named_only).
    With platform: matching case IDs (same format as get_case / case2cac), each with tier and evidence_quote.
    Optional tier filter: stated, inferred, or named_only.

    Example: platform_affordance_evidence(\"Snapchat\") then case2cac on returned case_ids.
    """
    try:
        params: dict[str, str] = {}
        if platform and platform.strip():
            params["platform"] = platform.strip()
        if tier and tier.strip():
            params["tier"] = tier.strip().lower()
        if require_fresh:
            params["require_fresh"] = "true"
        result = await api_get("/api/platform-affordance-evidence", params=params or None)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("platform_affordance_evidence failed")
        return {"error": str(e)}


@mcp.tool()
async def list_sources() -> dict[str, Any]:
    """List ingestion sources in the CaseLinker corpus.

    No JSON API exists at /sources (HTML page only); returns the documented source catalog.
    """
    try:
        return {"sources": _SOURCES, "count": len(_SOURCES), "note": "Static catalog from project documentation; /sources is HTML only."}
    except Exception as e:
        logger.exception("list_sources failed")
        return {"error": str(e)}


@mcp.tool()
async def case2cac(case_ids: list[str]) -> dict[str, Any]:
    """Generate a CAC ontology graph on-demand for the given case IDs.

    Case IDs must come from prior search/filter tool calls — do not fabricate IDs.
    Hard cap: first 1000 IDs are processed silently (Q1 full-cohort research).

    MCP-only. Not exposed as a REST endpoint.

    Returns graph_id plus a structural summary; use graph_id with traversal tools.

    The graph describes the cohort you pass in; it does not find or rank similar
    cases. Each case is mapped to CAC classes separately and merged. Only platform,
    agency and location nodes are shared across cases, so cross-case links mean
    "same platform / agency / location", not "similar criminal conduct". Build a
    conduct cohort first (filter_cases_by_tags, get_case_ids_by_filter,
    get_cohort_members), then graph it. Response carries interpretation_kind
    "cac_concept_graph".
    """
    try:
        from caselinker.graphs.graph_generate import generate_graph_for_ids  # noqa: E402
        from caselinker.graphs.graph_utils import INTERPRETATION_GRAPH, build_graph_summary, interpretation_fields  # noqa: E402

        ids = [cid.strip() for cid in case_ids if cid and cid.strip()][:1000]
        if not ids:
            return {
                "graph_id": None,
                "summary": {
                    "node_count": 0,
                    "edge_count": 0,
                    "cases_mapped": [],
                    "concept_distribution": [],
                    "bridge_nodes": [],
                    "cac_classes_covered": [],
                },
                "note": "No case ids provided.",
                **interpretation_fields(INTERPRETATION_GRAPH),
            }

        t0 = time.perf_counter()
        payload = await asyncio.to_thread(generate_graph_for_ids, ids)
        elapsed = time.perf_counter() - t0
        mapped = payload.get("metadata", {}).get("cases_mapped") or []
        skipped = payload.get("metadata", {}).get("skipped") or []
        logger.info(
            "case2cac: requested=%d mapped=%d elapsed=%.2fs",
            len(ids),
            len(mapped),
            elapsed,
        )

        if not mapped:
            return {
                "error": "No cases could be mapped to CAC graphs.",
                "requested": ids,
                "skipped": skipped,
            }

        graph_id = _store_graph_payload(payload)
        summary = build_graph_summary(
            payload.get("nodes") or [],
            payload.get("edges") or [],
            payload.get("flat_nodes") or [],
            payload.get("metadata") or {},
        )
        return {"graph_id": graph_id, "summary": summary, **interpretation_fields(INTERPRETATION_GRAPH)}
    except Exception as e:
        logger.exception("case2cac failed")
        return {"error": str(e)}


@mcp.tool()
async def graph_get_neighbors(graph_id: str, node_id: str) -> dict[str, Any]:
    """Return all nodes directly connected to node_id in a session graph from case2cac.

    One hop over RDF edges, both directions. Neighbors of a shared platform, agency
    or location node are the events / roles of every case in the session that
    touches it, whatever the offense. That is co-occurrence on a node, not conduct
    similarity. Response carries interpretation_kind "cac_graph_adjacency".
    """
    try:
        from caselinker.graphs.graph_utils import INTERPRETATION_NEIGHBORS, enrich_neighbors, interpretation_fields  # noqa: E402

        graph = _graph_get(graph_id)
        if not graph:
            return {"error": "Graph not found. Call case2cac first."}
        neighbors = enrich_neighbors(graph, node_id.strip())
        return {
            "graph_id": graph_id,
            "node_id": node_id,
            "neighbors": neighbors,
            **interpretation_fields(INTERPRETATION_NEIGHBORS),
        }
    except Exception as e:
        logger.exception("graph_get_neighbors failed")
        return {"error": str(e)}


@mcp.tool()
async def graph_find_cases_by_concept(graph_id: str, concept: str) -> dict[str, Any]:
    """Find case IDs in a session graph linked to nodes matching a CAC class, affordance, or keyword.

    Case-insensitive substring match of concept against each node's IRI, label and
    CAC class names; returns the cases attached to any matching node. Searches only
    the cases already in this session graph (not the corpus). A match means "this
    case's graph has a node mentioning the concept" (e.g. "discord" returns every
    case on the shared Discord node, possession and production alike). It is not a
    same-conduct or same-offense cohort. Response carries interpretation_kind
    "cac_concept_match".
    """
    try:
        from caselinker.graphs.graph_utils import find_cases_by_concept  # noqa: E402

        graph = _graph_get(graph_id)
        if not graph:
            return {"error": "Graph not found. Call case2cac first."}
        return find_cases_by_concept(graph, concept)
    except Exception as e:
        logger.exception("graph_find_cases_by_concept failed")
        return {"error": str(e)}


@mcp.tool()
async def graph_summarize(graph_id: str) -> dict[str, Any]:
    """Return a structural summary of a session graph (types, bridges, co-occurrence, edge distribution).

    Counts node types and edge types, ranks nodes by degree (top bridges are
    usually shared platform / agency / location nodes) and counts CAC class pairs
    that appear in the same case. Co-occurrence is of ontology classes within
    cases, not conduct similarity between cases. Response carries interpretation_kind
    "cac_concept_cooccurrence".
    """
    try:
        from caselinker.graphs.graph_utils import summarize_graph  # noqa: E402

        graph = _graph_get(graph_id)
        if not graph:
            return {"error": "Graph not found. Call case2cac first."}
        return summarize_graph(graph)
    except Exception as e:
        logger.exception("graph_summarize failed")
        return {"error": str(e)}


@mcp.tool()
async def graph_compare_cohorts(graph_id_a: str, graph_id_b: str) -> dict[str, Any]:
    """Compare two session graphs from separate case2cac calls (e.g. Discord vs Roblox cohorts).

    Set overlap of CAC class names (shared_concepts / unique_to_a / unique_to_b) and
    node_jaccard_similarity over node IRIs. Only platform, agency and location IRIs
    are shared across cases, so node Jaccard measures shared platforms / agencies /
    locations, not how alike the conduct is. The cohorts' conduct comparability
    comes from how you built them, not from this tool. Response keeps the prose
    "interpretation" string and adds interpretation_kind "cac_concept_overlap".
    """
    try:
        from caselinker.graphs.graph_utils import compare_graphs  # noqa: E402

        graph_a = _graph_get(graph_id_a)
        graph_b = _graph_get(graph_id_b)
        if not graph_a or not graph_b:
            return {"error": "One or both graphs not found. Call case2cac first for each cohort."}
        return compare_graphs(graph_a, graph_b)
    except Exception as e:
        logger.exception("graph_compare_cohorts failed")
        return {"error": str(e)}


@mcp.tool()
async def export_case_graph_ttl(
    graph_id: str,
    case_id: str | None = None,
    pool: str | None = None,
) -> dict[str, Any]:
    """Export a session graph from case2cac as JSON-LD + Turtle RDF.

    Reads flat_nodes from the session graph store, strips merge metadata (_cases, etc.),
    and serializes via rdflib. Call case2cac first to obtain graph_id.

    Optional case_id + pool (e.g. pool=\"analysis\") writes {case_id}.jsonld and
    {case_id}.ttl under ontology/graph_output/{pool}/ for Patterns graph explorer.
    """
    try:
        from caselinker.graphs.graph_utils import flat_nodes_to_exports  # noqa: E402

        stored = _graph_get(graph_id)
        if not stored:
            return {"error": "Graph not found. Call case2cac first."}

        flat_nodes = stored.get("flat_nodes") or []
        if not flat_nodes:
            return {"error": "Graph has no flat_nodes to export."}

        jsonld, turtle, triple_count, node_count = await asyncio.to_thread(
            flat_nodes_to_exports, flat_nodes
        )
        if triple_count == 0 or not jsonld:
            return {"error": "No RDF triples could be reconstructed from flat_nodes."}

        result: dict[str, Any] = {
            "graph_id": graph_id.strip(),
            "jsonld": jsonld,
            "turtle": turtle,
            "triple_count": triple_count,
            "node_count": node_count,
        }

        pool_norm = (pool or "").strip().lower()
        cid = (case_id or "").strip()
        if pool_norm and cid:
            allowed = {"analysis", "universe", "big_bang"}
            if pool_norm == "all":
                pool_norm = "big_bang"
            if pool_norm not in allowed:
                return {"error": f"pool must be one of: {', '.join(sorted(allowed))}"}

            out_dir = _ONTOLOGY_DIR / "graph_output" / pool_norm
            out_dir.mkdir(parents=True, exist_ok=True)
            jsonld_path = out_dir / f"{cid}.jsonld"
            ttl_path = out_dir / f"{cid}.ttl"
            jsonld_path.write_text(
                json.dumps(jsonld, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            ttl_path.write_text(turtle, encoding="utf-8")
            result["saved"] = {
                "case_id": cid,
                "pool": pool_norm,
                "jsonld_path": str(jsonld_path.relative_to(_REPO_ROOT)),
                "ttl_path": str(ttl_path.relative_to(_REPO_ROOT)),
            }

        return result
    except Exception as e:
        logger.exception("export_case_graph_ttl failed")
        return {"error": str(e)}


# REST helpers below are public (no trusted-key gate). get_all_cases and
# get_lifecycle_cases and get_trajectory_analysis require a trusted CaseLinker-Key (403 without). get_case and
# llm_chat are public but return richer data / skip daily caps when trusted.


@mcp.tool()
async def get_all_cases(include_raw_data: bool = False) -> dict[str, Any]:
    """Bulk-export the corpus tables (trusted key required).

    Wraps GET /api/corpus. Returns 403 unless CASELINKER_KEY is in
    CASELINKER_TRUSTED_KEYS on the server. The body is one JSON object of
    table rows (cases, field_assertions, resolutions, review queue, and the
    rest). Every column is included. include_raw_data is accepted so existing
    callers keep working; it does not drop columns.
    Prefer get_cases_page for public access.
    """
    try:
        if err := require_caselinker_key():
            return err
        _ = include_raw_data
        result = await api_get("/api/corpus", timeout=600.0)
        if isinstance(result, dict) and isinstance(result.get("cases"), list):
            result.setdefault("count", len(result["cases"]))
        return result if isinstance(result, dict) else {"cases": result}
    except Exception as e:
        logger.exception("get_all_cases failed")
        return {"error": str(e)}


@mcp.tool()
async def get_trajectory_analysis(case_id: str = "", threshold: str = "INFERRED") -> dict[str, Any]:
    """Analysis of the documented PACER trajectories (trusted key required).

    Wraps GET /api/lifecycle/analysis. For the current release, or one case: Aff(c) (level-C
    affordances on derived trajectories), H(c) (minor-directed harm categories h1-h6),
    psi_C(o) (which harms co-occur with each affordance, and in which cases), whether the
    coverage identity holds, and per track the number of derived chains, unordered event
    pairs and possible-identity links. threshold is DIRECT or INFERRED. psi_C records
    co-occurrence, not causation; the response says whether the release is adjudicated.
    """
    try:
        if err := require_caselinker_key():
            return err
        params = {"threshold": threshold, **({"case_id": case_id} if case_id else {})}
        result = await api_get("/api/lifecycle/analysis", params=params, timeout=DEFAULT_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_trajectory_analysis failed")
        return {"error": str(e)}


@mcp.tool()
async def get_lifecycle_cases(source: Literal["afh", "court"] = "afh") -> dict[str, Any]:
    """Documented PACER event graphs and derived trajectories (trusted key required).

    source="court" gives every court case in the database instead, read by rules: the legal
    stages its filings document with their dates, and each offense charged with its dates,
    platform and what that platform offered then (``offered``: availability, never use). An
    offense there is as charged, so alleged. A missing stage may only mean we hold no filing
    for it. ``summary`` has the counts and the median days between stages. The rest of this
    text is about source="afh".

    Wraps GET /api/lifecycle/cases: for each case in the current release, the coded events
    (action, roles, evidence status, legal standing, dates, affordances, harms, page
    provenance), their documented relations, and per track the derived chains at the
    DIRECT and INFERRED thresholds. No quotes, descriptions or names. The public
    /lifecycle page embeds the same payload; API access requires CASELINKER_KEY in
    CASELINKER_TRUSTED_KEYS.

    Three kinds of evidence, never to be added together. Events are acts two model coders
    agreed on (machine-coded, not adjudicated; an absent act is not evidence it did not
    happen). Each case's ``observed.platforms``, ``observed.service_descriptions`` and
    ``observed.features`` are what the record NAMES (mentions, not use). A platform marked
    ``withheld`` is one the record refers to by a placeholder ("Website A"): the label means
    nothing outside that case, and a withheld name is not evidence of anonymity or of any
    feature. ``service_descriptions`` are generic phrases ("social media application"), not
    platforms, and are never tied to an act. Only ``observed.used_in_act`` ties technology to
    conduct: there the act's own sentence states it was done by means of that platform or
    feature. ``observed.means_stated_act_disputed`` is a separate, weaker kind: the sentence
    states the means and each model coded an offender act in it, but they differ on which act
    or which offender (both coders' action codes and actor categories are given); no act is
    published there, and it must be reported as a disputed machine reading, never as
    established conduct. ``observed.means_stated_actor_conflict`` lists sentences where one
    model gives the act to an investigator, the court, a victim, a persona or an unrecognised label: not offender use
    by any reading. ``case_id`` is the id of the press release for the same prosecution where the
    corpus holds one.
    """
    try:
        if err := require_caselinker_key():
            return err
        result = await api_get("/api/lifecycle/cases", {"source": source}, timeout=DEFAULT_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_lifecycle_cases failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case_count() -> dict[str, Any]:
    """Return total case count only (fast COUNT query). Wraps GET /api/case-count.

    count and press are press releases, pacer is court cases, linked is releases that have a court case.
    """
    try:
        result = await api_get("/api/case-count")
        return result if isinstance(result, dict) else {"count": result}
    except Exception as e:
        logger.exception("get_case_count failed")
        return {"error": str(e)}


@mcp.tool()
async def get_facet_distinct(scope: str = "all") -> dict[str, Any]:
    """Distinct tag values per facet field for search prune filters. Wraps GET /api/facet-distinct.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/facet-distinct", params={"scope": scope})
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_facet_distinct failed")
        return {"error": str(e)}


@mcp.tool()
async def get_unique_tags(scope: str = "all") -> dict[str, Any]:
    """All unique tag values across the corpus (topics, severity, platforms, etc.). Wraps GET /api/tags.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/tags", params={"scope": scope})
        if isinstance(result, dict):
            ingest_unique_tags(result)
            return result
        return {"data": result}
    except Exception as e:
        logger.exception("get_unique_tags failed")
        return {"error": str(e)}


@mcp.tool()
async def tag_threader(tags: list[str], scope: str = "all") -> dict[str, Any]:
    """Tag-threader analysis: intersection cases plus threaded tag links. Wraps POST /api/tag-threader.

    Uses the same fail-closed tag category resolver as filter_cases_by_tags.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        payload = await _tags_to_api_payload(tags)
        if not payload:
            return {"error": "Provide at least one tag"}
        result = await api_post("/api/tag-threader", payload, params={"scope": scope})
        if isinstance(result, dict):
            out = dict(result)
            out["resolved_tags"] = payload
            return out
        return {"data": result, "resolved_tags": payload}
    except UnknownTagError as e:
        return unknown_tag_error_payload(e)
    except Exception as e:
        logger.exception("tag_threader failed")
        return {"error": str(e)}


@mcp.tool()
async def get_case_ids_by_filter(
    organization: str = "",
    relationship: str = "",
    prosecution_status: str = "",
    age_range: str = "",
    severity_indicator: str = "",
    platform: str = "",
    year: str = "",
    investigation_type: str = "",
    scope: str = "all",
) -> dict[str, Any]:
    """Filter case IDs by organization, platform, severity, year, etc.

    Wraps GET /api/case-ids-by-filter. Requires at least one non-empty filter —
    empty calls no longer dump the full corpus. For topic+platform intersections
    use filter_cases_by_tags instead.

    Text filters ignore capitals and treat `_` as a space. A value that no case has is an
    error that names the closest stored values, so a count of 0 means no case matches every
    filter, not that a value was misspelled. A year or age_range with no cases is 0.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        params = {
            k: v
            for k, v in {
                "organization": organization.strip(),
                "relationship": relationship.strip(),
                "prosecution_status": prosecution_status.strip(),
                "age_range": age_range.strip(),
                "severity_indicator": severity_indicator.strip(),
                "platform": platform.strip(),
                "year": year.strip(),
                "investigation_type": investigation_type.strip(),
            }.items()
            if v
        }
        if not params:
            return {
                "error": "Provide at least one filter",
                "allowed": [
                    "organization",
                    "relationship",
                    "prosecution_status",
                    "age_range",
                    "severity_indicator",
                    "platform",
                    "year",
                    "investigation_type",
                ],
                "hint": "Use filter_cases_by_tags for topic/platform intersections.",
                "case_ids": [],
                "count": 0,
            }
        result = await api_get("/api/case-ids-by-filter", params={**params, "scope": scope})
        return result if isinstance(result, dict) else {"case_ids": result}
    except Exception as e:
        logger.exception("get_case_ids_by_filter failed")
        return {"error": str(e)}


CONDUCT_COHORT_NOTE = (
    "Cohort is the intersection of the filters listed in steps, nothing more. It is not a "
    "validated same-conduct claim: each filter reads stored extracted fields. Jurisdiction "
    "is an exact, case-sensitive match on raw extracted location strings (no normalization: "
    "'Ark.' and 'Arkansas', or 'CHARLOTTE' and 'Charlotte', are different values), unioned "
    "across the values passed."
)


def _error_message(exc: Exception) -> str:
    """Never an empty string: httpx timeouts stringify to ''."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


@mcp.tool()
async def build_conduct_cohort(
    tags: list[str] | None = None,
    platform: str = "",
    age_range: str = "",
    investigation_type: str = "",
    locations: list[str] | None = None,
    scope: str = "all",
) -> dict[str, Any]:
    """Build a conduct cohort in one call by intersecting the existing filters.

    One-call version of the conduct-cohort recipe in caselinker_mcp/README.md.
    Steps run in this order and each one narrows the previous result:
      1. tags: filter_cases_by_tags intersection (case_topics, platforms_used,
         severity_indicators, investigation_types). Unknown tags fail closed.
      2. platform: get_case_ids_by_filter(platform=...), one value.
      3. age_range: get_case_ids_by_filter(age_range=...), perpetrator age, e.g. "25-29".
      4. investigation_type: get_case_ids_by_filter(investigation_type=...), one value.
      5. locations: get_cohort_members on the locations facet with the current
         case_ids; exact raw-string match, unioned across the values passed.
    Pass at least one of steps 1-4. Response has case_ids, count, per-step
    count_after / excluded, resolved_tags, and interpretation_kind
    "conduct_filter_intersection". The cohort is defined by these filters; it is
    not a validated same-conduct cohort and not a similarity score.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    steps: list[dict[str, Any]] = []
    resolved_tags: list[dict[str, str]] = []
    current: set[str] | None = None

    def _apply(step: str, filt: dict[str, Any], matched: set[str]) -> None:
        nonlocal current
        before = None if current is None else len(current)
        current = matched if current is None else current & matched
        steps.append({
            "step": step,
            "filter": filt,
            "matched": len(matched),
            "count_before": before,
            "count_after": len(current),
            "excluded": None if before is None else before - len(current),
        })

    def _failed(step: str, message: str, **extra: Any) -> dict[str, Any]:
        return {
            "error": message or f"{step}: unexpected API response with no error message",
            "failed_step": step,
            "steps": steps,
            "case_ids": [],
            "count": 0,
            "resolved_tags": resolved_tags,
            **extra,
        }

    tags = [t for t in (tags or []) if t and t.strip()]
    locations = [loc for loc in (locations or []) if loc and loc.strip()]
    filters = {
        "platform": platform.strip(),
        "age_range": age_range.strip(),
        "investigation_type": investigation_type.strip(),
    }
    if not tags and not any(filters.values()):
        return _failed(
            "input",
            "Provide at least one of tags, platform, age_range or investigation_type; "
            "locations only narrows an existing cohort.",
        )

    step = "tags"
    try:
        if tags:
            resolved_tags = await _tags_to_api_payload(tags)
            result = await api_post("/api/return-tagged-cases", resolved_tags, params={"scope": scope})
            if not isinstance(result, dict) or not isinstance(result.get("cases"), list):
                return _failed(step, (result or {}).get("error") if isinstance(result, dict) else "")
            _apply(step, {"tags": tags}, {str(c["id"]) for c in result["cases"] if c.get("id")})

        for step, value in filters.items():
            if not value:
                continue
            result = await api_get("/api/case-ids-by-filter", params={step: value, "scope": scope})
            if not isinstance(result, dict) or "error" in result or "case_ids" not in result:
                return _failed(step, str(result.get("error", "")) if isinstance(result, dict) else "")
            _apply(step, {step: value}, {str(c) for c in result["case_ids"]})

        if locations and current:
            step = "locations"
            from caselinker_mcp.facet_local import cohort_members_payload, load_cases_by_ids

            cases = await asyncio.to_thread(load_cases_by_ids, sorted(current), scope)
            matched: set[str] = set()
            for loc in locations:
                out = await asyncio.to_thread(
                    cohort_members_payload, cases, [{"facet": "locations", "value": loc}]
                )
                matched.update(out["case_ids"])
            _apply(step, {"locations": locations}, matched)
        elif locations:
            step = "locations"
            _apply(step, {"locations": locations}, set())
    except UnknownTagError as e:
        return {**unknown_tag_error_payload(e), "failed_step": "tags", "steps": steps, "case_ids": []}
    except Exception as e:
        logger.exception("build_conduct_cohort failed at %s", step)
        return _failed(step, _error_message(e))

    case_ids = sorted(current or set())
    return {
        "case_ids": case_ids,
        "count": len(case_ids),
        "steps": steps,
        "resolved_tags": resolved_tags,
        "interpretation_kind": "conduct_filter_intersection",
        "interpretation_note": CONDUCT_COHORT_NOTE,
    }


@mcp.tool()
async def get_stats_detailed(scope: str = "all") -> dict[str, Any]:
    """Detailed visualization stats: feature coverage, platform trends, org frequency, etc. Wraps GET /api/stats-detailed.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/stats-detailed", params={"scope": scope}, timeout=BULK_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_stats_detailed failed")
        return {"error": str(e)}


@mcp.tool()
async def get_technology_revolver(scope: str = "all") -> dict[str, Any]:
    """Technology revolver: platforms and investigation tech by era. Wraps GET /api/technology-revolver.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/technology-revolver", params={"scope": scope}, timeout=BULK_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_technology_revolver failed")
        return {"error": str(e)}


@mcp.tool()
async def get_cluster_groups(scope: str = "all") -> dict[str, Any]:
    """Pre-computed similarity cluster groups (case IDs only). Wraps GET /api/cluster-groups.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/cluster-groups", params={"scope": scope}, timeout=BULK_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_cluster_groups failed")
        return {"error": str(e)}


@mcp.tool()
async def get_wording_counts() -> dict[str, Any]:
    """What releases and court filings call child sexual abuse material: CSAM, child pornography, or another wording.
    Wraps GET /api/wording.

    Say CSAM yourself, also where a charge, a statute or a stored value says child pornography. Quote a document's
    own words only when they are what is asked about. A document can use several wordings, so the counts overlap.
    """
    try:
        result = await api_get("/api/wording", timeout=BULK_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_wording_counts failed")
        return {"error": str(e)}


@mcp.tool()
async def get_location_stats(scope: str = "all") -> dict[str, Any]:
    """Aggregated location counts and case IDs for map visualizations. Wraps GET /api/location-stats.

    scope: all (press releases and court cases, a release and its court case as one, the default), press or pacer.
    """
    try:
        result = await api_get("/api/location-stats", params={"scope": scope}, timeout=BULK_TIMEOUT)
        if isinstance(result, list):
            return {"locations": result, "count": len(result)}
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_location_stats failed")
        return {"error": str(e)}


@mcp.tool()
async def get_triage_model_corpus(facet_constraints_json: str = "") -> dict[str, Any]:
    """Saved triage bundle predictions over the live corpus. Wraps GET /api/triage-model-corpus.

    Optional facet_constraints_json: JSON object mapping facet field keys to allowed value lists.
    """
    try:
        params: dict[str, str] = {}
        if facet_constraints_json.strip():
            params["facet_constraints"] = facet_constraints_json.strip()
        result = await api_get("/api/triage-model-corpus", params=params or None, timeout=BULK_TIMEOUT)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("get_triage_model_corpus failed")
        return {"error": str(e)}


@mcp.tool()
async def llm_chat(question: str, model: str = "", provider: str = "") -> dict[str, Any]:
    """Natural-language SQL assistant over the cases table. Wraps POST /api/llm/chat.

    Requires GROQ_API_KEY or Gemini keys on the server. Trusted CASELINKER_KEY holders
    are exempt from the public daily rate cap. Read-only SELECT on cases only.
    """
    try:
        if not question.strip():
            return {"error": "question is required"}
        body: dict[str, str] = {"question": question.strip()}
        if model.strip():
            body["model"] = model.strip()
        if provider.strip():
            body["provider"] = provider.strip()
        result = await api_post("/api/llm/chat", body, timeout=120.0)
        return result if isinstance(result, dict) else {"data": result}
    except Exception as e:
        logger.exception("llm_chat failed")
        return {"error": str(e)}


@mcp.tool()
async def sparql_query(
    query: str,
    backend: str = "auto",
    endpoint: str = "",
    nq_path: str = "",
    timeout_s: float = 90.0,
) -> dict[str, Any]:
    """Run a SPARQL 1.1 Query over the CASE/UCO/CAC graphs (Query only; no Update).

    Backends:
    - ``live`` (default via ``auto`` when OXIGRAPH_URL unset): POST
      ``{CASELINKER_API_URL}/sparql`` — Railway public proxy → hosted Oxigraph.
    - ``oxigraph``: POST ``{OXIGRAPH_URL|/query}`` or ``http://127.0.0.1:7878/query``
      when running a local Oxigraph.
    - ``nq``: evaluate against a local N-Quads file (``nq_path`` or env
      ``CASELINKER_NQ``). Soft size cap; prefer live/oxigraph for the full corpus.
    - ``auto``: ``OXIGRAPH_URL`` → local Oxigraph on ``127.0.0.1:7878`` if up,
      else live.

    Optional ``endpoint`` overrides the live URL or Oxigraph base. Same policy as
    the public ``/sparql`` route: Update (INSERT/DELETE/LOAD/DROP/…) and SERVICE
    rejected; default outer LIMIT 1000 (max 10_000); default timeout 90s
    (clamped 1–600).

    Graph layout: each case is one named graph ``…/resource/case/{id}``; its
    evidence is in ``…/case/{id}/provenance``. Keep a join inside
    ``GRAPH ?g { ... }`` and count ``DISTINCT ?g``; a join across the union
    default graph fans out over shared platform / agency / location nodes and
    can time out. A query the store reports as cancelled returns ``error`` plus
    ``hint`` instead of partial rows.

    The case node ``?case a cac:CACInvestigation`` has ``uco-core:object``
    edges to every person, platform, CyberTip report and admission in the case.
    ``cac:usesChannel`` (event → platform) and ``cac:participatesInEvent``
    (role → event) exist only when the case has one offense event, because the
    release states platforms and roles per case, not per act.

    Evidence: in the provenance graph, an ``oa:Annotation`` that a resolution
    used carries ``uco-core:object`` pointing at the case node it supports
    (``person/{offender,victim}/N/age``, ``sentence/N``, ``cybertip``,
    ``cybertip/reporter/{esp}``); its quote is ``oa:hasTarget/oa:hasSelector``
    with ``oa:exact`` and ``oa:start``/``oa:end`` into the release text. Filter
    ``?ann a oa:Annotation``: the case node uses ``uco-core:object`` too.
    """
    try:
        from caselinker_mcp.sparql_tool import run_sparql

        return await run_sparql(
            query,
            backend=backend,
            endpoint=endpoint,
            nq_path=nq_path,
            timeout_s=float(timeout_s),
        )
    except Exception as e:
        logger.exception("sparql_query failed")
        return {"error": str(e)}


# --- Free public records (outside CaseLinker corpus) ---


@mcp.tool()
async def search_doj_press_releases(
    title_term: str,
    page: int = 0,
    pagesize: int = 20,
    require_regex: str = "",
) -> dict[str, Any]:
    """Search the public DOJ News API by title substring (free, no key).

    Use for press releases. Does not fetch justice.gov HTML (Akamai).
    Newest releases first; api_result_count is the total for the title term.
    Returns API body text and, in `files`, the addresses of attached files, often
    the complaint or indictment. Optional require_regex filters title+body.
    """
    try:
        from caselinker_mcp.public_records import search_doj_press_releases as _search

        return await _search(
            title_term,
            page=page,
            pagesize=pagesize,
            require_regex=require_regex,
        )
    except Exception as e:
        logger.exception("search_doj_press_releases failed")
        return {"error": str(e)}


@mcp.tool()
async def search_courtlistener(
    query: str,
    search_type: str = "r",
    free_only: bool = True,
    max_results: int = 10,
) -> dict[str, Any]:
    """Search CourtListener / RECAP for free public court records (no PACER fees).

    search_type: r=dockets+nested filings, rd=filings only, d=docket metadata, o=opinions.
    free_only=True keeps only RECAP-available downloads. Optional COURTLISTENER_API_TOKEN
    raises rate limits / unlocks detail endpoints (free signup). Never buys PACER pages.
    """
    try:
        from caselinker_mcp.public_records import search_courtlistener as _search

        return await _search(
            query,
            search_type=search_type,
            free_only=free_only,
            max_results=max_results,
        )
    except Exception as e:
        logger.exception("search_courtlistener failed")
        return {"error": str(e)}


@mcp.tool()
async def list_free_recap_documents(
    docket_id: str,
    max_results: int = 20,
) -> dict[str, Any]:
    """List RECAP filings for a CourtListener docket_id that are free to download ($0)."""
    try:
        from caselinker_mcp.public_records import list_free_recap_documents as _list

        return await _list(docket_id, max_results=max_results)
    except Exception as e:
        logger.exception("list_free_recap_documents failed")
        return {"error": str(e)}


@mcp.tool()
async def resolve_free_recap_download(document_id: str) -> dict[str, Any]:
    """Resolve a RECAP document id to a free storage.courtlistener.com URL when available.

    Returns cost=not free via RECAP when the filing is not in the free archive (do not PACER-fetch).
    """
    try:
        from caselinker_mcp.public_records import resolve_free_recap_download as _resolve

        return await _resolve(document_id)
    except Exception as e:
        logger.exception("resolve_free_recap_download failed")
        return {"error": str(e)}


# --- Press-release collector suite (collector): READ always; WRITE local only ---

logger.info(
    "Collector disk WRITE tools %s (MCP_COLLECTOR_WRITE / Railway gate)",
    "enabled" if _COLLECTOR_WRITE_ENABLED else "disabled",
)


@mcp.tool()
async def probe_press_url(url: str, jina_fallback: bool = True) -> dict[str, Any]:
    """READ. Probe one press-release URL without writing a PDF.

    justice.gov uses DOJ API resolve (Akamai blocks live HTML). Other hosts use HTML/Jina extract.
    Use before build_press_pdf (local MCP) to verify title/body quality.
    """
    try:
        from caselinker_mcp.collector_tools import probe_press_url as _probe

        return await asyncio.to_thread(_probe, url, jina_fallback=jina_fallback)
    except Exception as e:
        logger.exception("probe_press_url failed")
        return {"error": str(e), "write": False}


if _COLLECTOR_WRITE_ENABLED:

    @mcp.tool()
    async def harvest_doj_press_topic(
        title_term: str,
        require_regex: str = "",
        max_keep: int = 1,
        limit_pages: int = 1,
        slug: str = "",
        keep_early: bool = True,
        out_dir: str = "",
        districts: str = "",
    ) -> dict[str, Any]:
        """WRITE (local MCP only). DOJ News API harvest → resolved JSON on disk (method A).

        ``districts``: comma-separated U.S. Attorney's Office slugs (``sdca,usao-cdca``) to keep;
        the DOJ API cannot filter by district, so pages are filtered by URL after fetch.
        Creates files under collector/sources/ or out_dir. Does not ingest into sqlite.
        Not registered on Railway hosted MCP.
        """
        try:
            from caselinker_mcp.collector_tools import harvest_doj_press_topic as _harvest

            return await asyncio.to_thread(
                _harvest,
                title_term,
                require_regex=require_regex,
                max_keep=max_keep,
                limit_pages=limit_pages,
                slug=slug,
                keep_early=keep_early,
                out_dir=out_dir,
                districts=districts,
            )
        except Exception as e:
            logger.exception("harvest_doj_press_topic failed")
            return {"error": str(e), "write": True}

    @mcp.tool()
    async def fetch_press_listing_urls(
        listing_url: str,
        out_name: str = "mcp_listing_urls.txt",
        same_host: bool = True,
        path_prefix: str = "",
        require_any: str = "",
        exclude: str = "",
        max_urls: int = 20,
        out_dir: str = "",
        google_cse: bool = False,
        cse_max_results: int = 0,
        url_template: str = "",
        page_range: str = "",
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Listing/search page → url-file (method B start).

        One HTML page, a ``{page}`` template plus ``page_range`` (``0:1``), or
        ``google_cse=true`` for a Programmable Search widget (Queensland Police).
        Wraps fetch_source_urls.py. Not registered on Railway hosted MCP.
        """
        try:
            from caselinker_mcp.collector_tools import fetch_press_listing_urls as _fetch

            return await asyncio.to_thread(
                _fetch,
                listing_url,
                out_name=out_name,
                same_host=same_host,
                path_prefix=path_prefix,
                require_any=require_any,
                exclude=exclude,
                max_urls=max_urls,
                out_dir=out_dir,
                google_cse=google_cse,
                cse_max_results=cse_max_results,
                url_template=url_template,
                page_range=page_range,
            )
        except Exception as e:
            logger.exception("fetch_press_listing_urls failed")
            return {"error": str(e), "write": True}

    @mcp.tool()
    async def resolve_press_urls(
        urls: list[str] | None = None,
        url_file: str = "",
        out_name: str = "mcp_urls_resolved.json",
        out_dir: str = "",
        limit: int = 0,
    ) -> dict[str, Any]:
        """WRITE (local MCP only). URL-path router → resolved JSON for build_press_pdf.

        Not registered on Railway hosted MCP.
        """
        try:
            from caselinker_mcp.collector_tools import resolve_press_urls as _resolve

            return await asyncio.to_thread(
                _resolve,
                urls,
                url_file=url_file,
                out_name=out_name,
                out_dir=out_dir,
                limit=limit,
            )
        except Exception as e:
            logger.exception("resolve_press_urls failed")
            return {"error": str(e), "write": True}

    @mcp.tool()
    async def build_press_pdf(
        doj_file: str = "",
        url_file: str = "",
        out_name: str = "MCP_PRESS.pdf",
        out_dir: str = "",
        limit: int = 1,
        jina_fallback: bool = True,
        insecure: bool = False,
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Build merged press-release PDF under out_dir.

        Does NOT ingest into the CaseLinker database. Not registered on Railway.
        """
        try:
            from caselinker_mcp.collector_tools import build_press_pdf as _build

            return await asyncio.to_thread(
                _build,
                doj_file=doj_file,
                url_file=url_file,
                out_name=out_name,
                out_dir=out_dir,
                limit=limit,
                jina_fallback=jina_fallback,
                insecure=insecure,
            )
        except Exception as e:
            logger.exception("build_press_pdf failed")
            return {"error": str(e), "write": True}

    @mcp.tool()
    async def collect_case_dual_path(
        title_term: str,
        topic_slug: str = "",
        require_regex: str = "",
        out_dir: str = "",
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Dual-path A/B collect + CourtListener search for one topic.

        Writes under collector_output/mcp_collect/<slug>/. Not registered on Railway.
        """
        try:
            from caselinker_mcp.collector_tools import collect_case_dual_path as _dual

            return await asyncio.to_thread(
                _dual,
                title_term,
                topic_slug=topic_slug,
                require_regex=require_regex,
                out_dir=out_dir,
            )
        except Exception as e:
            logger.exception("collect_case_dual_path failed")
            return {"error": str(e), "write": True}

    @mcp.tool()
    async def drop_collected_pdf_pages(
        pdf: str,
        pages: str,
        dry_run: bool = True,
        confirm_write: bool = False,
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Preview or drop 1-based pages from a collected PDF.

        Wraps collector/remove_pdf_pages_by_text.py. Default is a preview and does not
        rewrite the file. A real drop requires dry_run=false and confirm_write=true,
        and writes a backup beside the PDF. Does not touch sqlite or Postgres.
        Not registered on Railway hosted MCP.
        """
        try:
            from caselinker_mcp.collector_tools import drop_collected_pdf_pages as _drop

            return await asyncio.to_thread(
                _drop,
                pdf,
                pages,
                dry_run=dry_run,
                confirm_write=confirm_write,
            )
        except Exception as e:
            logger.exception("drop_collected_pdf_pages failed")
            return {"error": str(e), "write": True, "mutated": False}

    @mcp.tool()
    async def download_free_recap(
        document_id: str,
        out_dir: str = "",
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Save one already-free RECAP PDF under collector_output/recap/.

        Uses the CourtListener storage URL when is_available. Does not purchase PACER.
        Paid docket pulls stay on the CLI: collector/pacer/cases2records.py --charge-pacer --max-spend.
        Not registered on Railway hosted MCP.
        """
        try:
            from caselinker_mcp.collector_tools import download_free_recap as _dl

            return await asyncio.to_thread(
                _dl,
                document_id=document_id,
                out_dir=out_dir,
            )
        except Exception as e:
            logger.exception("download_free_recap failed")
            return {"error": str(e), "write": True, "pacer_purchases": 0}

    @mcp.tool()
    async def fetch_free_key_docs(
        docket_id: str,
        max_docs: int = 4,
        out_dir: str = "",
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Save free key filings for one CourtListener docket.

        Indictment, plea, and sentencing memos already in RECAP, up to max_docs (cap 4).
        Filings that are not free are listed as needs_pacer and not purchased.
        Writes under collector_output/recap/<docket_id>/. Not registered on Railway.
        """
        try:
            from caselinker_mcp.collector_tools import fetch_free_key_docs as _fetch

            return await asyncio.to_thread(
                _fetch,
                docket_id=docket_id,
                max_docs=max_docs,
                out_dir=out_dir,
            )
        except Exception as e:
            logger.exception("fetch_free_key_docs failed")
            return {"error": str(e), "write": True, "pacer_purchases": 0}


# Local disk only: sqlite is opened mode=ro and PDFs are read for text. Not on Railway.
_LOCAL_DISK_TOOLS = not (os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_NAME"))

if _LOCAL_DISK_TOOLS:

    @mcp.tool()
    async def record_links(case_id: str, limit: int = 20) -> dict[str, Any]:
        """READ (local MCP only). Same-proceeding candidates for one stored case.

        Opens caselinker.db read-only and scores only this case's block: the same
        district and office-prefixed docket, the same state within 36 months, or
        the same source within 36 months when no state was stored. Does not fit
        weights, does not scan the corpus pair space, and does not compare names.
        Each result has ``shared_number_without_office``: true when the pair is in
        one district and both releases print the same docket number with no
        office (``22-cr-61``, ``CR-22-61``, ``22cr61``). That is a possible_link
        listed right after same_proceeding, never same_proceeding, because two
        offices can reuse a number. It is false for a same_proceeding pair and for
        numbers printed with an office.
        Precision is not measured. A case with no resolved district cannot reach
        possible_link; an empty list then does not mean there are no related
        records. Every response also counts candidates that themselves have no
        district and can only come out as non_link. The held-out numbers are
        ``python -m caselinker.linkage.report``.
        Writes nothing. Not registered on Railway.
        """
        try:
            from caselinker_mcp.record_linkage import record_links as _links

            return await asyncio.to_thread(_links, case_id, limit=limit)
        except Exception as e:
            logger.exception("record_links failed")
            return {"error": str(e), "write": False, "mutated": False, "precision": "not measured; cross-source unlabelled"}

    @mcp.tool()
    async def find_ingested_duplicates(
        source: str = "",
        match: str = "exact",
        limit: int = 50,
    ) -> dict[str, Any]:
        """READ (local MCP only). Group ingested cases that share a source_url.

        Opens caselinker.db read-only. Does not open PDFs and does not write.
        match is 'exact' (Layla's check) or 'normalized' (scheme / www / trailing slash).
        Use verify_duplicate_pdf_pages on a group before any page cut.
        """
        try:
            from caselinker_mcp.clean_and_validate import find_ingested_duplicates as _find

            return await asyncio.to_thread(
                _find,
                source=source,
                match=match,
                limit=limit,
            )
        except Exception as e:
            logger.exception("find_ingested_duplicates failed")
            return {"error": str(e), "write": False, "mutated": False}

    @mcp.tool()
    async def verify_duplicate_pdf_pages(
        case_ids: list[str] | None = None,
        source_url: str = "",
        source: str = "",
        match: str = "exact",
        max_groups: int = 8,
        include_listing: bool = False,
    ) -> dict[str, Any]:
        """READ (local MCP only). Trace duplicate groups to pages in the source PDFs.

        Reports same-PDF repeats and cross-PDF repeats (NCMEC year vs year, or NCMEC
        vs another agency PDF). cut_from_pdf is a suggestion only — this tool never
        deletes pages or database rows. max_groups caps PDF work (0 means every group).
        """
        try:
            from caselinker_mcp.clean_and_validate import verify_duplicate_pdf_pages as _verify

            return await asyncio.to_thread(
                _verify,
                case_ids=case_ids,
                source_url=source_url,
                source=source,
                match=match,
                max_groups=max_groups,
                include_listing=include_listing,
            )
        except Exception as e:
            logger.exception("verify_duplicate_pdf_pages failed")
            return {"error": str(e), "write": False, "mutated": False}


    # --- Repair and expand: propose a change to extraction, measure it, never admit it ---

    @mcp.tool()
    async def describe_pipeline() -> dict[str, Any]:
        """READ (local MCP only). What can be extended in CaseLinker and what is the maintainer's to decide.

        Layers with their paths, document kinds, every registered detector with the file and line
        that defines it, the fields the resolver settles, the resolution rules (families, the 0.7
        single-family line), approved compiled rules, extensions found under extensions/, the fixed
        gate, the decisions reserved for the maintainer (document kinds, stored fields, cases
        columns, ontology mapping and pins, corpus writes) and open review counts. Start here.
        """
        try:
            from caselinker_mcp.repair_expand import describe_pipeline as _describe

            return await asyncio.to_thread(_describe)
        except Exception as e:
            logger.exception("describe_pipeline failed")
            return {"error": str(e), "write": False}

    @mcp.tool()
    async def diagnose_case(case_id: str, field: str = "", use_spacy: bool = False, full: bool = False) -> dict[str, Any]:
        """READ (local MCP only). Why one stored value is what it is.

        For each field (age | sentence | investigation_type | cybertip_reporter | date, empty = all):
        the stored resolution, the stored rows resolved by today's resolver, and a replay of today's
        deterministic readers on the stored text. Every candidate a reader raised, with its detector,
        role, whether the span gate kept it and why, and a people-masked excerpt; spans shaped like
        the field that no reader raised (unread); stored rows today's readers no longer raise.
        Stanza, the LLM and human verdicts are not replayed (their stored rows are carried); spaCy
        only with use_spacy. full=true replays Stanza NER and spaCy too, as ingest runs.
        Pattern-layer fields (previous_conviction, platforms_used, agencies_involved, … see
        describe_pipeline.pattern_layer_fields) are replayed through the same merge ingest runs,
        with the compiled patterns their extractor reads and people-masked excerpts of each match.
        A difference means the code changed, not which value is right.
        """
        try:
            from caselinker_mcp.repair_expand import diagnose_case as _diagnose

            return await asyncio.to_thread(_diagnose, case_id, field=field, use_spacy=use_spacy, full=full)
        except Exception as e:
            logger.exception("diagnose_case failed")
            return {"error": str(e), "write": False}

    @mcp.tool()
    async def profile_new_source(
        path: str, doc_kind: str = "press_release", extension: str = "", max_cases: int = 200
    ) -> dict[str, Any]:
        """READ (local MCP only). Split a local PDF or .txt into cases and count what today's readers extract.

        Nothing is stored. Reports the source detected (or unknown), cases split, case lengths, how
        many cases fill each column, raised / kept / dropped-by-reason per detector, resolution status
        per field, review reasons, field-shaped spans no reader raised, and how many cases are already
        in the corpus by content fingerprint. extension= also rehearses extensions/<name> on the same
        cases. spaCy, Stanza, the semantic model and the LLM are off.
        """
        try:
            from caselinker_mcp.repair_expand import profile_new_source as _profile

            return await asyncio.to_thread(_profile, path, doc_kind=doc_kind, extension=extension, max_cases=max_cases)
        except Exception as e:
            logger.exception("profile_new_source failed")
            return {"error": str(e), "write": False}

    @mcp.tool()
    async def scaffold_extension(
        name: str, field: str, value_type: str = "", role: str = "stated",
        doc_kind: str = "press_release", dry_run: bool = True,
    ) -> dict[str, Any]:
        """WRITE (local MCP only). Create extensions/<name>/ with a detector stub and a test that fails until written.

        field is age | sentence | investigation_type (gated by the existing span gate) or a new field
        with value_type number | money | duration | literal (the gate reads the value from the span).
        dry_run (default) returns the files without writing. An extension runs only in
        profile_new_source and run_gate; ingest never loads one, and a new field is never stored.
        """
        try:
            from caselinker_mcp.repair_expand import scaffold_extension as _scaffold

            return await asyncio.to_thread(
                _scaffold, name, field, value_type=value_type, role=role, doc_kind=doc_kind, dry_run=dry_run
            )
        except Exception as e:
            logger.exception("scaffold_extension failed")
            return {"error": str(e), "write": False}

    @mcp.tool()
    async def run_gate(
        rule: dict[str, Any] | None = None,
        extension: str = "",
        case_ids: list[str] | None = None,
        sample: int = 200,
        checks: list[str] | None = None,
        full: bool = False,
    ) -> dict[str, Any]:
        """READ (local MCP only). Fixed checks, and every case a proposed change would move.

        No rule or extension: grades this checkout. integrity (the gate's own files and the lines of
        its fixed tests unchanged from origin/main), the fixed test files, and, when extraction code
        differs from origin/main, a replay of both on a frozen sample (every k-th case id, plus
        case_ids) listing each case whose columns, assertions or resolutions change, with the before
        and after of each moved column (columns that can hold release text are not shown) and every
        changed case id per column (cases_by_column). Pattern-layer fields such as
        previous_conviction are columns here. full=true runs that replay with Stanza NER and spaCy as
        ingest does (agency and location changes act through NER); slow, so keep the sample small.
        rule: a compiled-rule candidate {id, field (age | sentence | investigation_type), role, regex,
        group?, document_kinds?, positives, negatives}; validated against its quotes, run over every
        stored case in a child process, each match span-gated, and the stored resolutions recomputed
        with it. extension: extensions/<name> rehearsed on the frozen sample. The proposal never runs
        in this process. Pass means the checks hold, not that the change is right: read the listed
        cases. Admission is a commit the maintainer reviews; nothing here writes.
        """
        try:
            from caselinker_mcp.repair_expand import run_gate as _gate

            return await asyncio.to_thread(
                _gate, rule=rule, extension=extension, case_ids=case_ids, sample=sample, checks=checks, full=full
            )
        except Exception as e:
            logger.exception("run_gate failed")
            return {"error": str(e), "write": False}


if __name__ == "__main__":
    if MCP_TRANSPORT == "sse":
        _sse_app = build_mcp_sse_app()
        import uvicorn

        uvicorn.run(_sse_app, host="0.0.0.0", port=PORT)
    else:
        mcp.run(transport="stdio")

