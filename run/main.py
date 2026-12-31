"""
FastAPI Backend for CaseLinker
Provides API endpoints for visualization frontend
"""

from fastapi import FastAPI, Request, Query, HTTPException
from pydantic import BaseModel, Field
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Literal, Optional, Tuple
import sys
import difflib
import json
import os
import re
import hashlib
import logging
import threading
import time
import gc
import asyncio
import httpx
import requests
from datetime import datetime, timezone
from pathlib import Path
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from html import escape as html_escape
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.exception_handlers import http_exception_handler as _default_http_exception_handler

_REPO_ROOT = Path(__file__).resolve().parent.parent
_RUN_DIR = Path(__file__).resolve().parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_RUN_DIR) not in sys.path:
    sys.path.insert(0, str(_RUN_DIR))
# processing (the processing.py wrapper and its siblings).
sys.path.insert(0, str(_REPO_ROOT / "scripts" / "run"))

# Load .env from repo root and run/ (optional) so GROQ_API_KEY, GEMINI_API_KEY, DATABASE_URL, etc. work locally without export.
try:
    from dotenv import load_dotenv

    _run_dir = Path(__file__).resolve().parent
    _repo_root = _run_dir.parent
    load_dotenv(_repo_root / ".env", override=False)
    load_dotenv(_run_dir / ".env", override=False)
except ImportError:
    pass

# caselinker serve sets this so a checkout .env cannot point the local API at a hosted database.
if os.getenv("CASELINKER_SERVE") == "1":
    os.environ.pop("DATABASE_URL", None)

# Partner API keys for exempting GET /api/cases/{case_id} from the public daily export cap.
_trusted_raw = set(os.environ.get("CASELINKER_TRUSTED_KEYS", "").split(",")) - {""}
CASELINKER_TRUSTED_KEYS: set = {k.strip() for k in _trusted_raw if k.strip()}

# Use PostgreSQL if DATABASE_URL is set, otherwise use SQLite
if os.getenv("DATABASE_URL"):
    try:
        from caselinker.storage.storage_postgres import CaseStorage
        print("✅ Using PostgreSQL database")
    except ImportError:
        print("⚠️  PostgreSQL storage not available, falling back to SQLite")
        from caselinker.storage.storage import CaseStorage
else:
    from caselinker.storage.storage import CaseStorage
    print("✅ Using SQLite database (local development)")
from caselinker.analysis.scope import cases_in_scope, corpus_version, court_cases, join
from caselinker.linkage.court_links import ID_PREFIX as COURT_ID_PREFIX
from case_jurisdiction import derive_jurisdiction
from corpus_export import iter_corpus_json
import question_sql
from platform_affordance_evidence_freshness import (
    read_live_identity,
    require_fresh_block,
    with_snapshot_freshness,
)
from caselinker.storage.facet_tree import ( DEFAULT_FACET_ORDER, ERA_PERIOD_BUCKETS, build_facet_tree, cohort_members_for_path, count_nodes, distinct_field_values, enrich_cases_with_era_period, facet_order_subset, filter_cases_by_constraints, infer_case_year, max_tree_depth, )
from caselinker.storage.case_storage_utils import investigation_types_for_case
from caselinker.processing.field_assertions import people_mask
from caselinker.processing.agency_label_normalize import distinct_named_agencies
from caselinker.analysis.analysis import tag_threader, return_tagged_cases, run_automated_analysis
# Import Redis cache helper
try:
    from redis_cache import (
        REDIS_AVAILABLE, 
        get_cached, 
        set_cached, 
        get_cache_key,
        clear_all_cache
    )
except ImportError:
    # Fallback if redis_cache module not found
    REDIS_AVAILABLE = False
    def get_cached(key):
        return None
    def set_cached(key, value, ttl=3600):
        return False
    def get_cache_key(endpoint, **kwargs):
        params = '_'.join(f"{k}:{v}" for k, v in sorted(kwargs.items()))
        return f"caselinker:{endpoint}:{params}" if params else f"caselinker:{endpoint}"
    def clear_all_cache():
        return 0

from sparql_proxy import (
    SparqlRejected,
    check_sparql_json_body,
    extract_sparql_from_llm_text,
    prepare_sparql_query,
    sparql_cors_allow_origin,
)
from caselinker.graphs.cohort_sparql import build_cohort_case_query
from sparql_rebuild_lock import rebuild_in_progress
from oxigraph_wake import (
    aquery_once_then_retry,
    query_once_then_retry,
    sparql_waking_body,
    waking_envelope,
    waking_headers,
    warm_until_ready,
)

_mcp_streamable_enabled = False


@asynccontextmanager
async def _app_lifespan(application: FastAPI):
    """FastAPI lifespan — starts Streamable HTTP session manager when MCP is mounted."""
    cm = None
    if _mcp_streamable_enabled:
        mgr = getattr(application.state, "mcp_streamable_manager", None)
        if mgr is None:
            from caselinker_mcp.server import get_mcp_streamable_session_manager

            mgr = get_mcp_streamable_session_manager()
        cm = mgr.run()
        await cm.__aenter__()
        application.state.mcp_streamable_cm = cm
    yield
    if cm is not None:
        await cm.__aexit__(None, None, None)


app = FastAPI(title="CaseLinker API", lifespan=_app_lifespan)


class _RecordConnectionPeer:
    """Keep the TCP peer in scope before ProxyHeadersMiddleware rewrites scope["client"]."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope["caselinker.peer"] = scope.get("client")
        await self.app(scope, receive, send)


# X-Forwarded-* is honoured only from peers in CASELINKER_TRUSTED_PROXIES (Railway: "*").
# It sets request.client for rate-limit keys; the localhost check never uses it.
app.add_middleware(
    ProxyHeadersMiddleware,
    trusted_hosts=os.environ.get("CASELINKER_TRUSTED_PROXIES", "127.0.0.1"),
)
app.add_middleware(_RecordConnectionPeer)

# Rate limiting
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# A mistyped page URL in a browser should show the menu and a way back, not raw JSON.
# /api/* and any client that does not ask for HTML keep the existing JSON 404.
_404_MENU = (
    ("Home", "/"), ("Analysis", "/analysis"), ("Graph", "/patterns"),
    ("Explore", "/explore"), ("State machines", "/lifecycle"),
    ("Platform affordances", "/visualization"), ("Search", "/search"),
    ("Audit", "/audit"), ("Sources", "/sources"), ("Under the hood", "/under-the-hood"),
)


@app.exception_handler(StarletteHTTPException)
async def _http_exception_handler(request: Request, exc: StarletteHTTPException):
    accept = request.headers.get("accept", "").lower()
    if (
        exc.status_code == 404
        and "text/html" in accept
        and not request.url.path.startswith("/api/")
    ):
        path_text = html_escape(request.url.path, quote=True)
        links = "\n".join(
            f'<li><a href="{html_escape(href, quote=True)}">{html_escape(label)}</a></li>'
            for label, href in _404_MENU
        )
        body = (
            "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>Page not found - CaseLinker</title>"
            "<link rel=\"stylesheet\" href=\"/viz-assets/v4.css?v=4.1\">"
            "</head><body><main class=\"home\">"
            "<h1>Page not found</h1>"
            f"<p>There is no page at <code>{path_text}</code>. Try Search to find your way back.</p>"
            f"<nav><ul>{links}</ul></nav>"
            "<p><a href=\"/search\">Go to Search</a></p>"
            "</main></body></html>"
        )
        return HTMLResponse(content=body, status_code=404)
    return await _default_http_exception_handler(request, exc)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Compress large ontology merged payloads (e.g. Big Bang merged graph).
app.add_middleware(GZipMiddleware, minimum_size=1000)


class _SparqlCorsMiddleware(BaseHTTPMiddleware):
    """Overwrite CORSMiddleware's * for /sparql only.

    Same-origin CaseLinker UI does not need CORS. Agents/curl/MCP ignore it.
    Off-origin browser pages (any site, or YASGUI) cannot fire visitor-browser
    queries unless listed in SPARQL_CORS_ORIGINS.
    """

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        if request.url.path.rstrip("/") != "/sparql":
            return response
        allowed = sparql_cors_allow_origin(request.headers.get("origin"))
        if allowed:
            response.headers["Access-Control-Allow-Origin"] = allowed
            response.headers["Vary"] = "Origin"
        else:
            # Starlette MutableHeaders has no pop(); delete keys that CORSMiddleware set.
            for key in ("access-control-allow-origin", "access-control-allow-credentials"):
                if key in response.headers:
                    del response.headers[key]
        return response


app.add_middleware(_SparqlCorsMiddleware)


class _HeadMatchesGetMiddleware(BaseHTTPMiddleware):
    """Answer HEAD on GET routes with that route's status and headers, and no body.

    The page routes are registered as GET only. A HEAD request otherwise falls
    through as 405, which breaks clients that probe the app before following
    a redirect.
    """

    async def dispatch(self, request, call_next):
        # Do not buffer GET /api/corpus. HEAD on that route stays a normal HEAD.
        if request.url.path.rstrip("/") == "/api/corpus":
            return await call_next(request)
        if request.method != "HEAD":
            return await call_next(request)
        request.scope["method"] = "GET"
        response = await call_next(request)
        body = b""
        async for chunk in response.body_iterator:
            body += chunk
        headers = {
            key: value
            for key, value in response.headers.items()
            if key.lower() != "content-length"
        }
        headers["content-length"] = str(len(body))
        return Response(status_code=response.status_code, headers=headers)


app.add_middleware(_HeadMatchesGetMiddleware)

# Structured logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


# Published taxonomy: 54 non-DOJ + DOJ CEOS + DOJ SAFE CHILDHOOD = 56.
# CEOS Archives fold into DOJ CEOS. AI-CSAM USAO harvest folds into Safe Childhood
# (PSC umbrella; not a separate agency — splitting AI/Archives would hit 57–58).
# Bump _STATS_TAXONOMY_VER when this map changes so Redis stats keys invalidate
# even if case_count is unchanged (stale cache previously reported 55 when PSC
# was incorrectly folded into DOJ CEOS). 3: unique_features counts every value read from the
# case text and stored (run/feature_count.py), not the March 2026 list.
_STATS_TAXONOMY_VER = 6
from caselinker.sources import page_cards  # noqa: E402
from feature_count import SOURCE_COUNT_FAMILY as _SOURCE_COUNT_FAMILY  # noqa: E402  (shared with the AfH numbers)
from feature_count import source_count_key as _source_count_key  # noqa: E402


def read_utf8_text_file(path: Path) -> str:
    """
    Read a file as UTF-8 for HTML/JSON served from disk.

    Editors and paste sources often insert Windows-1252 punctuation (em dash 0x97, closing
    quote 0x9d, etc.) into files that are otherwise UTF-8, which makes strict decoding fail
    and previously caused 500s on routes like /tech-landscape. We decode strictly first, then
    fall back to replacement so the site stays up; check logs and re-save the file as UTF-8.
    """
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        logger.warning(
            "Invalid UTF-8 in %s (%d bytes); decoding with errors=replace. "
            "Re-save as UTF-8 (avoid CP1252 smart quotes pasted into UTF-8 files).",
            path,
            len(raw),
        )
        return raw.decode("utf-8", errors="replace")


def _is_local_request(request: Request) -> bool:
    """Treat localhost traffic as internal for local development (connection peer, not X-Forwarded-For).

    A page from another website can make the browser on this machine send a request too. Its address is then
    in Origin or Host, so both have to be local as well.
    """
    peer = request.scope.get("caselinker.peer")
    names = [peer[0] if peer else "", request.url.hostname]
    if "origin" in request.headers:
        found = re.fullmatch(r"https?://\[?([^/\]]+?)\]?(?::\d+)?", request.headers["origin"])
        names.append(found[1] if found else "")
    return all(name in {"127.0.0.1", "::1", "localhost", "0.0.0.0"} for name in names)


_BULK_CASES_FORBIDDEN_DETAIL = (
    "Bulk corpus export is restricted to local usage and access holders. "
    "To request full access to the corpus, please email mramachandra@umass.edu for the API key."
)

_CORPUS_FORBIDDEN_DETAIL = (
    "Corpus export is restricted to local usage and trusted API key holders. "
    "GET /api/corpus requires a CaseLinker-Key listed in CASELINKER_TRUSTED_KEYS. "
    "Email mramachandra@umass.edu to request a key."
)

_LIFECYCLE_API_FORBIDDEN_DETAIL = (
    "Lifecycle data export is restricted to local usage and trusted API key holders. "
    "The /lifecycle visualization is public; programmatic access to GET /api/lifecycle/* "
    "requires a CaseLinker-Key listed in CASELINKER_TRUSTED_KEYS. "
    "Email mramachandra@umass.edu to request a key."
)


_CASE_ID_DAILY_LIMIT = 20
_CASE_ID_DAILY_LIMIT_DETAIL = (
    "Daily case id export limit reached (20/day). CaseLinker is open research! "
    "If you're building on this data or need bulk access, please email mramachandra@umass.edu "
    "to request a free API key for api/cases. Case id export resets at midnight UTC."
)
_case_id_daily_counts: Dict[str, int] = {}
_case_id_daily_lock = threading.Lock()


def _has_trusted_case_export_key(request: Request) -> bool:
    """True when CaseLinker-Key matches a non-empty entry in CASELINKER_TRUSTED_KEYS."""
    if not CASELINKER_TRUSTED_KEYS:
        return False
    provided = (request.headers.get("CaseLinker-Key") or "").strip()
    return bool(provided) and provided in CASELINKER_TRUSTED_KEYS


def _has_bulk_corpus_access(request: Request) -> bool:
    """Localhost or trusted partner key (bulk export and unsanitized single-case payloads)."""
    return _is_local_request(request) or _has_trusted_case_export_key(request)


def _log_full_export(request: Request) -> None:
    """Record a full corpus export. The key itself is never logged, only a fingerprint of it."""
    key = (request.headers.get("CaseLinker-Key") or "").strip()
    who = "local"
    if key in CASELINKER_TRUSTED_KEYS:
        who = "key " + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
    logger.info("Full corpus export: %s by %s", request.url.path, who)


def _enforce_case_id_daily_limit(request: Request) -> None:
    """
    Per-IP daily cap on GET /api/cases/{case_id} (midnight UTC reset).
    Exempt: localhost and CaseLinker-Key in CASELINKER_TRUSTED_KEYS.
    """
    if _is_local_request(request) or _has_trusted_case_export_key(request):
        return

    client_ip = request.client.host if request.client else ""
    day = datetime.utcnow().strftime("%Y-%m-%d")
    bucket = f"{client_ip}|{day}"

    with _case_id_daily_lock:
        stale = [k for k in _case_id_daily_counts if not k.endswith(f"|{day}")]
        for k in stale:
            _case_id_daily_counts.pop(k, None)

        count = _case_id_daily_counts.get(bucket, 0)
        if count >= _CASE_ID_DAILY_LIMIT:
            raise HTTPException(status_code=429, detail=_CASE_ID_DAILY_LIMIT_DETAIL)
        _case_id_daily_counts[bucket] = count + 1


_LLM_DAILY_LIMIT = 50
_LLM_DAILY_LIMIT_DETAIL = (
    "Daily LLM chat limit reached (50/day). Resets at midnight UTC. "
    "For higher limits, email mramachandra@umass.edu."
)
_llm_daily_counts: Dict[str, int] = {}
_llm_daily_lock = threading.Lock()


def _enforce_llm_daily_limit(request: Request) -> None:
    """Per-IP daily cap on POST /api/llm/chat (midnight UTC). Exempt: localhost and CaseLinker-Key."""
    if _is_local_request(request) or _has_trusted_case_export_key(request):
        return

    client_ip = request.client.host if request.client else ""
    day = datetime.utcnow().strftime("%Y-%m-%d")
    bucket = f"{client_ip}|{day}"

    with _llm_daily_lock:
        stale = [k for k in _llm_daily_counts if not k.endswith(f"|{day}")]
        for k in stale:
            _llm_daily_counts.pop(k, None)

        count = _llm_daily_counts.get(bucket, 0)
        if count >= _LLM_DAILY_LIMIT:
            raise HTTPException(status_code=429, detail=_LLM_DAILY_LIMIT_DETAIL)
        _llm_daily_counts[bucket] = count + 1


def _strip_person_names(obj: Any) -> Any:
    """Drop every ``entity`` key (the name a reader tied to an age) from an assertion payload."""
    if isinstance(obj, dict):
        obj.pop("entity", None)
        for v in obj.values():
            _strip_person_names(v)
    elif isinstance(obj, list):
        for v in obj:
            _strip_person_names(v)
    return obj


_PUBLIC_CASE_RAW_KEYS = ("raw_data", "case_text")


def _sanitize_case_for_public(case: Dict[str, Any]) -> Dict[str, Any]:
    """Public case payload: no raw narrative, people masked, full release served redacted.

    Raw text stays for localhost and trusted keys. Public callers get
    ``case_text_redacted`` (the release with every person span masked) and features
    whose labels and admission excerpts carry no names.
    """
    text = _extract_case_text_value(case)
    had_features = isinstance(case.get("extracted_features"), dict)
    extracted = case.get("extracted_features") if had_features else {}
    text = text or str(extracted.get("case_text") or "")
    spans = people_mask.spans_for(extracted or case, text)
    for key in _PUBLIC_CASE_RAW_KEYS:
        case.pop(key, None)
        extracted.pop(key, None)
    case = {**people_mask.mask_feature_strings(
        {**{k: v for k, v in case.items() if k not in ("extracted_features", "id")}, "person_spans": spans}, text),
        "id": case.get("id")}
    if had_features:
        case["extracted_features"] = people_mask.mask_feature_strings({**extracted, "person_spans": spans}, text)
    if text:
        case["case_text_redacted"] = people_mask.public_text(text, spans)
    return case


def _sanitize_tagged_cases_response(request: Request, out: Dict[str, Any]) -> Dict[str, Any]:
    """A tag can match most of the corpus, so its cases carry fields and no text without bulk corpus access.

    The text of one case, with people masked, is at GET /api/cases/{case_id}.
    """
    if _has_bulk_corpus_access(request):
        return out
    cases = [_sanitize_case_for_public(dict(c)) for c in out.get("cases", []) if isinstance(c, dict)]
    for case in cases:
        case.pop("case_text_redacted", None)
    return {"cases": cases}


def _extract_case_text_value(case: Dict[str, Any]) -> str:
    """Best-effort extraction of case narrative text from a case payload."""
    direct = case.get("case_text")
    if isinstance(direct, str) and direct.strip():
        return direct

    raw_data = case.get("raw_data")
    if isinstance(raw_data, dict):
        text = raw_data.get("case_text")
        if isinstance(text, str) and text.strip():
            return text
    elif isinstance(raw_data, str) and raw_data.strip():
        try:
            parsed = json.loads(raw_data)
            if isinstance(parsed, dict):
                text = parsed.get("case_text")
                if isinstance(text, str) and text.strip():
                    return text
        except Exception:
            pass
    return ""


def _attach_case_text_to_automated_analysis(analysis: Dict[str, Any], public: bool = True) -> Dict[str, Any]:
    """
    Copy of ``analysis`` whose triaged cases carry ``case_text`` for the UI modal.

    Public callers get the release with people masked (``people_mask.public_text``);
    localhost and trusted keys get the raw text. The cached analysis is never
    mutated, so one caller's view cannot leak into another's. ``raw_data`` is never
    served here.
    """
    if not isinstance(analysis, dict):
        return analysis

    triaged = analysis.get("triaged_cases")
    if not isinstance(triaged, list) or not triaged:
        return analysis

    ids = []
    for c in triaged:
        if isinstance(c, dict):
            cid = c.get("id")
            if isinstance(cid, str) and cid:
                ids.append(cid)
    ids = list(dict.fromkeys(ids))
    if not ids:
        return analysis

    full_cases = storage.get_cases_by_ids(ids, include_raw_data=True) or []
    text_by_id: Dict[str, str] = {}
    spans_by_id: Dict[str, Any] = {}
    for fc in full_cases:
        if not isinstance(fc, dict):
            continue
        cid = fc.get("id")
        if not isinstance(cid, str) or not cid:
            continue
        text = _extract_case_text_value(fc)
        if text:
            text_by_id[cid] = text
            ef = fc.get("extracted_features")
            spans_by_id[cid] = people_mask.spans_for(ef if isinstance(ef, dict) else fc, text)

    out_triaged = []
    for c in triaged:
        if not isinstance(c, dict):
            out_triaged.append(c)
            continue
        c = dict(c)
        cid = c.get("id")
        text = c.get("case_text") or text_by_id.get(cid, "") if isinstance(cid, str) else c.get("case_text")
        if text:
            if public:
                spans = spans_by_id.get(cid) if text == text_by_id.get(cid) else None
                c["case_text"] = people_mask.public_text(text, spans if spans is not None else people_mask.person_spans(text))
            else:
                c["case_text"] = text
        # Never expose raw_data via this endpoint.
        c.pop("raw_data", None)
        out_triaged.append(c)

    return {**analysis, "triaged_cases": out_triaged}


def _case_summary_slim(case: Dict[str, Any]) -> Dict[str, Any]:
    """Slim case shape for chunk/by-ids summary APIs (no narratives/raw blobs)."""
    out = {
        "id": case.get("id"),
        "source": case.get("source"),
        "source_url": case.get("source_url"),
        "date_start": case.get("date_start"),
        "date_end": case.get("date_end"),
        "date_range": case.get("date_range"),
        "victim_count": case.get("victim_count"),
        "perpetrator_count": case.get("perpetrator_count"),
        "relationship_to_victim": case.get("relationship_to_victim"),
        "platforms_used": case.get("platforms_used"),
        "severity_indicators": case.get("severity_indicators"),
        "case_topics": case.get("case_topics"),
        "tags": case.get("tags"),
        "investigation_type": case.get("investigation_type"),
        "investigation_types": investigation_types_for_case(case),
        "agencies_involved": case.get("agencies_involved"),
        "organizations": case.get("organizations"),
        # Needed by visualization/visualization.html Previous Perpetrator chart and stats (slim API otherwise omits it).
        "perpetrator_registered_sex_offender": case.get("perpetrator_registered_sex_offender"),
    }
    return out


# Press releases and court cases, or one of the two.
CorpusScope = Literal["all", "press", "pacer"]


class CaseIdsBody(BaseModel):
    """Up to 500 case ids per request for batched summaries (no raw narratives)."""

    ids: List[str] = Field(..., min_length=1)


class PlatformTransitionsBody(BaseModel):
    """Case ids whose stated platform moves should be read from the release text."""

    case_ids: List[str] = Field(..., min_length=1, max_length=500)


class LlmChatBody(BaseModel):
    """Public LLM assistant: natural language plus optional read-only SQL on ``cases``."""

    question: str = Field(..., min_length=1, max_length=12000)
    model: Optional[str] = Field(None, max_length=128)
    provider: Optional[str] = Field(None, max_length=32)


class SparqlFromNlBody(BaseModel):
    """Natural-language question → SPARQL 1.1 Query (Groq); no DB tools."""

    question: str = Field(..., min_length=1, max_length=4000)
    model: Optional[str] = Field(None, max_length=128)


# Request logging middleware
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    
    logger.info(
        f"{request.method} {request.url.path}",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "process_time": round(process_time, 3),
            "client_ip": request.client.host if request.client else None
        }
    )
    
    return response

# Initialize storage. Precedence: caselinker serve --db, then DATABASE_URL
# (PostgreSQL), then CASELINKER_DB, then config.DATABASE_PATH.
if os.getenv("CASELINKER_SERVE") == "1" and os.getenv("CASELINKER_SERVE_DB", "").strip():
    from caselinker.serve import serve_database_path

    db_path = serve_database_path()
    storage = CaseStorage(str(db_path))
elif os.getenv("DATABASE_URL"):
    # PostgreSQL - use DATABASE_URL directly
    storage = CaseStorage()
    db_path = None  # PostgreSQL doesn't use file path
elif os.getenv("CASELINKER_DB", "").strip():
    # SQLite at the path CASELINKER_DB names (same rule as src/main.py's
    # get_database_path). Like the fallback below, a missing file is
    # created empty; the graph builder is the one that errors on it.
    db_path = Path(os.getenv("CASELINKER_DB", "").strip())
    storage = CaseStorage(str(db_path))
else:
    # SQLite - use file path
    try:
        from config import DATABASE_PATH
    except ImportError:
        DATABASE_PATH = "caselinker.db"
    
    # Fix path for Railway - Procfile runs from 'run/' directory, so go up one level
    if Path(__file__).parent.name == 'run':
        db_path = Path(__file__).parent.parent / DATABASE_PATH
    else:
        db_path = Path(DATABASE_PATH)
    
    storage = CaseStorage(str(db_path))

# --- NL LLM (Groq + read-only ``cases`` SELECT) --------------------------------

_GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
_GEMINI_CHAT_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
_NL_DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
_NL_DEFAULT_GEMINI_MODEL = "gemini-2.0-flash"
_NL_MAX_SQL_LEN = 4000
_NL_MAX_TOOL_ROUNDS = 8
_NL_MAX_ROWS_TO_MODEL = 12
_NL_MAX_CELL_CHARS = 220
_NL_MAX_TOOL_JSON_CHARS = 9000
_NL_FORBIDDEN_SQL_SNIPPETS = ("--", "/*", "*/")
_NL_FORBIDDEN_KEYWORDS = (
    "insert ",
    "update ",
    "delete ",
    "drop ",
    "alter ",
    "create ",
    "truncate ",
    "attach ",
    "detach ",
    "pragma ",
    "vacuum ",
    "replace ",
    "grant ",
    "revoke ",
    "copy ",
    "call ",
    "execute ",
    "merge ",
    "upsert ",
    "into outfile",
    "load_file",
    "xp_cmdshell",
    "pg_sleep",
    "benchmark(",
    "waitfor delay",
)
_NL_FORBIDDEN_IDENTIFIERS = (
    "sqlite_master",
    "sqlite_temp",
    "sqlite_schema",
    "information_schema",
    "pg_catalog",
    "pg_roles",
    "pg_user",
    "pg_shadow",
    "pg_authid",
    "pg_stat_activity",
    "victim_demographics",
    "perpetrator_demographics",
    "prosecution_outcomes",
    "document_facts",
    "document_filings",
    "precomputed_clusters",
    "cluster_groups_slim",
    "technology_revolver_slim",
    "dblink",
    "lo_import",
    "lo_export",
)


def _nl_pick_groq_model(provider: Optional[str], override: Optional[str]) -> str:
    o = (override or "").strip()
    if o and re.match(r"^[\w.\-]{1,128}$", o):
        return o
    _ = provider
    return _NL_DEFAULT_GROQ_MODEL


def _nl_reload_dotenv_for_llm() -> None:
    """Re-read ``.env`` so keys added without restarting the server are visible (override=False)."""
    try:
        from dotenv import load_dotenv

        run_dir = Path(__file__).resolve().parent
        root = run_dir.parent
        for p in (root / ".env", run_dir / ".env"):
            if p.is_file():
                load_dotenv(p, override=False)
    except ImportError:
        pass


def _nl_strip_api_key_value(v: str) -> str:
    s = (v or "").strip().strip("\ufeff")
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def _nl_gemini_dotenv_merged() -> Dict[str, Any]:
    """Read ``.env`` files directly so values are found even when ``os.environ`` has an empty placeholder."""
    try:
        from dotenv import dotenv_values
    except ImportError:
        return {}
    run_dir = Path(__file__).resolve().parent
    root = run_dir.parent
    merged: Dict[str, Any] = {}
    for p in (root / ".env", run_dir / ".env"):
        if not p.is_file():
            continue
        d = dotenv_values(str(p))
        if not isinstance(d, dict):
            continue
        for kk, vv in d.items():
            if kk is None:
                continue
            key = str(kk).strip().lstrip("\ufeff")
            if vv is None:
                continue
            s = str(vv).strip()
            if s:
                merged[key] = vv
    return merged


def _nl_resolve_gemini_api_key() -> str:
    """Resolve Gemini / Google AI Studio key from env and from ``.env`` files (file wins over empty env)."""
    _nl_reload_dotenv_for_llm()
    names = (
        "GEMINI_API_KEY",
        "CASELINKER_GEMINI_API_KEY",
        "GOOGLE_GENERATIVE_AI_API_KEY",
        "gemini_api_key",
        "GEMINI_KEY",
        "GOOGLE_API_KEY",
    )
    file_vals = _nl_gemini_dotenv_merged()
    for k in names:
        v = _nl_strip_api_key_value(os.getenv(k, ""))
        if not v:
            v = _nl_strip_api_key_value(str(file_vals.get(k) or ""))
        if v and not (v.startswith("${") and v.endswith("}")):
            return v
    return ""


def _nl_pick_gemini_model(override: Optional[str]) -> str:
    o = (override or "").strip()
    if o and o.lower().startswith("gemini") and re.match(r"^[\w.\-]{1,128}$", o):
        # Incomplete placeholders (e.g. "gemini", "gemini-") are not valid model ids on Google.
        if re.fullmatch(r"(?i)gemini-?", o):
            pass
        else:
            return o
    env_m = (os.getenv("CASELINKER_GEMINI_MODEL") or os.getenv("GEMINI_MODEL") or "").strip()
    if env_m and re.match(r"^[\w.\-]{1,128}$", env_m):
        return env_m
    return _NL_DEFAULT_GEMINI_MODEL


def _nl_validate_select_sql(sql: str) -> str:
    s = (sql or "").strip()
    if not s:
        raise ValueError("Empty SQL")
    if len(s) > _NL_MAX_SQL_LEN:
        raise ValueError("SQL exceeds maximum length")
    for bad in _NL_FORBIDDEN_SQL_SNIPPETS:
        if bad in s:
            raise ValueError("SQL comments are not allowed")
    core = s.rstrip().rstrip(";")
    if ";" in core:
        raise ValueError("Multiple SQL statements are not allowed")
    s = core
    if not re.match(r"(?is)^\s*select\s+", s):
        raise ValueError("Only a single SELECT statement is allowed")
    low = s.lower()
    for kw in _NL_FORBIDDEN_KEYWORDS:
        if kw in low:
            raise ValueError(f"Disallowed SQL keyword or construct: {kw.strip()!r}")
    for ident in _NL_FORBIDDEN_IDENTIFIERS:
        if re.search(rf"(?i)\b{re.escape(ident)}\b", s):
            raise ValueError(f"Disallowed identifier: {ident}")
    if not re.search(r"(?is)\bfrom\s+(?:cases|document_cases)\b", s):
        raise ValueError("Query must read from the cases table (FROM cases) or the document_cases table")
    # Public SQL never returns source text: raw_data is off limits, extracted_features may filter but not be selected.
    if re.search(r"(?i)\braw_data\b", s):
        raise ValueError("raw_data (source text) is not available to the assistant")
    if re.search(r"(?i)\b(?:union|intersect|except)\b", s):
        raise ValueError("Compound SELECTs (UNION / INTERSECT / EXCEPT) are not allowed")
    sel = re.match(r"(?is)^\s*select\s+(.*?)\s+from\s+(?:cases|document_cases)\b", s)
    select_list = sel.group(1) if sel else s
    if re.search(r"(?i)\bextracted_features\b|\bselect\b", select_list):
        raise ValueError("extracted_features can filter rows (WHERE) but cannot be selected")
    if re.search(r"(?is)\binto\s+", s):
        raise ValueError("SELECT INTO is not allowed")
    question_sql.check(s)
    return _nl_ensure_outer_limit(s, cap=100)


def _nl_ensure_outer_limit(sql: str, cap: int) -> str:
    t = sql.strip().rstrip(";")
    m = re.search(r"\blimit\s+(\d+)\s*$", t, flags=re.I)
    if m:
        n = int(m.group(1))
        if n > cap:
            t = re.sub(r"\blimit\s+\d+\s*$", f" LIMIT {cap}", t, count=1, flags=re.I)
        return t
    return t + f" LIMIT {cap}"


def _nl_sanitize_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in rows[:_NL_MAX_ROWS_TO_MODEL]:
        d: Dict[str, Any] = {}
        for k, v in r.items():
            if k == "raw_data":
                d[k] = "[omitted]"
                continue
            if isinstance(v, str):
                # Defense in depth: no person name reaches the model, whatever the SELECT.
                v = people_mask.mask_person_names(v, surnames=people_mask.person_surnames(v))[0]
                if len(v) > _NL_MAX_CELL_CHARS:
                    v = v[:_NL_MAX_CELL_CHARS] + "..."
            d[k] = v
        out.append(d)
    return out


def _nl_json_tool_content(tool_payload: Dict[str, Any]) -> str:
    """Keep tool messages under Groq TPM limits (on-demand tier is tight)."""
    s = json.dumps(tool_payload, default=str)
    if len(s) <= _NL_MAX_TOOL_JSON_CHARS:
        return s
    rows = tool_payload.get("rows")
    if isinstance(rows, list) and rows:
        n = len(rows)
        for keep in (8, 5, 3, 1):
            slim = {
                **{k: v for k, v in tool_payload.items() if k != "rows"},
                "rows": rows[:keep],
                "_truncated": True,
                "_note": f"Showing {keep} of {n} rows to fit token limits; use COUNT or narrower SELECT.",
            }
            s = json.dumps(slim, default=str)
            if len(s) <= _NL_MAX_TOOL_JSON_CHARS:
                return s
    return json.dumps(
        {
            "error": "Tool result too large for the model context; use COUNT(*), fewer columns, or a narrower WHERE.",
            "_truncated": True,
        },
        default=str,
    )


def _nl_execute_cases_select(sql: str, *, use_postgres: bool, sqlite_path: str) -> List[Dict[str, Any]]:
    validated = _nl_validate_select_sql(sql)
    if use_postgres:
        from psycopg2.extras import RealDictCursor

        from caselinker.storage.storage_postgres import get_connection, return_connection

        conn = get_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = %s", (question_sql.TIME_LIMIT_S * 1000,))
            cur.execute(validated)
            rows = cur.fetchall() or []
            return [dict(x) for x in rows]
        finally:
            try:
                cur.close()
            finally:
                return_connection(conn)

    import sqlite3

    path = Path(sqlite_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {path}")
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=15.0)
    conn.row_factory = sqlite3.Row
    stop_at = time.monotonic() + question_sql.TIME_LIMIT_S
    conn.set_progress_handler(lambda: time.monotonic() > stop_at, 10_000)
    try:
        cur = conn.execute(validated)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _nl_tool_schema() -> List[Dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "query_cases_database",
                "description": (
                    "One read-only SELECT on `cases` (press releases) or `document_cases` (court cases) for counts/filters/aggregates. "
                    "Never guess counts. JSON-ish columns are TEXT: use LIKE/ILIKE."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sql": {
                            "type": "string",
                            "description": "Single SELECT, FROM cases or FROM document_cases; may join document_case_links.",
                        }
                    },
                    "required": ["sql"],
                },
            },
        }
    ]


def _nl_system_prompt(dialect_label: str) -> str:
    return f"""CaseLinker assistant (journalists, law enforcement, researchers). Database: {dialect_label}.

Answer directly in plain language; avoid repetitive disclaimers unless the user asks for legal advice.
For any count, filter, or aggregate from stored cases, call query_cases_database once with a single SELECT. Never invent numbers.

Table cases (TEXT unless noted): id, source, source_url, date_start, date_end, victim_count (int), perpetrator_count (int), relationship_to_victim, platforms_used, severity_indicators, case_topics, tags, notes, extracted_features. JSON arrays live as text—use LIKE or ILIKE (Postgres). extracted_features may be used in WHERE to filter but cannot be selected. Name columns (no SELECT *). Source text and person names are never available; do not try to name people. platforms_used is an alphabetical set, not the order platforms were used and not a pathway. Stated moves are not in that column.

Table cases holds press releases. Table document_cases holds court cases read from federal filings (PACER, RECAP), with the columns id, source, date_start, date_end, victim_count, platforms_used, severity_indicators, case_topics, extracted_features. Table document_case_links (case_id, press_case_id) says which release a court case is about. The two are one prosecution, so say which table a count is from and never add the two counts together.

Tool SQL: one SELECT, must include FROM cases or FROM document_cases; no comments or multi-statement; server adds LIMIT 100.

After tool results, summarize briefly. If SQL fails, suggest a simpler query."""


def _nl_openai_compatible_chat(
    *,
    chat_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]],
    timeout: float,
    log_label: str,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 2048,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    r = requests.post(
        chat_url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout,
    )
    if not r.ok:
        logger.warning("%s HTTP %s: %s", log_label, r.status_code, r.text[:500])
    r.raise_for_status()
    return r.json()


def _nl_message_from_response(data: Dict[str, Any]) -> Dict[str, Any]:
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("LLM returned no choices")
    return choices[0].get("message") or {}


def nl_llm(
    question: str,
    *,
    provider: Optional[str],
    model_override: Optional[str],
    api_key: str,
    timeout_per_request: float = 90.0,
) -> Dict[str, Any]:
    """
    Chat with function-calling (validated read-only SELECT on ``cases`` only).

    **Groq** (default): leave the model field empty or set a Groq model id.

    **Gemini**: set the model field to a string starting with ``gemini`` (e.g. ``gemini-`` or
    ``gemini-2.5-flash`` for a specific id). Requires ``GEMINI_API_KEY`` / ``gemini_api_key`` /
    ``GOOGLE_API_KEY`` on the server. No automatic fallback between providers.
    """
    use_pg = bool(os.getenv("DATABASE_URL"))
    dialect_label = "postgresql" if use_pg else "sqlite"
    mo = (model_override or "").strip()
    use_gemini = bool(mo and mo.lower().startswith("gemini"))

    if use_gemini:
        gemini_key = _nl_resolve_gemini_api_key()
        if not gemini_key:
            raise RuntimeError(
                "Gemini is selected (model field starts with gemini) but no Gemini API key was found. "
                "Set one of: GEMINI_API_KEY, CASELINKER_GEMINI_API_KEY, GOOGLE_GENERATIVE_AI_API_KEY, "
                "gemini_api_key, GEMINI_KEY, or GOOGLE_API_KEY in the project root `.env` "
                "(same directory as `run/`) or in the process environment, then try again. "
                "If you just edited `.env`, restart the server if the key still is not picked up."
            )
        gemini_model = _nl_pick_gemini_model(model_override)
        groq_model = _NL_DEFAULT_GROQ_MODEL
    else:
        gemini_key = ""
        gemini_model = _NL_DEFAULT_GEMINI_MODEL
        groq_model = _nl_pick_groq_model(provider, model_override)

    def _sql_executor(sql: str) -> List[Dict[str, Any]]:
        sp = str(db_path) if db_path is not None else ""
        return _nl_execute_cases_select(sql, use_postgres=use_pg, sqlite_path=sp)

    def _invoke_llm(msgs: List[Dict[str, Any]], tls: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
        if use_gemini:
            return _nl_openai_compatible_chat(
                chat_url=_GEMINI_CHAT_URL,
                api_key=gemini_key,
                model=gemini_model,
                messages=msgs,
                tools=tls,
                timeout=timeout_per_request,
                log_label="Gemini",
            )
        return _nl_openai_compatible_chat(
            chat_url=_GROQ_CHAT_URL,
            api_key=api_key,
            model=groq_model,
            messages=msgs,
            tools=tls,
            timeout=timeout_per_request,
            log_label="Groq",
        )

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": _nl_system_prompt(dialect_label)},
        {"role": "user", "content": question},
    ]
    tools = _nl_tool_schema()
    tool_rounds = 0
    active_model = gemini_model if use_gemini else groq_model

    for _ in range(_NL_MAX_TOOL_ROUNDS):
        data = _invoke_llm(messages, tools)
        active_model = gemini_model if use_gemini else groq_model
        msg = _nl_message_from_response(data)
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return {
                    "answer": content.strip(),
                    "model": active_model,
                    "dialect": dialect_label,
                    "tool_rounds": tool_rounds,
                }
            return {
                "answer": "(No text reply from the model. Try rephrasing your question.)",
                "model": active_model,
                "dialect": dialect_label,
                "tool_rounds": tool_rounds,
            }

        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content"),
                "tool_calls": tool_calls,
            }
        )

        for tc in tool_calls:
            tool_rounds += 1
            tid = tc.get("id") or "call_unknown"
            fn = (tc.get("function") or {}).get("name")
            raw_args = (tc.get("function") or {}).get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else {}
            except json.JSONDecodeError:
                args = {}
            if fn != "query_cases_database":
                tool_payload: Dict[str, Any] = {"error": f"Unknown tool {fn!r}"}
            else:
                sql = args.get("sql") if isinstance(args, dict) else None
                if not isinstance(sql, str) or not sql.strip():
                    tool_payload = {"error": "Missing sql string in tool arguments"}
                else:
                    try:
                        rows = _sql_executor(sql.strip())
                        tool_payload = {
                            "row_count": len(rows),
                            "rows": _nl_sanitize_rows(rows),
                        }
                    except Exception as ex:  # noqa: BLE001
                        logger.info("LLM SQL tool error: %s", ex)
                        tool_payload = {"error": str(ex)}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tid,
                    "name": "query_cases_database",
                    "content": _nl_json_tool_content(tool_payload),
                }
            )

    return {
        "answer": "Stopped after too many tool rounds - please ask a simpler question.",
        "model": active_model,
        "dialect": dialect_label,
        "tool_rounds": tool_rounds,
    }


# Facet tree API: rebuilt when case count changes (not persisted to disk)
_facet_tree_cache_payload: Optional[Dict[str, Any]] = None
_facet_tree_cache_key: Optional[tuple] = None


def _facet_field_bad_request(message: str, unknown: List[str]) -> HTTPException:
    """400 for a facet filter that names unknown fields or is malformed (never a silent no-filter)."""
    return HTTPException(
        status_code=400,
        detail={
            "error": message,
            "unknown": unknown,
            "allowed": [k for k, _ in DEFAULT_FACET_ORDER],
        },
    )


def _parse_facet_constraints_param(raw: Optional[str]) -> Dict[str, List[str]]:
    """Query JSON: { field_key: [allowed values, ...], ... }; any tag on the case may match."""
    if not raw or not str(raw).strip():
        return {}
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _facet_field_bad_request("facet_constraints must be a JSON object", []) from exc
    if not isinstance(obj, dict):
        raise _facet_field_bad_request("facet_constraints must be a JSON object", [])
    valid_keys = {k for k, _ in DEFAULT_FACET_ORDER}
    unknown = sorted(str(k) for k in obj if str(k) not in valid_keys)
    if unknown:
        raise _facet_field_bad_request("Unknown facet_constraints field(s)", unknown)
    out: Dict[str, List[str]] = {}
    for k, v in obj.items():
        fk = str(k)
        if isinstance(v, list):
            out[fk] = [str(x) for x in v if x is not None and str(x).strip() != ""]
        elif v is not None and str(v).strip():
            out[fk] = [str(v).strip()]
    return out


def _parse_include_facets_param(raw: Optional[str]) -> Optional[List[str]]:
    """Comma-separated field keys for ``/api/facet-tree``.

    ``None`` (query param absent): full DEFAULT order.
    Present but empty (e.g. ``?include_facets=``): no partition fields — one cohort.
    An unknown field name is a 400, not a silent drop.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return []
    valid = {k for k, _ in DEFAULT_FACET_ORDER}
    parts = [p.strip() for p in s.split(",") if p.strip()]
    unknown = [p for p in parts if p not in valid]
    if unknown:
        raise _facet_field_bad_request("Unknown include_facets field(s)", unknown)
    return parts or None


def _redis_cache_payload_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:48]


def _triage_saved_bundle_corpus_live(constraints: Dict[str, List[str]]) -> Dict[str, Any]:
    """
    Run the saved triage bundle on live DB cases (facet-filtered when constraints are set).
    Response shape matches the former /api/triage-model-corpus JSON-file contract; no
    triage_corpus_predictions.json is read.
    """
    try:
        from caselinker.analysis.triage import build_corpus_predictions_payload, default_bundle_path, load_triage_bundle
    except ImportError as e:
        logger.warning("triage live corpus: import failed: %s", e)
        return {
            "corpus_predictions_available": False,
            "corpus_error": f"Triage module unavailable: {e}",
            "model_case_ids_by_tier": {},
            "corpus_class_names": [],
            "n_cases": 0,
            "facet_filter_applied": bool(constraints),
            "corpus_predictions_stale": False,
        }

    try:
        bundle_path = default_bundle_path()
        bundle = load_triage_bundle(bundle_path)
    except FileNotFoundError as e:
        return {
            "corpus_predictions_available": False,
            "corpus_error": str(e),
            "model_case_ids_by_tier": {},
            "corpus_class_names": [],
            "n_cases": 0,
            "facet_filter_applied": bool(constraints),
            "corpus_predictions_stale": False,
        }
    except Exception as e:
        logger.exception("triage live corpus: bundle load failed")
        return {
            "corpus_predictions_available": False,
            "corpus_error": f"Could not load triage bundle: {e}",
            "model_case_ids_by_tier": {},
            "corpus_class_names": [],
            "n_cases": 0,
            "facet_filter_applied": bool(constraints),
            "corpus_predictions_stale": False,
        }

    bp_resolved = str(Path(bundle_path).resolve())
    cases = storage.get_all_cases(include_raw_data=False) or []
    enrich_cases_with_era_period(cases)
    filtered = filter_cases_by_constraints(cases, constraints) if constraints else cases

    if not filtered:
        cn = list(bundle.class_names)
        return {
            "corpus_predictions_available": True,
            "model_case_ids_by_tier": {n: [] for n in cn},
            "corpus_class_names": cn,
            "n_cases": 0,
            "corpus_predictions_stale": False,
            "facet_filter_applied": bool(constraints),
            "corpus_predictions_meta": {
                "generated_at": datetime.now().isoformat(),
                "bundle_path": bp_resolved,
                "n_cases_db": len(cases),
                "n_cases_in_view": 0,
                "source": "live_db",
            },
        }

    try:
        payload = build_corpus_predictions_payload(filtered, bundle, bp_resolved)
    except Exception as e:
        logger.exception("triage live corpus: inference failed")
        return {
            "corpus_predictions_available": False,
            "corpus_error": (
                f"Model inference failed ({e}). Retrain with the same Python as the API: "
                "./.venv/bin/python scripts/run/train_triage_model.py --out models/triage_bundle.joblib"
            ),
            "model_case_ids_by_tier": {},
            "corpus_class_names": [],
            "n_cases": 0,
            "facet_filter_applied": bool(constraints),
            "corpus_predictions_stale": False,
        }

    return {
        "corpus_predictions_available": True,
        "model_case_ids_by_tier": payload["model_case_ids_by_tier"],
        "corpus_class_names": payload["class_names"],
        "n_cases": payload["n_cases"],
        "corpus_predictions_stale": False,
        "facet_filter_applied": bool(constraints),
        "corpus_predictions_meta": {
            "generated_at": payload["generated_at"],
            "bundle_path": payload["bundle_path"],
            "n_cases_db": len(cases),
            "n_cases_in_view": payload["n_cases"],
            "source": "live_db",
        },
    }


def _facet_tree_cache_key_tuple(
    case_count: Any,
    max_depth: Optional[int],
    constraints: Dict[str, List[str]],
    include_facets: Optional[List[str]],
) -> tuple:
    if include_facets is None:
        inc = "*"
    elif len(include_facets) == 0:
        inc = ""
    else:
        inc = ",".join(sorted(include_facets))
    cons = json.dumps(constraints, sort_keys=True, ensure_ascii=True)
    return (case_count, max_depth, cons, inc)

# Cached case count & latest updated_at (avoids DB hit on every request)
_case_count_cache = None
_case_count_cache_time = 0.0
_case_updated_cache = None
_case_updated_cache_time = 0.0
_CASE_COUNT_TTL = 30  # seconds


def _perpetrator_age_bin_label(age: int) -> str:
    """Label for stats chart: ages 18–19 use explicit bin (perp ages are filtered to 18+)."""
    if 18 <= age <= 19:
        return "18-19"
    lo = (age // 5) * 5
    return f"{lo}-{lo + 4}"


def _agencies_involved_for_case(case: Dict[str, Any], parse_field) -> set:
    """Unique stored agency labels for one case (agencies_involved only; no read-path rewrite)."""
    agencies = parse_field(case.get("agencies_involved", []))
    out: set = set()
    for org in agencies:
        if org and isinstance(org, str) and org.strip():
            out.add(org.strip())
    return out


_corpus_ids_cache = None
_corpus_fp_cache = None
_corpus_fp_time = 0.0


def current_corpus():
    """(id set, fingerprint). Cached with the case count. Changes when ids or updated_at change."""
    global _corpus_ids_cache, _corpus_fp_cache, _corpus_fp_time
    now = time.time()
    if _corpus_fp_cache and (now - _corpus_fp_time) < _CASE_COUNT_TTL:
        return _corpus_ids_cache, _corpus_fp_cache
    from corpus_cache import corpus_fingerprint
    rows = storage.get_source_date_rows()
    ids = frozenset(row[0] for row in rows if row and row[0])
    fp = corpus_fingerprint(ids, get_cases_last_updated())
    _corpus_ids_cache = ids
    _corpus_fp_cache = fp
    _corpus_fp_time = now
    return ids, fp


def _payload_is_current(payload, scope: str = "all") -> bool:
    from corpus_cache import payload_matches_corpus
    linked = {case["id"] for case in _court_cases()} if scope == "all" else ()
    return payload_matches_corpus(payload, scoped_corpus(scope)[2], linked)


_court_cache: Tuple[float, List[Dict[str, Any]], str] = (0.0, [], "")  # when read, the cases, their version


def _court_cases() -> List[Dict[str, Any]]:
    """The stored court cases, read again after the time the case count is kept. A failed read keeps the last ones."""
    global _court_cache
    if time.time() - _court_cache[0] >= _CASE_COUNT_TTL:
        try:
            court = court_cases(storage)
            _court_cache = (time.time(), court, corpus_version(court))
        except Exception as exc:
            if not _court_cache[0]:
                raise
            logger.warning("court cases not read: %s", exc)
    return _court_cache[1]


def _court_version() -> str:
    _court_cases()
    return _court_cache[2]


def scoped_corpus(scope: str = "all"):
    """(row number, version, case ids) of the stored analysis of a scope (corpus_cache.scope_key)."""
    from corpus_cache import scope_key
    return scope_key(
        scope,
        current_corpus()[0],
        _court_cases(),
        _court_version(),
        press_updated=get_cases_last_updated(),
    )


def scope_version(scope: str = "all"):
    """What a cached answer for this scope depends on: press count + latest updated_at, and court version."""
    press_ver, read = cases_version(), _court_version()
    if scope == "press" or (scope == "all" and not read):
        return press_ver
    return f"{press_ver}+{read}" if scope == "all" else f"pacer-{read or 0}"


def corpus_counts() -> Dict[str, int]:
    """Press releases, court cases, and how many releases have a court case."""
    court = _court_cases()
    return {"press": get_case_count(), "pacer": len(court), "linked": len({link["case_id"] for case in court for link in case["linked_cases"]})}


def get_case_count() -> int:
    """
    Lightweight helper for counting cases.
    Cached for 30s to avoid DB hit on every cluster-groups/stats request.
    """
    global _case_count_cache, _case_count_cache_time
    try:
        now = time.time()
        if _case_count_cache is not None and (now - _case_count_cache_time) < _CASE_COUNT_TTL:
            return _case_count_cache
        count = storage.get_case_count()
        _case_count_cache = count
        _case_count_cache_time = now
        return count
    except Exception:
        return _case_count_cache if _case_count_cache is not None else 0


def get_cases_last_updated() -> Optional[str]:
    """
    Latest updated_at timestamp across stored cases (MAX(updated_at)).
    Cached for the same TTL as get_case_count() so in-place edits invalidate caches.
    """
    global _case_updated_cache, _case_updated_cache_time
    try:
        now = time.time()
        if _case_updated_cache_time and (now - _case_updated_cache_time) < _CASE_COUNT_TTL:
            return _case_updated_cache
        getter = getattr(storage, "get_cases_last_updated", None)
        updated = getter() if callable(getter) else None
        _case_updated_cache = updated
        _case_updated_cache_time = now
        return updated
    except Exception:
        return _case_updated_cache


def cases_version() -> str:
    """Cache version for press cases combining count and latest updated_at."""
    count = get_case_count()
    updated = get_cases_last_updated()
    return f"{count}:{updated}" if updated else str(count)


def _slim_for_cluster_groups(case_groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Strip case objects to ID strings only - frontend only needs IDs for the bubble chart.
    Full case data is fetched via /api/cases when user clicks. Reduces payload 10-50x.
    """
    if not case_groups:
        return []
    result = []
    for group in case_groups:
        slim_group = {k: v for k, v in group.items() if k != 'cases' and k != 'internal_groups'}
        cases = group.get('cases', [])
        slim_group['cases'] = [
            c.get('id') if isinstance(c, dict) else (c if isinstance(c, str) else None)
            for c in cases
        ]
        slim_group['cases'] = [x for x in slim_group['cases'] if x]
        internal = group.get('internal_groups', [])
        slim_group['internal_groups'] = [
            {
                'cases': [
                    c.get('id') if isinstance(c, dict) else (c if isinstance(c, str) else None)
                    for c in ig.get('cases', [])
                ],
                'size': ig.get('size', 0)
            }
            for ig in internal
        ]
        for ig in slim_group['internal_groups']:
            ig['cases'] = [x for x in ig['cases'] if x]
        result.append(slim_group)
    return result


# --- Automated analysis / cluster warmup (never compute on the request path) ---
_automated_analysis_lock = threading.Lock()
_automated_analysis_computing = False
_automated_analysis_compute_count = 0  # asserts single-flight under concurrent cold hits
_automated_analysis_mem_cache = None
_automated_analysis_mem_case_count = None
_CASES_SUMMARIES_CHUNK_SEM = threading.BoundedSemaphore(8)

# Declared before startup thread so background warmers never race NameError
_tags_cache = None
_tags_cache_case_count = 0
_cluster_groups_cache = None
_cluster_groups_cache_case_count = None


def _load_cases_slim_chunked(chunk_size: int = 500) -> List[Dict[str, Any]]:
    """Stream cases from DB in chunks (no raw_data) — avoids full-table materialization spike."""
    cases: List[Dict[str, Any]] = []
    offset = 0
    while True:
        chunk = storage.get_cases_slim_chunk(offset, chunk_size) or []
        if not chunk:
            break
        cases.extend(chunk)
        if len(chunk) < chunk_size:
            break
        offset += chunk_size
    return cases


def _hydrate_keyword_sample_texts(cases: List[Dict[str, Any]], sample_n: int = 10) -> None:
    """Attach case_text onto a small sample for semantic keywords (avoid loading all narratives)."""
    sample = [c for c in cases[:sample_n] if isinstance(c, dict) and c.get("id")]
    if not sample:
        return
    ids = [c["id"] for c in sample]
    full = storage.get_cases_by_ids(ids, include_raw_data=True) or []
    text_by_id: Dict[str, str] = {}
    for fc in full:
        if isinstance(fc, dict) and fc.get("id"):
            text = _extract_case_text_value(fc)
            if text:
                text_by_id[fc["id"]] = text
    for c in sample:
        t = text_by_id.get(c["id"])
        if t:
            c["case_text"] = t


def _runtime_cluster_compute_allowed() -> bool:
    """
    Heavy automated-analysis / cluster / technology-revolver compute OOMs Railway.

    Always off unless ALLOW_RUNTIME_CLUSTER_COMPUTE=1. Serve Redis → Postgres slim
    only; refresh offline via scripts/run/precompute_clusters.py.
    """
    allow = os.environ.get("ALLOW_RUNTIME_CLUSTER_COMPUTE", "").strip().lower()
    return allow in ("1", "true", "yes", "on")


def _analyze_court_cases() -> Dict[str, Any]:
    """The analysis of the court cases alone. They are few and carry no text, so this runs on request."""
    return run_automated_analysis([dict(case) for case in _court_cases()])


def _schedule_automated_analysis_warmup(row: int, reason: str = "request", scope: str = "all") -> bool:
    """
    ``row`` is the scope's row number in the stored analyses (scoped_corpus).
    Single-flight: start at most one background compute. Returns True if this call started it.
    Compute NEVER runs on the request thread. No-op on Railway unless explicitly allowed.
    """
    global _automated_analysis_computing, _automated_analysis_compute_count

    if not _runtime_cluster_compute_allowed():
        print(
            f"⏭️  Skipping runtime cluster/AA compute (reason={reason}, "
            f"scope={scope}) — serve precomputed slim/Redis only"
        )
        return False

    with _automated_analysis_lock:
        if _automated_analysis_computing:
            return False
        _automated_analysis_computing = True
        _automated_analysis_compute_count += 1
        compute_id = _automated_analysis_compute_count

    def _runner():
        global _automated_analysis_computing, _automated_analysis_mem_cache, _automated_analysis_mem_case_count
        global _cluster_groups_cache, _cluster_groups_cache_case_count
        global _tags_cache, _tags_cache_case_count
        try:
            # Grep-proof: this string lives only on the startup/background path.
            print(
                f"⚠️  No Redis automated-analysis cache, computing on-demand (this is slow) "
                f"[background compute=#{compute_id} reason={reason}]..."
            )
            cases = _load_cases_slim_chunked()
            if scope == "all":
                cases = join(cases, _court_cases())
            if not cases:
                print("⚠️  Automated analysis warmup: no cases loaded")
                return
            _hydrate_keyword_sample_texts(cases, sample_n=10)
            analysis_results = run_automated_analysis(cases)
            # Warm tags from the same slim load before freeing it
            try:
                case_topics = set()
                severity_indicators = set()
                platforms_used = set()
                investigation_types = set()
                relationships = set()
                status = set()
                for c in cases:
                    for t in (c.get('case_topics') or []):
                        if t: case_topics.add(t)
                    for s in (c.get('severity_indicators') or []):
                        if s: severity_indicators.add(s)
                    for p in (c.get('platforms_used') or []):
                        if p: platforms_used.add(p)
                    for inv_t in investigation_types_for_case(c):
                        investigation_types.add(inv_t)
                    if c.get('relationship_to_victim'): relationships.add(c['relationship_to_victim'])
                    if c.get('perpetrator_registered_sex_offender'): status.add('registered_sex_offender')
                tags_result = {
                    "case_topics": sorted(case_topics), "severity_indicators": sorted(severity_indicators),
                    "platforms_used": sorted(platforms_used), "investigation_types": sorted(investigation_types),
                    "relationships": sorted(relationships), "status": sorted(status)
                }
                _tags_cache = tags_result
                _tags_cache_case_count = scope_version(scope)
                set_cached(get_cache_key('tags', version=_tags_cache_case_count), tags_result, ttl=86400)
            except Exception as tag_err:
                print(f"⚠️  Tags warm during AA compute failed: {tag_err}")
            del cases
            gc.collect()

            stored_aa = storage.store_automated_analysis_slim(analysis_results, row)
            stored_cg = storage.store_precomputed_clusters(analysis_results, row)
            if not stored_aa:
                print("❌ Failed to persist automated_analysis_slim after background compute")
            if not stored_cg:
                print("❌ Failed to persist slim cluster groups after background compute")

            result = {
                "success": True,
                "analysis": analysis_results,
                "cached": True,
                "source": "background",
            }
            _row, _fp, _ids = scoped_corpus(scope)
            cache_key = get_cache_key("automated-analysis", version=_fp)
            redis_ok = set_cached(cache_key, result, ttl=86400)
            _automated_analysis_mem_cache = result
            _automated_analysis_mem_case_count = _fp

            slim_groups = _slim_for_cluster_groups(analysis_results.get("case_groups", []))
            cg_result = {
                "success": True,
                "case_groups": slim_groups,
                "cached": True,
                "source": "background",
            }
            set_cached(get_cache_key("cluster-groups", version=_fp), cg_result, ttl=86400)
            _cluster_groups_cache = cg_result
            _cluster_groups_cache_case_count = _fp
            if stored_aa and redis_ok:
                print(f"✅ Automated analysis warmed and persisted ({len(_ids)} cases, compute=#{compute_id})")
            elif redis_ok or _automated_analysis_mem_cache is not None:
                print(
                    f"✅ Automated analysis warmed in memory/Redis ({len(_ids)} cases, compute=#{compute_id})"
                    + ("" if stored_aa else "; Postgres slim persist failed")
                )
            else:
                print(
                    f"⚠️  Automated analysis computed ({len(_ids)} cases, compute=#{compute_id}) "
                    "but cache persist incomplete"
                )
        except Exception as e:
            print(f"⚠️  Error in automated analysis background compute: {e}")
        finally:
            with _automated_analysis_lock:
                _automated_analysis_computing = False

    threading.Thread(target=_runner, daemon=True, name=f"aa-warmup-{compute_id}").start()
    return True


def _build_automated_analysis_response(
    analysis: Dict[str, Any], source: str, cached: bool, public: bool = True
) -> Dict[str, Any]:
    analysis = _attach_case_text_to_automated_analysis(analysis, public) if isinstance(analysis, dict) else analysis
    return {
        "success": True,
        "analysis": analysis,
        "cached": cached,
        "source": source,
        "_cache_source": source,
    }


# In-process cache for /api/cases to keep local/dev fast even without Redis
_cases_cache = {
    "include_raw_false": None,
    "include_raw_true": None,
}
_cases_cache_case_count = 0

# Log database status on startup and pre-compute clusters
try:
    case_count = get_case_count()
    if db_path:
        print(f"Database active with path: {db_path}")
    else:
        print(f"Database active: PostgreSQL (via DATABASE_URL)")
    print(f"Cases in database: {case_count}")
    if case_count == 0:
        if db_path:
            print(f"⚠️  Warning: Database exists but contains 0 cases. Check if database file is in the correct location.")
        else:
            print(f"⚠️  Warning: PostgreSQL database contains 0 cases. Process PDFs to add cases.")
    else:
        # Pre-compute clusters + automated analysis on startup (background, non-blocking).
        # Load order: Redis → Postgres slim → background recompute only if both empty.
        import threading
        def precompute_clusters_background():
            global _cluster_groups_cache, _cluster_groups_cache_case_count, _tags_cache, _tags_cache_case_count
            global _automated_analysis_mem_cache, _automated_analysis_mem_case_count
            try:
                print("Pre-computing clusters in background...")
                case_count = get_case_count()
                row, _fp, _ids = scoped_corpus()
                cache_key = get_cache_key('cluster-groups', version=_fp)
                cached_result = get_cached(cache_key)
                if cached_result is not None and _payload_is_current(cached_result):
                    _cluster_groups_cache = cached_result
                    _cluster_groups_cache_case_count = _fp
                    print(f"✅ Cluster cache warmed from Redis ({case_count} cases)")
                else:
                    slim_from_db = storage.get_cluster_groups_slim(row)
                    if slim_from_db and len(slim_from_db) > 0 and _payload_is_current(slim_from_db):
                        result = {"success": True, "case_groups": slim_from_db, "cached": True, "source": "startup"}
                        set_cached(cache_key, result, ttl=86400)
                        _cluster_groups_cache = result
                        _cluster_groups_cache_case_count = _fp
                        print(f"✅ Cluster cache warmed from DB slim ({case_count} cases)")
                    elif slim_from_db:
                        print(f"⏭️  Cluster slim for {case_count} cases cites other ids; refusing it")

                # Warm automated-analysis: Redis → Postgres slim → schedule background compute
                aa_key = get_cache_key('automated-analysis', version=_fp)
                aa_cached = get_cached(aa_key)
                need_compute = False
                if aa_cached is not None and _payload_is_current(aa_cached):
                    _automated_analysis_mem_cache = aa_cached
                    _automated_analysis_mem_case_count = _fp
                    print(f"✅ Automated-analysis cache warmed from Redis ({case_count} cases)")
                else:
                    aa_from_db = storage.get_automated_analysis_slim(row)
                    if aa_from_db and _payload_is_current(aa_from_db):
                        aa_result = {
                            "success": True,
                            "analysis": aa_from_db,
                            "cached": True,
                            "source": "startup",
                        }
                        set_cached(aa_key, aa_result, ttl=86400)
                        _automated_analysis_mem_cache = aa_result
                        _automated_analysis_mem_case_count = _fp
                        print(f"✅ Automated-analysis cache warmed from DB slim ({case_count} cases)")
                    else:
                        if aa_from_db:
                            print(f"⏭️  Automated-analysis slim for {case_count} cases cites other ids; refusing it")
                        need_compute = True

                if _cluster_groups_cache is None:
                    need_compute = True

                if need_compute:
                    if not _runtime_cluster_compute_allowed():
                        print(
                            f"⏭️  Startup: no slim/Redis cluster cache for {case_count} cases; "
                            "runtime compute disabled — run scripts/run/precompute_clusters.py"
                        )
                        return
                    # Single compute path also refreshes cluster + AA caches; skip dual case loads
                    _schedule_automated_analysis_warmup(row, reason="startup")
                    return

                # Warm tags when missing (slim load only — never include_raw_data)
                if _tags_cache is None or _tags_cache_case_count != scope_version():
                    cases = join(_load_cases_slim_chunked(), _court_cases())
                    if cases:
                        case_topics = set()
                        severity_indicators = set()
                        platforms_used = set()
                        investigation_types = set()
                        relationships = set()
                        status = set()
                        for c in cases:
                            for t in (c.get('case_topics') or []):
                                if t: case_topics.add(t)
                            for s in (c.get('severity_indicators') or []):
                                if s: severity_indicators.add(s)
                            for p in (c.get('platforms_used') or []):
                                if p: platforms_used.add(p)
                            for inv_t in investigation_types_for_case(c):
                                investigation_types.add(inv_t)
                            if c.get('relationship_to_victim'): relationships.add(c['relationship_to_victim'])
                            if c.get('perpetrator_registered_sex_offender'): status.add('registered_sex_offender')
                        tags_result = {
                            "case_topics": sorted(case_topics), "severity_indicators": sorted(severity_indicators),
                            "platforms_used": sorted(platforms_used), "investigation_types": sorted(investigation_types),
                            "relationships": sorted(relationships), "status": sorted(status)
                        }
                        _tags_cache = tags_result
                        _tags_cache_case_count = scope_version()
                        set_cached(get_cache_key('tags', version=_tags_cache_case_count), tags_result, ttl=86400)
                        del cases
                        gc.collect()
            except Exception as e:
                print(f"⚠️  Error pre-computing clusters: {e}")
        
        if os.environ.get("CASELINKER_NO_WARMUP") != "1":   # tests set this: no background thread output
            cluster_thread = threading.Thread(target=precompute_clusters_background, daemon=True)
            cluster_thread.start()
except Exception as e:
    print(f"⚠️  Database initialization warning: {e}")
    if db_path:
        print(f"   Looking for database at: {db_path}")
        print(f"   Database exists: {db_path.exists()}")
    else:
        print(f"   Using PostgreSQL (check DATABASE_URL environment variable)")


@app.get("/", response_class=HTMLResponse)
async def serve_home():
    """Serve the home page"""
    html_path = Path(__file__).parent.parent / "visualization" / "home.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>CaseLinker</h1><p>Home page not found. Go to <a href='/visualization'>/visualization</a></p>", status_code=404)


@app.get("/api/cases")
@limiter.limit("100/minute")
def get_all_cases(request: Request, include_raw_data: bool = False, scope: CorpusScope = Query("press", description="press | pacer | all")):
    """
    Get all cases from database.
    Uses Redis caching for fast responses (shared across all workers/instances).
    
    Args:
        include_raw_data: If True, include full raw_data (slower, larger payload).
                         Default False for faster initial loads.
        scope: ``press`` gives the press cases as stored, ``pacer`` the court cases, ``all`` the press cases
               filled from their court cases.
    """
    global _cases_cache, _cases_cache_case_count

    if not _has_bulk_corpus_access(request):
        raise HTTPException(status_code=403, detail=_BULK_CASES_FORBIDDEN_DETAIL)
    _log_full_export(request)

    if scope != "press":
        return cases_in_scope(storage, scope, include_raw_data=include_raw_data)
    try:
        # Get current corpus version for cache invalidation
        current_case_count = cases_version()

        # If Redis is available, prefer shared cache (works across workers)
        if REDIS_AVAILABLE:
            cache_key = get_cache_key(
                "cases",
                version=current_case_count,
                include_raw_data=include_raw_data,
            )

            cached_result = get_cached(cache_key)
            if cached_result is not None:
                return cached_result

        # Fallback / additional in-process cache for this worker
        cache_key_local = "include_raw_true" if include_raw_data else "include_raw_false"
        if (
            _cases_cache[cache_key_local] is not None
            and _cases_cache_case_count == current_case_count
        ):
            return _cases_cache[cache_key_local]

        # Cache miss - load from database
        cases = storage.get_all_cases(include_raw_data=include_raw_data)
        result = cases if cases else []

        # Update local in-process cache
        _cases_cache[cache_key_local] = result
        _cases_cache_case_count = current_case_count

        # Store in Redis cache (1 hour TTL) if available
        if REDIS_AVAILABLE:
            try:
                cache_key = get_cache_key(
                    "cases",
                    version=current_case_count,
                    include_raw_data=include_raw_data,
                )
                set_cached(cache_key, result, ttl=3600)
            except Exception:
                # If Redis write fails, it's non-fatal
                pass

        return result
    except Exception as e:
        logger.exception("cases failed: %s", e)
        raise HTTPException(status_code=503, detail="Cases unavailable") from e


@app.get("/api/corpus")
@limiter.limit("100/minute")
def get_corpus(request: Request):
    """
    Full database export for rebuilding a local sqlite file.

    One JSON object. Each present corpus table is an array of row objects keyed
    by column name. Tables this database does not have are omitted. Rows are
    read from this server's database (SQLite, or Postgres when DATABASE_URL is set).
    """
    if not _has_bulk_corpus_access(request):
        raise HTTPException(status_code=403, detail=_CORPUS_FORBIDDEN_DETAIL)
    _log_full_export(request)
    return StreamingResponse(
        iter_corpus_json(storage),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


_SNAPSHOT_ERAS = _REPO_ROOT / "ontology" / "platform_affordance_evidence" / "afh_manifest" / "snapshots.json"


@app.get("/api/snapshots/{era}")
@limiter.limit("10/minute")
def get_frozen_snapshot(request: Request, era: str):
    """
    A frozen full-text corpus snapshot (SQLite) for one research era, for byte-for-byte
    reproduction (``run_all.py --snapshot <era>``). Same access as /api/corpus. Only eras listed
    in afh_manifest/snapshots.json are served, from CASELINKER_SNAPSHOT_DIR/<era>.sqlite; the
    registered sha256 is returned in X-Snapshot-SHA256.
    """
    if not _has_bulk_corpus_access(request):
        raise HTTPException(status_code=403, detail=_CORPUS_FORBIDDEN_DETAIL)
    eras = json.loads(_SNAPSHOT_ERAS.read_text(encoding="utf-8")).get("eras", {})
    if era not in eras:
        raise HTTPException(status_code=404, detail=f"unknown snapshot era {era!r}")
    base = os.environ.get("CASELINKER_SNAPSHOT_DIR", "").strip()
    path = Path(base) / f"{era}.sqlite" if base else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail=f"snapshot {era!r} is not hosted on this server")
    _log_full_export(request)
    return FileResponse(str(path), media_type="application/vnd.sqlite3", filename=f"{era}.sqlite",
                        headers={"Cache-Control": "no-store", "X-Snapshot-SHA256": eras[era]["sha256"]})


@app.get("/api/cases-summaries-chunk")
@limiter.limit("240/minute")
def cases_summaries_chunk(
    request: Request,
    offset: int = Query(0, ge=0),
    limit: int = Query(300, ge=1, le=500),
    scope: Literal["press", "pacer"] = Query("press", description="press | pacer"),
):
    """
    Public paginated case summaries (slim fields, no raw narratives): press releases, or court cases (PACER).
    Lets timelines load the full corpus via many small responses instead of one bulk JSON.
    Bounded concurrency (Phase 1d: 16 parallel chunks were a material RSS contributor).
    """
    acquired = _CASES_SUMMARIES_CHUNK_SEM.acquire(timeout=5.0)
    if not acquired:
        raise HTTPException(status_code=503, detail="Chunk endpoint busy; retry shortly")
    try:
        slice_cases = storage.get_cases_slim_chunk(offset, limit) if scope == "press" else _court_cases()[offset : offset + limit]
        return {
            "offset": offset,
            "limit": limit,
            "count": len(slice_cases),
            "summaries": [_case_summary_slim(c) for c in slice_cases],
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Case summaries unavailable") from exc
    finally:
        _CASES_SUMMARIES_CHUNK_SEM.release()


_SOURCES_STATS_TTL = 3600  # seconds; also versioned by case count, so new cases show at once
_sources_stats_mem: Optional[Dict[str, Any]] = None
_sources_stats_mem_count: Optional[Any] = None
_SOURCE_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_CASE_ID_YEAR_RE = re.compile(r"_((?:19|20)\d{2})_")


def _source_key(source: Any) -> str:
    """Canonical source key: upper case, underscores to spaces, trimmed ('NEWYORK_SP' -> 'NEWYORK SP')."""
    return str(source or "").upper().replace("_", " ").strip() or "UNKNOWN"


def _year_of(date_start: Any) -> Optional[int]:
    if not date_start or not isinstance(date_start, str):
        return None
    m = _SOURCE_YEAR_RE.search(date_start)
    return int(m.group(0)) if m else None


def _build_sources_stats() -> Dict[str, Any]:
    """Per-source counts, year span and per-year counts from one (id, source, date_start) scan."""
    rows = storage.get_source_date_rows() or []
    per: Dict[str, Dict[str, Any]] = {}
    all_years: List[int] = []
    for case_id, source, date_start in rows:
        key = _source_key(source)
        entry = per.setdefault(key, {"count": 0, "min_year": None, "max_year": None, "years_by_id": {}})
        entry["count"] += 1
        year = _year_of(date_start)
        if year is not None:
            all_years.append(year)
            entry["min_year"] = year if entry["min_year"] is None else min(entry["min_year"], year)
            entry["max_year"] = year if entry["max_year"] is None else max(entry["max_year"], year)
        m = _CASE_ID_YEAR_RE.search(str(case_id or ""))
        if m:
            entry["years_by_id"][m.group(1)] = entry["years_by_id"].get(m.group(1), 0) + 1
    return {
        "case_count": len(rows),
        "source_count": len({_source_count_key(key) for key in per}) + bool(_court_cases()),  # federal court filings are one source
        "min_year": min(all_years) if all_years else None,
        "max_year": max(all_years) if all_years else None,
        "sources": per,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


@app.get("/api/sources")
@limiter.limit("120/minute")
def source_cards(request: Request):
    """The cards of the Sources page, from data/sources.toml. /api/sources-stats has the counts for their labels."""
    return JSONResponse({"sources": page_cards()}, headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/sources-stats")
@limiter.limit("120/minute")
def sources_stats(request: Request):
    """
    Public per-source aggregate for the Sources page and external callers: case count,
    first/last year and per-year counts (year parsed from the case id) for every stored
    source key, plus corpus totals. source_count is the number of sources, as in /api/stats: federal court filings
    are one, DOJ archives count under CEOS and DOJ AI CSAM under Project Safe Childhood. A few KB instead of the full summaries stream.
    Cached in memory and Redis, keyed by case count so new ingests invalidate it.
    """
    global _sources_stats_mem, _sources_stats_mem_count
    count = cases_version()
    headers = {"Cache-Control": "public, max-age=300"}
    if _sources_stats_mem is not None and _sources_stats_mem_count == count:
        return JSONResponse(_sources_stats_mem, headers=headers)
    if REDIS_AVAILABLE:
        cached = get_cached(get_cache_key("sources-stats", version=count))
        if isinstance(cached, dict) and cached.get("sources") and "source_count" in cached:
            _sources_stats_mem, _sources_stats_mem_count = cached, count
            return JSONResponse(cached, headers=headers)
    try:
        payload = _build_sources_stats()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"sources stats unavailable: {exc}")
    _sources_stats_mem, _sources_stats_mem_count = payload, count
    if REDIS_AVAILABLE:
        set_cached(get_cache_key("sources-stats", version=count), payload, ttl=_SOURCES_STATS_TTL)
    return JSONResponse(payload, headers=headers)


_MAX_SUMMARY_IDS = 500


@app.post("/api/cases-summaries-by-ids")
@limiter.limit("120/minute")
def cases_summaries_by_ids(request: Request, body: CaseIdsBody):
    """
    Public batched summaries for known case ids (e.g. cluster membership).
    More than 500 ids is a 400, not a shortened answer. Ids that match no case are listed in not_found (#204).
    """
    ids = list(dict.fromkeys(x for x in body.ids if x.strip()))
    if not ids:
        raise HTTPException(status_code=400, detail="Provide at least one case id")
    if len(ids) > _MAX_SUMMARY_IDS:
        raise HTTPException(
            status_code=400,
            detail={"error": "Too many case ids in one request", "sent": len(ids), "limit": _MAX_SUMMARY_IDS},
        )
    try:
        cases = storage.get_cases_by_ids(ids, include_raw_data=False)
        filed = [i for i in ids if i.startswith(COURT_ID_PREFIX)]
        cases += storage.get_document_cases(filed) if filed else []
        found = {c.get("id") for c in cases}
        return {
            "summaries": [_case_summary_slim(c) for c in cases],
            "not_found": [i for i in ids if i not in found],
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Case summaries unavailable") from exc


@app.get("/api/case-count")
@limiter.limit("120/minute")
def get_case_count_endpoint(request: Request):
    """
    Total cases only (single COUNT query). For headers and spinners without downloading /api/cases.
    ``count`` and ``press`` are the press releases, ``pacer`` the court cases, ``linked`` the releases with a court case.

    Redis-cached briefly so repeat reloads do not each hit the database; UIs also use sessionStorage.
    """
    try:
        if REDIS_AVAILABLE:
            cache_key = get_cache_key("case-count-slim")
            cached = get_cached(cache_key)
            if cached is not None:
                if isinstance(cached, dict) and "count" in cached:
                    return cached
                try:
                    return {"count": int(cached)}
                except (TypeError, ValueError):
                    pass
        n = storage.get_case_count()
        out = {**corpus_counts(), "count": n, "press": n}
        if REDIS_AVAILABLE:
            set_cached(get_cache_key("case-count-slim"), out, ttl=60)
        return out
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Case count unavailable") from exc


@app.get("/api/facet-distinct")
@limiter.limit("60/minute")
def get_facet_distinct(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Distinct tag values per facet field (union of all tags on cases), for prune filters.
    The facet tree still partitions by primary bucket per level; filters match if any tag fits.
    """
    try:
        current_case_count = scope_version(scope)
        if REDIS_AVAILABLE:
            cache_key = get_cache_key("facet-distinct", field="all", version=current_case_count)
            cached = get_cached(cache_key)
            if cached is not None and "error" not in cached:
                return cached
        cases = cases_in_scope(storage, scope) or []
        enrich_cases_with_era_period(cases)
        options: Dict[str, Any] = {}
        for field_key, label in DEFAULT_FACET_ORDER:
            options[field_key] = {
                "label": label,
                "values": distinct_field_values(cases, field_key),
            }
        out = {"total_cases": len(cases), "facets": options}
        if REDIS_AVAILABLE:
            set_cached(
                get_cache_key("facet-distinct", field="all", version=current_case_count),
                out,
                ttl=3600,
            )
        return out
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("facet-distinct failed: %s", e)
        raise HTTPException(status_code=503, detail="Facet distinct values unavailable") from e


@app.get("/api/facet-tree")
@limiter.limit("60/minute")
def get_facet_tree(
    request: Request,
    max_depth: Optional[int] = Query(
        None,
        description="Limit facet levels (see DEFAULT_FACET_ORDER in facet_tree). Omit for full tree.",
        ge=1,
        le=32,
    ),
    facet_constraints: Optional[str] = Query(
        None,
        description='JSON object mapping field keys to allowed value lists (any tag on case may match), e.g. {"case_topics":["family"]}',
    ),
    include_facets: Optional[str] = Query(
        None,
        description="Comma-separated facet field keys (subset, order follows DEFAULT). Omit for all dimensions. "
        "Send empty (include_facets=) for no splits — single cohort.",
    ),
    scope: CorpusScope = Query("all", description="all | press | pacer"),
):
    """
    Deterministic facet decision tree over the case store (group-centric cohorts).
    Built in memory from `get_all_cases(include_raw_data=False)` — not stored as a separate file.
    Cached per (case_count, max_depth, constraints, include_facets).
    """
    global _facet_tree_cache_payload, _facet_tree_cache_key

    try:
        current_count = scope_version(scope)
        constraints = _parse_facet_constraints_param(facet_constraints)
        include_list = _parse_include_facets_param(include_facets)
        cache_key = _facet_tree_cache_key_tuple(current_count, max_depth, constraints, include_list)
        tree_ph = _redis_cache_payload_hash(
            {
                "max_depth": max_depth,
                "facet_constraints": facet_constraints if facet_constraints is not None else "__ABSENT__",
                "include_facets": include_facets if include_facets is not None else "__ABSENT__",
            }
        )
        if REDIS_AVAILABLE:
            redis_tree_key = get_cache_key("facet-tree", h=tree_ph, version=current_count)
            redis_cached = get_cached(redis_tree_key)
            if redis_cached is not None and not redis_cached.get("error"):
                _facet_tree_cache_payload = redis_cached
                _facet_tree_cache_key = cache_key
                return redis_cached
        if _facet_tree_cache_payload is not None and _facet_tree_cache_key == cache_key:
            return _facet_tree_cache_payload

        all_cases = cases_in_scope(storage, scope) or []
        enrich_cases_with_era_period(all_cases)
        source_count = len(all_cases)
        cases = filter_cases_by_constraints(all_cases, constraints)
        order = facet_order_subset(DEFAULT_FACET_ORDER, include_list)
        active_constraints = {k: v for k, v in constraints.items() if v}
        root_label = "Matching cases" if active_constraints else None
        root = build_facet_tree(
            cases,
            facet_order=order,
            max_depth=max_depth,
            root_label=root_label,
        )
        payload = {
            "total_cases": len(cases),
            "source_case_count": source_count,
            "node_count": count_nodes(root),
            "tree_max_depth": max_tree_depth(root),
            "max_depth_param": max_depth,
            "facet_levels": len(order),
            "facet_levels_full": len(DEFAULT_FACET_ORDER),
            "facet_order": [{"field": k, "label": lab} for k, lab in order],
            "prune_constraints": constraints,
            "include_facets": include_list,
            "root": root.to_dict(),
        }
        _facet_tree_cache_payload = payload
        _facet_tree_cache_key = cache_key
        if REDIS_AVAILABLE:
            set_cached(
                get_cache_key("facet-tree", h=tree_ph, version=current_count),
                payload,
                ttl=3600,
            )
        return payload
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("facet-tree failed: %s", e)
        raise HTTPException(status_code=503, detail="Facet tree unavailable") from e


COHORT_SMALL_THRESHOLD = 3
COHORT_DEMO_ACCESS_KEY = os.getenv("COHORT_DEMO_ACCESS_KEY", "demo")


class FacetCohortMembersBody(BaseModel):
    facet_path: List[Dict[str, Any]] = Field(default_factory=list)
    facet_constraints: Dict[str, List[str]] = Field(default_factory=dict)
    access_key: Optional[str] = None
    scope: CorpusScope = "all"


def _facet_path_tuples(raw_path: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for step in raw_path:
        if not isinstance(step, dict):
            continue
        fk = step.get("facet") or step.get("field")
        val = step.get("value")
        if fk is not None and val is not None:
            out.append((str(fk), str(val)))
    return out


@app.post("/api/facet-cohort-members")
@limiter.limit("60/minute")
def post_facet_cohort_members(request: Request, body: FacetCohortMembersBody):
    """
    Case IDs for the cohort at a facet-tree node: same prune constraints as the tree,
    then each path step matches if the case has that value among its tags for the field.
    IDs are omitted for
    small cohorts (n < 3) unless access_key matches the demo key.
    """
    try:
        valid_keys = {k for k, _ in DEFAULT_FACET_ORDER}
        unknown = sorted(str(k) for k in (body.facet_constraints or {}) if str(k) not in valid_keys)
        if unknown:
            raise _facet_field_bad_request("Unknown facet_constraints field(s)", unknown)
        current_count = scope_version(body.scope)
        rk = None
        if REDIS_AVAILABLE:
            body_payload = body.model_dump() if hasattr(body, "model_dump") else body.dict()
            ph = _redis_cache_payload_hash(body_payload)
            rk = get_cache_key("facet-cohort", h=ph, version=current_count)
            cached = get_cached(rk)
            if cached is not None and "error" not in cached:
                return cached
        all_cases = cases_in_scope(storage, body.scope) or []
        enrich_cases_with_era_period(all_cases)
        constraints = body.facet_constraints or {}
        cases = filter_cases_by_constraints(all_cases, constraints)
        path_tuples = _facet_path_tuples(body.facet_path)
        members = cohort_members_for_path(cases, path_tuples)
        ids = sorted(
            str(c["id"])
            for c in members
            if c.get("id") is not None and str(c.get("id")).strip() != ""
        )
        count = len(ids)
        key_ok = (body.access_key or "").strip() == COHORT_DEMO_ACCESS_KEY
        if count < COHORT_SMALL_THRESHOLD:
            if not key_ok:
                out = {
                    "count": count,
                    "case_ids": None,
                    "requires_access_key": True,
                    "threshold": COHORT_SMALL_THRESHOLD,
                    "message": (
                        "This cohort has fewer than three cases. Listing IDs is gated "
                        "because small sets raise mosaic and adversarial-use risk. "
                        "Enter the demo access key to reveal case IDs for use elsewhere "
                        "in the system (for example case visualization)."
                    ),
                }
                if REDIS_AVAILABLE and rk:
                    set_cached(rk, out, ttl=3600)
                return out
        out = {
            "count": count,
            "case_ids": ids,
            "requires_access_key": False,
            "threshold": COHORT_SMALL_THRESHOLD,
        }
        if REDIS_AVAILABLE and rk:
            set_cached(rk, out, ttl=3600)
        return out
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("facet-cohort-members failed: %s", e)
        return {"error": str(e), "count": 0, "case_ids": None, "requires_access_key": False}


class CohortSparqlBody(BaseModel):
    case_ids: List[str] = Field(default_factory=list, max_length=12000)
    label: Optional[str] = Field(default=None, max_length=120)


@app.post("/api/cohort-sparql")
@limiter.limit("60/minute")
def post_cohort_sparql(request: Request, body: CohortSparqlBody):
    """
    One-row-per-case SPARQL over the named graphs for these case ids.

    Does not look up membership. Callers that already hold cohort ids (the
    Search dialog, after the small-cohort gate) pass them here. Invalid ids
    are dropped. At most 400 graphs are written into VALUES.
    """
    built = build_cohort_case_query(body.case_ids, label=body.label)
    if built["included"] == 0:
        raise HTTPException(status_code=400, detail="No valid case ids.")
    return built


# Technology revolver: platforms_used + technology-signal buckets in extracted_features
_TECHNOLOGY_REVOLVER_SNIPPET_VER = 12
_technology_revolver_cache = None
_technology_revolver_cache_case_count = None
_technology_revolver_cache_snippet_ver = None


def _is_generic_platform_tag(label: object) -> bool:
    """online, internet, social media, chat: extracted tags, not named platforms."""
    kinds = _REPO_ROOT / "src" / "processing" / "pattern"
    from caselinker.processing.pattern.platform_kinds import is_generic_platform_tag
    return is_generic_platform_tag(label)


@app.get("/api/tags")
@limiter.limit("60/minute")
def get_unique_tags(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Get unique tags/topics from all cases for populating selectors.
    Uses in-memory -> Redis -> DB. Tags rarely change when cases are static.
    """
    global _tags_cache, _tags_cache_case_count

    try:
        current_case_count = scope_version(scope)

        # 1. In-memory cache
        if _tags_cache is not None and _tags_cache_case_count == current_case_count:
            out = {k: _tags_cache[k] for k in ("case_topics", "severity_indicators", "platforms_used", "investigation_types", "relationships", "status")}
            out["cached"] = True
            return out

        # 2. Redis cache
        cache_key = get_cache_key('tags', version=current_case_count)
        cached = get_cached(cache_key)
        if cached is not None:
            _tags_cache = cached
            _tags_cache_case_count = current_case_count
            out = {k: cached[k] for k in ("case_topics", "severity_indicators", "platforms_used", "investigation_types", "relationships", "status")}
            out["cached"] = True
            return out

        # 3. Compute from cases
        cases = cases_in_scope(storage, scope)
        
        # Extract unique values
        case_topics = set()
        severity_indicators = set()
        platforms_used = set()
        investigation_types = set()
        relationships = set()
        status = set()
        
        for case in cases:
            # Case Topics
            topics = case.get('case_topics', [])
            if isinstance(topics, list):
                case_topics.update(t for t in topics if t)
            
            # Severity Indicators
            severity = case.get('severity_indicators', [])
            if isinstance(severity, list):
                severity_indicators.update(s for s in severity if s)
            
            # Platforms
            platforms = case.get('platforms_used', [])
            if isinstance(platforms, list):
                platforms_used.update(p for p in platforms if p)
            
            # Investigation Type
            for inv_type in investigation_types_for_case(case):
                investigation_types.add(inv_type)
            
            # Relationship
            rel = case.get('relationship_to_victim')
            if rel:
                relationships.add(rel)
            
            # Registered Sex Offender
            if case.get('perpetrator_registered_sex_offender'):
                status.add('registered_sex_offender')
        
        result = {
            "case_topics": sorted(list(case_topics)),
            "severity_indicators": sorted(list(severity_indicators)),
            "platforms_used": sorted(list(platforms_used)),
            "investigation_types": sorted(list(investigation_types)),
            "relationships": sorted(list(relationships)),
            "status": sorted(list(status))
        }
        _tags_cache = result
        _tags_cache_case_count = current_case_count
        set_cached(cache_key, result, ttl=86400)

        out = {k: result[k] for k in ("case_topics", "severity_indicators", "platforms_used", "investigation_types", "relationships", "status")}
        out["cached"] = False
        return out
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("tags failed: %s", e)
        raise HTTPException(status_code=503, detail="Tags unavailable") from e


@app.get("/api/cases/{case_id}")
def get_case(request: Request, case_id: str):
    """Get a specific case by ID (20 requests per IP per day UTC; see _enforce_case_id_daily_limit)."""
    _enforce_case_id_daily_limit(request)
    case = storage.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    # Derived at read time from source + text, before the text is stripped; never stored (#29).
    case.update(derive_jurisdiction(case))
    # Public callers can still fetch a case, but never raw narrative payloads.
    if not _has_bulk_corpus_access(request):
        case = _sanitize_case_for_public(case)
    return case


_ASSERTION_FIELDS = ("age", "sentence", "investigation_type", "cybertip_reporter", "date", "prior_history",
                      "legal_context", "investigative_steps", "supervised_release")
_REVIEW_STATUSES = ("needs_review", "disagreement", "partial")


@app.get("/api/cases/{case_id}/assertions")
def get_case_assertions(request: Request, case_id: str, field: Optional[str] = None):
    """
    Per-method field assertions (method, version, family, role, span) and the latest
    resolutions for one case. Same daily limit as GET /api/cases/{case_id}; public
    callers get offsets but not the narrative excerpts (span_text, LLM quotes).
    Person names (``entity``) never leave localhost, trusted keys included.
    """
    _enforce_case_id_daily_limit(request)
    field = (field or "").strip() or None
    if field and field not in _ASSERTION_FIELDS:
        raise HTTPException(status_code=400, detail=f"field must be one of {list(_ASSERTION_FIELDS)}")
    out = storage.get_case_assertions(case_id, field=field)
    if not out["assertions"] and not out["resolutions"] and storage.get_case(case_id) is None:
        raise HTTPException(status_code=404, detail="Case not found")
    if not _has_bulk_corpus_access(request):
        for a in out["assertions"]:
            a.pop("span_text", None)
            (a.get("extras") or {}).pop("quote", None)
    if not _is_local_request(request):
        _strip_person_names(out)
    return out


def _spans_for_transition_excerpt(case: Dict[str, Any], text: str):
    """Person offsets for a transition excerpt. Empty stored spans still get a fresh read."""
    extracted = case.get("extracted_features") if isinstance(case.get("extracted_features"), dict) else {}
    stored = extracted.get("person_spans") if isinstance(extracted, dict) else None
    if isinstance(stored, list) and stored:
        return stored
    return people_mask.person_spans(text)


def _platform_transition_case(case: Dict[str, Any]) -> Dict[str, Any]:
    from caselinker.processing.pattern.pattern_processing import public_platform_transitions

    text = _extract_case_text_value(case)
    return public_platform_transitions(
        str(case.get("id") or ""),
        text,
        case.get("platforms_used"),
        _spans_for_transition_excerpt(case, text),
    )


@app.get("/api/cases/{case_id}/platform-transitions")
@limiter.limit("60/minute")
def get_platform_transitions(request: Request, case_id: str):
    """Stated platform moves in one release.

    Computed from case text at read time, so stored rows do not need a backfill.
    platforms_used in the response is the stored alphabetical set. platform_events
    is first-mention order and is not a pathway. Co-occurrence is not a transition.
    Excerpts are people-masked for every caller.
    """
    case = storage.get_case(case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    return _platform_transition_case(case)


@app.post("/api/platform-transitions")
@limiter.limit("30/minute")
def post_platform_transitions(request: Request, body: PlatformTransitionsBody):
    """Stated platform moves for a cohort. Co-occurrence does not become an edge.

    Cap 500 case ids. Computed from case text. Excerpts are people-masked.
    """
    ids = []
    seen = set()
    for cid in body.case_ids:
        cid = (cid or "").strip()
        if cid and cid not in seen:
            seen.add(cid)
            ids.append(cid)
    if not ids:
        raise HTTPException(status_code=400, detail="Provide at least one case_id")
    from caselinker.processing.pattern.pattern_processing import public_platform_transition_cohort

    found = storage.get_cases_by_ids(ids, include_raw_data=True)
    by_id = {c.get("id"): c for c in found if isinstance(c, dict)}
    cases = []
    for cid in ids:
        case = by_id.get(cid)
        if not case:
            continue
        text = _extract_case_text_value(case)
        cases.append({
            "id": cid,
            "case_text": text,
            "platforms_used": case.get("platforms_used"),
            "spans": _spans_for_transition_excerpt(case, text),
        })
    out = public_platform_transition_cohort(cases)
    out["n_requested"] = len(ids)
    out["missing"] = [cid for cid in ids if cid not in by_id]
    return out


@app.get("/api/assertions/disagreements")
@limiter.limit("60/minute")
def get_field_disagreements(
    request: Request,
    field: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
):
    """Cases whose latest 3.0 resolution is needs_review, disagreement, or partial (no person names off localhost)."""
    field = (field or "").strip() or None
    status = (status or "").strip() or None
    if field and field not in _ASSERTION_FIELDS:
        raise HTTPException(status_code=400, detail=f"field must be one of {list(_ASSERTION_FIELDS)}")
    if status and status not in _REVIEW_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {list(_REVIEW_STATUSES)}")
    out = storage.get_field_disagreements(
        field=field, status=status, limit=min(max(limit, 1), 500), offset=max(offset, 0)
    )
    if not _is_local_request(request):
        _strip_person_names(out)
    return out


@app.get("/api/stats")
@limiter.limit("60/minute")
def get_stats(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Get statistics about cases. ``scope`` is ``all`` (press releases and court cases, a release and its court case as one),
    ``press`` or ``pacer``. ``corpus`` says how many of each are stored.
    Uses Redis caching for fast responses.
    """
    try:
        # Get current case count for cache versioning
        current_case_count = scope_version(scope)
        
        # Build cache key
        cache_key = get_cache_key(
            'stats',
            version=current_case_count,
            taxonomy=_STATS_TAXONOMY_VER,
            scope=scope,
        )
        
        # Try Redis cache first
        cached_result = get_cached(cache_key)
        if cached_result is not None:
            return cached_result
        
        # Cache miss - compute stats (no raw_data needed - faster)
        try:
            press = cases_in_scope(storage, "press") if scope != "pacer" else []
            court = _court_cases() if scope != "press" else []
            cases = join(press, court)
        except HTTPException:
            raise
        except Exception as e:
            logger.exception("stats database read failed: %s", e)
            raise HTTPException(status_code=503, detail="Stats unavailable") from e
        
        if not cases:
            result = {
                "total_cases": 0,
                "sources": [],
                "source_count": 0,
                "unique_features": 0,
                "unique_organizations": 0,
                "date_range": {"start": None, "end": None}
            }
            set_cached(cache_key, result, ttl=3600)
            return result
        
        # Get unique sources
        sources = set()
        for case in cases:
            source = case.get('source') or case.get('raw_data', {}).get('source')
            if source:
                sources.add(source)
        
        # Extracted features: every value read from the case text and stored (run/feature_count.py).
        from feature_count import EXCLUDED_ROLES, count_extracted_features
        # A court case's values come from other documents than its release's, so the two are added up.
        total_features = storage.count_document_values() if scope != "press" else 0
        if press:
            total_features += count_extracted_features(press, storage.count_assertion_feature_values(EXCLUDED_ROLES))

        # Calculate unique organizations (already normalized at ingestion time)
        def parse_field(field):
            """Parse JSON string fields or return list/array as-is"""
            if isinstance(field, str):
                try:
                    return json.loads(field)
                except:
                    return []
            return field if field else []
        
        agency_labels: List[str] = []
        for case in cases:
            agencies = parse_field(case.get('agencies_involved', []))
            if isinstance(agencies, list):
                for org in agencies:
                    if org and isinstance(org, str) and org.strip():
                        agency_labels.append(org.strip())
            

        # Prefer publication starts for corpus bounds. Year-only rows historically
        # stored end=YYYY-12-31 (#23); ignore those synthetic Dec 31 ends so
        # get_corpus_stats does not advertise a future cutoff.
        pub_starts: list[str] = []
        pub_ends: list[str] = []
        for c in cases:
            dr = c.get("date_range") if isinstance(c.get("date_range"), dict) else {}
            start = c.get("date_start") or (dr.get("start") if dr else None)
            end = c.get("date_end") if c.get("date_end") is not None else (dr.get("end") if dr else None)
            if start:
                pub_starts.append(str(start))
            if end:
                end_s = str(end)
                start_s = str(start) if start else ""
                year_bucket = (
                    len(start_s) >= 10
                    and start_s.endswith("-01-01")
                    and end_s == f"{start_s[:4]}-12-31"
                )
                if not year_bucket:
                    pub_ends.append(end_s)
        corpus_end = max(pub_ends) if pub_ends else (max(pub_starts) if pub_starts else None)
        result = {
            "total_cases": len(cases),
            "sources": list(sources),
            # Federal court filings are one source, also when every court case is counted as part of its release.
            "source_count": len({_source_count_key(s) for s in sources} | ({"PACER"} if court else set())),
            "unique_features": total_features,
            "unique_organizations": len(distinct_named_agencies(agency_labels)),
            "date_range": {
                "start": min(pub_starts) if pub_starts else None,
                "end": corpus_end,
            },
            "scope": scope,
            "corpus": corpus_counts(),
        }
        
        # Store in Redis cache (1 hour TTL)
        set_cached(cache_key, result, ttl=3600)
        
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("stats failed: %s", e)
        raise HTTPException(status_code=503, detail="Stats unavailable") from e


@app.post("/api/tag-threader")
@limiter.limit("60/minute")
def get_tag_threader(request: Request, selected_tags: List[Dict[str, str]], scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Query cases matching selected tags and create threaded tag links.
    
    Args:
        selected_tags: List of dictionaries with 'tag' and 'category' keys
            Example: [{"tag": "production", "category": "case_topics"}]
    
    Returns:
        Dictionary with intersection cases and tag results
    """
    current_count = scope_version(scope)
    if REDIS_AVAILABLE:
        tags_keyed = sorted(
            selected_tags or [],
            key=lambda d: (
                str((d or {}).get("tag", "")),
                str((d or {}).get("category", "")),
            ),
        )
        ph = _redis_cache_payload_hash(tags_keyed)
        rk = get_cache_key("tag-threader", h=ph, version=current_count)
        cached = get_cached(rk)
        if cached is not None:
            return cached
    cases = cases_in_scope(storage, scope, include_raw_data=True)
    result = tag_threader(cases, selected_tags)
    if REDIS_AVAILABLE:
        set_cached(rk, result, ttl=3600)
    return result


@app.post("/api/return-tagged-cases")
@limiter.limit("60/minute")
def get_tagged_cases(request: Request, selected_tags: List[Dict[str, str]], scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Return all cases matching the selected tags.
    
    Args:
        selected_tags: List of dictionaries with 'tag' and 'category' keys
            Example: [{"tag": "production", "category": "case_topics"}]
    
    Returns:
        List of case dictionaries matching ALL selected tags
    """
    current_count = scope_version(scope)
    if REDIS_AVAILABLE:
        tags_keyed = sorted(
            selected_tags or [],
            key=lambda d: (
                str((d or {}).get("tag", "")),
                str((d or {}).get("category", "")),
            ),
        )
        ph = _redis_cache_payload_hash(tags_keyed)
        rk = get_cache_key("return-tagged", h=ph, version=current_count)
        cached = get_cached(rk)
        if cached is not None:
            return _sanitize_tagged_cases_response(request, cached)
    cases = cases_in_scope(storage, scope, include_raw_data=True)
    matching_cases = return_tagged_cases(cases, selected_tags)
    out = {"cases": matching_cases}
    if REDIS_AVAILABLE:
        set_cached(rk, out, ttl=3600)
    return _sanitize_tagged_cases_response(request, out)


_CASE_IDS_FILTER_KEYS = (
    "organization",
    "relationship",
    "prosecution_status",
    "age_range",
    "severity_indicator",
    "platform",
    "year",
    "investigation_type",
)


def _parse_age_range_bounds(age_range: str) -> tuple[int, int]:
    """Parse ``min-max`` age_range; raises ValueError when invalid."""
    parts = age_range.strip().split("-")
    if len(parts) != 2:
        raise ValueError("age_range must look like '25-29'")
    age_min, age_max = int(parts[0]), int(parts[1])
    if age_min > age_max:
        raise ValueError("age_range min must be <= max")
    return age_min, age_max


def _filter_key(value: Any) -> str:
    """Form in which filter values are compared: capitals are ignored and `_` counts as a space."""
    return " ".join(str(value).replace("_", " ").split()).casefold()


def _closest_stored_values(wanted: str, stored: Dict[str, str]) -> List[str]:
    """Up to three stored values that look like `wanted`. `stored` maps _filter_key to the value."""
    return [stored[key] for key in difflib.get_close_matches(wanted, stored, n=3)]


@app.get("/api/case-ids-by-filter")
@limiter.limit("100/minute")
def get_case_ids_by_filter(
    request: Request,
    organization: str = None,
    relationship: str = None,
    prosecution_status: str = None,
    age_range: str = None,
    severity_indicator: str = None,
    platform: str = None,
    year: str = None,
    investigation_type: str = None,
    scope: CorpusScope = Query("all", description="all | press | pacer"),
):
    """
    Get case IDs filtered by various criteria.
    Returns just the case IDs that match the filter.

    Requires at least one recognized filter. Empty / unknown-only queries no longer
    dump the full corpus (#27).

    Text filters ignore capitals and treat `_` as a space. A value that no case has is a
    400 that names the closest stored values (#207). A year or age range with no cases is 0.
    """
    try:
        organization = (organization or "").strip() or None
        relationship = (relationship or "").strip() or None
        prosecution_status = (prosecution_status or "").strip() or None
        age_range = (age_range or "").strip() or None
        severity_indicator = (severity_indicator or "").strip() or None
        platform = (platform or "").strip() or None
        year = (year or "").strip() or None
        investigation_type = (investigation_type or "").strip() or None

        applied = {
            "organization": organization,
            "relationship": relationship,
            "prosecution_status": prosecution_status,
            "age_range": age_range,
            "severity_indicator": severity_indicator,
            "platform": platform,
            "year": year,
            "investigation_type": investigation_type,
        }
        if not any(applied.values()):
            unknown = [
                k for k in request.query_params.keys()
                if k not in _CASE_IDS_FILTER_KEYS and k not in ("token",)
            ]
            detail = {
                "error": "Provide at least one filter",
                "allowed": list(_CASE_IDS_FILTER_KEYS),
                "hint": "Use POST /api/return-tagged-cases or MCP filter_cases_by_tags for topic/platform intersections.",
            }
            if unknown:
                detail["ignored_unknown_keys"] = unknown
            raise HTTPException(status_code=400, detail=detail)

        if age_range:
            try:
                age_min, age_max = _parse_age_range_bounds(age_range)
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": f"Invalid age_range: {exc}",
                        "age_range": age_range,
                        "hint": "Use min-max integers, e.g. '25-29'.",
                    },
                ) from exc
        else:
            age_min = age_max = None

        current_count = scope_version(scope)
        rk = None
        if REDIS_AVAILABLE:
            ph = _redis_cache_payload_hash(applied)
            rk = get_cache_key("case-ids-filter-v2", h=ph, version=current_count)
            cached = get_cached(rk)
            if cached is not None and "error" not in cached:
                return cached
        cases = cases_in_scope(storage, scope)
        
        import json
        def parse_field(field):
            if isinstance(field, str):
                try:
                    return json.loads(field)
                except Exception:
                    return []
            return field if field else []
        
        filtered_cases = cases
        
        def prosecution_stage(case):
            """Mirror the stats aggregation so bar counts and filtered case IDs stay in sync."""
            prosecution = case.get("prosecution_outcome")
            if isinstance(prosecution, dict):
                # A charges-only record has no stage. Do not call it prosecuted.
                return prosecution.get("booking_status") or prosecution.get("status")
            return prosecution

        text_filters = {
            "organization": (organization, lambda c: _agencies_involved_for_case(c, parse_field)),
            "relationship": (relationship, lambda c: [c.get("relationship_to_victim")]),
            "prosecution_status": (prosecution_status, lambda c: [prosecution_stage(c)]),
            "severity_indicator": (severity_indicator, lambda c: parse_field(c.get("severity_indicators", []))),
            "platform": (platform, lambda c: parse_field(c.get("platforms_used", []))),
            "investigation_type": (investigation_type, investigation_types_for_case),
        }
        unknown: Dict[str, str] = {}
        suggestions: Dict[str, List[str]] = {}
        for field, (value, values_of) in text_filters.items():
            if not value:
                continue
            wanted = _filter_key(value)
            stored: Dict[str, str] = {}
            matching = set()
            for c in cases:
                for v in values_of(c):
                    if not v:
                        continue
                    key = _filter_key(v)
                    stored.setdefault(key, str(v))
                    if key == wanted:
                        matching.add(c.get("id"))
            if not matching and cases:
                unknown[field] = value
                suggestions[field] = _closest_stored_values(wanted, stored)
            filtered_cases = [c for c in filtered_cases if c.get("id") in matching]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "No case has this value: " + ", ".join(f"{k}={v}" for k, v in unknown.items()),
                    "unknown": unknown,
                    "suggestions": suggestions,
                    "hint": "GET /api/facet-distinct lists the stored platforms, severities, agencies and investigation types.",
                },
            )

        # Filter by age range (e.g., "25-29")
        # Match bubble chart logic: only count ages between 18-99
        if age_range is not None and age_min is not None and age_max is not None:
            filtered_cases = [
                c for c in filtered_cases
                if c.get('perpetrator_age') and (
                    (isinstance(c.get('perpetrator_age'), list) and
                     any(age_min <= age <= age_max for age in c.get('perpetrator_age') 
                         if isinstance(age, (int, float)) and 18 <= age <= 99)) or
                    (isinstance(c.get('perpetrator_age'), (int, float)) and 
                     18 <= c.get('perpetrator_age') <= 99 and
                     age_min <= c.get('perpetrator_age') <= age_max)
                )
            ]
        
        # Filter by year
        if year:
            filtered_cases = [
                c for c in filtered_cases
                if (c.get('date_start') and str(c.get('date_start'))[:4] == year) or
                   (isinstance(c.get('date_range'), dict) and 
                    c.get('date_range').get('start') and 
                    str(c.get('date_range').get('start'))[:4] == year)
            ]
        
        case_ids = [c.get('id') for c in filtered_cases if c.get('id')]
        
        out = {
            "case_ids": case_ids,
            "count": len(case_ids),
            "filter": applied,
            "applied_filters": {k: v for k, v in applied.items() if v},
        }
        if REDIS_AVAILABLE and rk:
            set_cached(rk, out, ttl=3600)
        return out
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("case-ids-by-filter failed: %s", e)
        raise HTTPException(status_code=503, detail="Filtered case IDs unavailable") from e


def _clear_in_memory_caches() -> None:
    """Reset all in-process cached API answers and corpus version trackers."""
    global _case_count_cache, _case_count_cache_time
    global _case_updated_cache, _case_updated_cache_time
    global _corpus_ids_cache, _corpus_fp_cache, _corpus_fp_time
    global _court_cache
    global _tags_cache, _tags_cache_case_count
    global _cases_cache, _cases_cache_case_count
    global _facet_tree_cache_payload, _facet_tree_cache_key
    global _sources_stats_mem, _sources_stats_mem_count
    global _cluster_groups_cache, _cluster_groups_cache_case_count
    global _automated_analysis_mem_cache, _automated_analysis_mem_case_count
    global _technology_revolver_cache, _technology_revolver_cache_case_count, _technology_revolver_cache_snippet_ver
    global _wording
    global _ontology_feature_rows_mem, _ontology_feature_rows_count

    _case_count_cache = None
    _case_count_cache_time = 0.0
    _case_updated_cache = None
    _case_updated_cache_time = 0.0
    _corpus_ids_cache = None
    _corpus_fp_cache = None
    _corpus_fp_time = 0.0
    _court_cache = (0.0, [], "")
    _tags_cache = None
    _tags_cache_case_count = None
    _cases_cache = {"include_raw_false": None, "include_raw_true": None}
    _cases_cache_case_count = None
    _facet_tree_cache_payload = None
    _facet_tree_cache_key = None
    _sources_stats_mem = None
    _sources_stats_mem_count = None
    _cluster_groups_cache = None
    _cluster_groups_cache_case_count = None
    _automated_analysis_mem_cache = None
    _automated_analysis_mem_case_count = None
    _technology_revolver_cache = None
    _technology_revolver_cache_case_count = None
    _technology_revolver_cache_snippet_ver = None
    with _wording_lock:
        _wording = (None, {})
    _ontology_feature_rows_mem = None
    _ontology_feature_rows_count = None


@app.post("/api/cache/clear")
@limiter.limit("10/hour")  # Rate limit to prevent abuse
def clear_cache(request: Request):
    """
    Clear all cached data (useful when code changes or cases are updated in place).
    Requires authentication token or environment variable for security.
    """
    try:
        expected_token = os.getenv('CACHE_CLEAR_TOKEN')
        if not expected_token:
            raise HTTPException(
                status_code=403,
                detail="Cache clear is disabled (CACHE_CLEAR_TOKEN not configured).",
            )
        token = request.query_params.get('token')
        if not token or token != expected_token:
            raise HTTPException(
                status_code=403,
                detail="Unauthorized. Provide ?token=YOUR_TOKEN.",
            )

        _clear_in_memory_caches()
        if REDIS_AVAILABLE:
            cleared = clear_all_cache()
            return {
                "success": True,
                "message": f"Cleared {cleared} Redis cache entries and in-memory caches",
                "cache_type": "Redis+Memory"
            }
        else:
            return {
                "success": True,
                "message": "Cleared in-memory caches (no Redis cache configured)",
                "cache_type": "Memory"
            }
    except HTTPException:
        raise
    except Exception as e:
        return {"error": str(e)}

@app.get("/api/stats-detailed")
@limiter.limit("60/minute")
def get_detailed_stats(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Get detailed statistics for visualization charts.
    Returns feature coverage, platform trends, organization involvement, etc.
    Uses Redis caching for fast responses.
    """
    try:
        # Get current case count for cache versioning
        current_case_count = scope_version(scope)
        
        # Build cache key
        cache_key = get_cache_key('stats-detailed', version=current_case_count)
        
        # Try Redis cache first
        cached_result = get_cached(cache_key)
        if cached_result is not None:
            return cached_result
        
        # Cache miss - compute stats
        cases = cases_in_scope(storage, scope)
        total_cases = len(cases)
        
        if total_cases == 0:
            empty_result = {
                "feature_coverage": {},
                "platform_trends": {},
                "generic_tag_trends": {},
                "top_organizations": [],
                "agency_frequency": {},
                "relationship_distribution": [],
                "prosecution_distribution": [],
                "perpetrator_age_data": [],
                "severity_indicators_top": [],
                "investigation_type_distribution": [],
                "total_cases": 0
            }
            set_cached(cache_key, empty_result, ttl=3600)
            return empty_result
        
        # 1. Feature Extraction Coverage
        feature_coverage = {}
        
        # Parse JSON fields safely
        import json
        def parse_field(field):
            if isinstance(field, str):
                try:
                    return json.loads(field)
                except:
                    return []
            return field if field else []
        
        # Calculate coverage for each feature type
        severity_count = sum(1 for c in cases if parse_field(c.get('severity_indicators', [])))
        prosecution_count = sum(1 for c in cases if c.get('prosecution_outcome'))
        from corpus_cache import is_stated
        relationship_count = sum(1 for c in cases if is_stated(c.get('relationship_to_victim')))
        platforms_count = sum(1 for c in cases if parse_field(c.get('platforms_used', [])))
        investigation_count = sum(1 for c in cases if is_stated(c.get('investigation_type')))
        victim_count = sum(1 for c in cases if c.get('victim_count') is not None)
        perp_age_count = sum(1 for c in cases if c.get('perpetrator_age') is not None)
        perp_registry_count = sum(1 for c in cases if c.get('perpetrator_registered_sex_offender') is True)
        evidence_count = sum(1 for c in cases if c.get('evidence_volume') and isinstance(c.get('evidence_volume'), dict) and any(c.get('evidence_volume', {}).values()))
        agencies_count = sum(1 for c in cases if parse_field(c.get('agencies_involved', [])))
        date_count = sum(1 for c in cases if c.get('date_start') or c.get('date_range'))
        # Severity phrases: dangerous, stated, told, continue, attacked, out_of_control
        severity_phrases_count = sum(1 for c in cases if parse_field(c.get('severity_phrases', [])))
        locations_count = sum(1 for c in cases if parse_field(c.get('locations', [])))
        
        feature_coverage = {
            "Severity Indicators": (severity_count / total_cases * 100) if total_cases > 0 else 0,
            "Severity Phrases": (severity_phrases_count / total_cases * 100) if total_cases > 0 else 0,
            "Prosecution": (prosecution_count / total_cases * 100) if total_cases > 0 else 0,
            "Relationship to Victim": (relationship_count / total_cases * 100) if total_cases > 0 else 0,
            "Platforms Used": (platforms_count / total_cases * 100) if total_cases > 0 else 0,
            "Investigation Type": (investigation_count / total_cases * 100) if total_cases > 0 else 0,
            "Victim Count": (victim_count / total_cases * 100) if total_cases > 0 else 0,
            "Perpetrator Age": (perp_age_count / total_cases * 100) if total_cases > 0 else 0,
            "Registry Status": (perp_registry_count / total_cases * 100) if total_cases > 0 else 0,
            "Evidence": (evidence_count / total_cases * 100) if total_cases > 0 else 0,
            "Agencies Involved": (agencies_count / total_cases * 100) if total_cases > 0 else 0,
            "Date Range": (date_count / total_cases * 100) if total_cases > 0 else 0,
            "Locations": (locations_count / total_cases * 100) if total_cases > 0 else 0
        }
        
        # 2. Platform Usage Over Time
        from collections import defaultdict, Counter
        import json
        platform_by_year = defaultdict(lambda: defaultdict(int))
        generic_by_year = defaultdict(lambda: defaultdict(int))
        
        for case in cases:
            year = None
            date_start = case.get('date_start') or (case.get('date_range', {}) if isinstance(case.get('date_range'), dict) else {}).get('start')
            if date_start:
                try:
                    year = str(date_start)[:4]
                except:
                    pass
            
            if not year:
                # Try to extract from raw_data
                raw_data = case.get('raw_data', {})
                if isinstance(raw_data, dict):
                    month_year = raw_data.get('month_year', '')
                    if month_year:
                        # Handle formats like "September 2025" or just "2025"
                        if ' ' in month_year:
                            year_match = month_year.split()[-1]
                        elif month_year.isdigit() and len(month_year) == 4:
                            # month_year is just a year like "2022" or "2023"
                            year_match = month_year
                        else:
                            year_match = None
                        if year_match and year_match.isdigit():
                            year = year_match
            
            if year and year.isdigit():
                platforms = parse_field(case.get('platforms_used', []))
                for platform in platforms:
                    if _is_generic_platform_tag(platform):
                        generic_by_year[year][platform] += 1
                    else:
                        platform_by_year[year][platform] += 1
        
        # Top 7 named platforms. Generic tags are a separate series.
        all_platforms = Counter()
        for year_data in platform_by_year.values():
            all_platforms.update(year_data)
        top_platforms = [p[0] for p in all_platforms.most_common(7)]
        all_generic = Counter()
        for year_data in generic_by_year.values():
            all_generic.update(year_data)
        top_generic = [p[0] for p in all_generic.most_common()]
        
        platform_trends = {
            "years": sorted(platform_by_year.keys()),
            "platforms": top_platforms,
            "data": {}
        }
        generic_tag_trends = {
            "years": sorted(generic_by_year.keys()),
            "tags": top_generic,
            "data": {}
        }
        
        for year in platform_trends["years"]:
            platform_trends["data"][year] = {platform: platform_by_year[year][platform] for platform in top_platforms}
        for year in generic_tag_trends["years"]:
            generic_tag_trends["data"][year] = {tag: generic_by_year[year][tag] for tag in top_generic}
        
        # 3. Top Organizations (stored agencies_involved; normalized at ingest only)
        org_counter = Counter()
        for case in cases:
            for org in _agencies_involved_for_case(case, parse_field):
                org_counter[org] += 1

        top_organizations = [{"name": name, "count": count} for name, count in org_counter.most_common(15)]
        
        # 4. Agency Frequency Distribution
        # Count how many organizations appear in exactly N cases
        org_frequency = Counter(org_counter.values())
        agency_frequency = {
            "cases_per_org": sorted(org_frequency.keys()),
            "num_organizations": [org_frequency[k] for k in sorted(org_frequency.keys())]
        }
        
        # 5. Relationship to Victim Distribution
        relationship_counter = Counter()
        for case in cases:
            rel = case.get('relationship_to_victim')
            if rel:
                relationship_counter[rel] += 1
        relationship_distribution = [{"name": name, "count": count} for name, count in relationship_counter.most_common()]
        
        # 6. Prosecution Distribution
        prosecution_counter = Counter()
        for case in cases:
            prosecution = case.get('prosecution_outcome')
            if prosecution:
                if isinstance(prosecution, dict):
                    status = prosecution.get('booking_status') or prosecution.get('status') or None
                else:
                    status = str(prosecution)
                if status:
                    prosecution_counter[status] += 1
        prosecution_distribution = [{"name": name, "count": count} for name, count in prosecution_counter.most_common()]
        
        # 7. Perpetrator Age Data (for bubble chart)
        # Count unique cases per age bin (not individual age occurrences)
        # This matches the filter behavior so bubble counts match filter results
        age_bins = defaultdict(set)  # Use set to track unique case IDs
        for case in cases:
            case_id = case.get('id')
            ages = case.get('perpetrator_age')
            if ages and case_id:
                case_ages = []
                if isinstance(ages, list):
                    case_ages = [int(a) for a in ages if isinstance(a, (int, float)) and 18 <= a <= 99]
                elif isinstance(ages, (int, float)) and 18 <= ages <= 99:
                    case_ages = [int(ages)]
                
                # Add case to each age bin it belongs to
                for age in case_ages:
                    bin_key = _perpetrator_age_bin_label(age)
                    age_bins[bin_key].add(case_id)
        
        # Convert sets to counts
        perpetrator_age_data = [
            {"age": age, "count": len(case_ids)} 
            for age, case_ids in sorted(age_bins.items(), key=lambda x: int(x[0].split('-')[0]))
        ]
        
        # 8. Severity Indicators (most common)
        severity_counter = Counter()
        for case in cases:
            severities = parse_field(case.get('severity_indicators', []))
            for sev in severities:
                severity_counter[sev] += 1
        severity_indicators_top = [{"name": name.replace('_', ' ').title(), "count": count} for name, count in severity_counter.most_common(10)]
        
        # 9. Investigation Type Distribution
        investigation_counter = Counter()
        for case in cases:
            for inv_type in investigation_types_for_case(case):
                investigation_counter[inv_type] += 1
        investigation_type_distribution = [{"name": name.replace('_', ' ').title(), "count": count} for name, count in investigation_counter.most_common()]
        
        result = {
            "feature_coverage": feature_coverage,
            "platform_trends": platform_trends,
            "generic_tag_trends": generic_tag_trends,
            "top_organizations": top_organizations,
            "agency_frequency": agency_frequency,
            "relationship_distribution": relationship_distribution,
            "prosecution_distribution": prosecution_distribution,
            "perpetrator_age_data": perpetrator_age_data,
            "severity_indicators_top": severity_indicators_top,
            "investigation_type_distribution": investigation_type_distribution,
            "total_cases": total_cases
        }
        
        # Store in Redis cache (1 hour TTL)
        set_cached(cache_key, result, ttl=3600)
        
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("stats-detailed failed: %s", e)
        raise HTTPException(status_code=503, detail="Detailed stats unavailable") from e


_REVOLVER_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"''])\s+")

# Narrative rarely spells canonical list strings verbatim; add prose synonyms for snippet finding.
_REVOLVER_LABEL_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "CyberTipline": (
        r"Cyber\s*Tipline",
        r"CyberTip\b",
        r"Cybertipline",
        r"Cyber\s*Tip\s*Line",
        r"missingkids\.org/cybertipline",
    ),
    # PDF line wraps often split "mega." and "nz"; plain \bMega\.nz\b then misses.
    "Mega.nz": (
        r"mega\s*\.\s*nz",
        r"mega\s+dot\s+nz",
    ),
}


def _parse_jsonish_list(field: Any) -> List[str]:
    if field is None:
        return []
    if isinstance(field, list):
        return [str(x).strip() for x in field if x is not None and str(x).strip()]
    if isinstance(field, str):
        try:
            parsed = json.loads(field)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if x is not None and str(x).strip()]
        except (json.JSONDecodeError, TypeError):
            pass
        s = field.strip()
        return [s] if s else []
    return []


def _platform_token_regex(platform: str) -> re.Pattern:
    """
    Match how a tag may appear in narrative text, not only the canonical list string.
    Slash-separated names (e.g. 'Twitter / X') also match 'Twitter', flexible 'Twitter / X',
    but we avoid lone '\\bX\\b' (too noisy in prose).
    """
    name = (platform or "").strip()
    if not name:
        return re.compile("$^")

    # Uppercase AIM only; (?i:...) limits case-insensitivity to the AOL phrase (revolver outer IGNORECASE
    # would otherwise match prose "aim").
    if name == "AOL Instant Messenger":
        return re.compile(r"(?:\bAIM\b|(?i:AOL\s+Instant\s+Messenger))")

    alternatives: List[str] = []

    if "/" in name:
        segs = [s.strip() for s in name.split("/") if s.strip()]
        if len(segs) >= 2:
            alternatives.append(r"\s*/\s*".join(re.escape(s) for s in segs))
        for s in segs:
            if len(s) < 2:
                continue
            if re.search(r"\s", s):
                alternatives.append(re.escape(s))
            else:
                alternatives.append(rf"\b{re.escape(s)}\b")

    esc = re.escape(name)
    if re.search(r"\s", name):
        alternatives.append(esc)
    else:
        alternatives.append(rf"\b{esc}\b")

    for syn in _REVOLVER_LABEL_SYNONYMS.get(name, ()):
        alternatives.append(syn)

    uniq = sorted(set(alternatives), key=len, reverse=True)
    return re.compile("(?:" + "|".join(uniq) + ")", re.IGNORECASE)


def _crop_around_match(s: str, m: re.Match, max_len: int) -> str:
    """
    Return a substring of s that contains the full match span and is at most max_len
    characters, with ellipses when truncated. Avoids cutting off the platform token.
    """
    n = len(s)
    if n <= max_len:
        return s
    a, b = m.span()
    if b - a >= max_len:
        piece = s[a : a + max_len].rstrip()
        return ("…" if a > 0 else "") + piece + ("…" if a + max_len < n else "")

    center = (a + b) // 2
    half = max_len // 2
    start = max(0, min(center - half, n - max_len))
    end = min(n, start + max_len)
    if start > a:
        start = max(0, a)
        end = min(n, start + max_len)
    if end < b:
        start = max(0, b - max_len)
        end = min(n, start + max_len)
    piece = s[start:end].strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < n else ""
    return (prefix + piece + suffix).strip()


def _snippet_for_platform(case_text: str, pat: re.Pattern, max_len: int = 320) -> Optional[str]:
    """
    Prefer a sentence that contains the platform; crop around the match so the token
    stays visible. If no sentence matches, use the first document-level match in text.
    """
    if not case_text:
        return None
    for chunk in _REVOLVER_SENTENCE_SPLIT.split(case_text):
        t = " ".join(chunk.split())
        if len(t) < 4:
            continue
        m = pat.search(t)
        if not m:
            continue
        return _crop_around_match(t, m, max_len)
    m = pat.search(case_text)
    if not m:
        return None
    return _crop_around_match(case_text, m, max_len)


def _labels_for_tech_bucket(case: Dict[str, Any], bucket: str) -> List[str]:
    """Values for one bucket: case column first, then extracted_features merge fallback."""
    labs = _parse_jsonish_list(case.get(bucket))
    if labs:
        return labs
    ef = case.get("extracted_features")
    if isinstance(ef, dict):
        return _parse_jsonish_list(ef.get(bucket))
    return []


_TECH_REVOLVER_BUCKETS = (
    "platforms_used",
    "investigation_technology",
    "anonymization_network",
    "p2p_clients",
    "offense_technology",
)

_TECH_REVOLVER_ERA_ROMANS: Tuple[str, ...] = ("I", "II", "III", "IV")

_TECH_REVOLVER_TEXT_IDS_PER_LABEL = 15
_TECH_REVOLVER_TEXT_IDS_CAP = 600


def _era_roman_for_slim_case(case: Dict[str, Any]) -> Optional[str]:
    """Map case year to Case Studies era I–IV (facet_tree buckets); None if outside ranges."""
    y = infer_case_year(case)
    if y is None:
        return None
    for i, (lo, hi, _) in enumerate(ERA_PERIOD_BUCKETS):
        if lo <= y <= hi:
            return _TECH_REVOLVER_ERA_ROMANS[i]
    return None


def _slim_cases_with_era_tag(slim_cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shallow copy each row and set _era Roman or None (not persisted)."""
    out: List[Dict[str, Any]] = []
    for c in slim_cases:
        cc = dict(c)
        cc["_era"] = _era_roman_for_slim_case(cc)
        out.append(cc)
    return out


def _aggregate_technology_revolver(
    slim_cases: List[Dict[str, Any]],
    era_filter: Optional[str] = None,
) -> Tuple[int, Dict[str, set], Dict[str, Dict[str, Dict[str, Any]]], List[str]]:
    """
    Scan slim case rows (no full narrative) for labels and per-label case membership.
    If era_filter is set ("I".."IV"), only cases whose _era matches are counted and bucketed.
    total_cases in the return value is always the denominator for this slice:
    all rows when era_filter is None, else rows with that era (including those with no tech labels).
    """
    if era_filter is None:
        slice_rows = slim_cases
        total_cases = len(slim_cases)
    else:
        slice_rows = [c for c in slim_cases if c.get("_era") == era_filter]
        total_cases = len(slice_rows)

    label_buckets: Dict[str, set] = {}
    label_case_map: Dict[str, Dict[str, Dict[str, Any]]] = {}

    for c in slice_rows:
        cid = c.get("id")
        cid_key = str(cid) if cid is not None and str(cid) != "" else f"__row_{id(c)}"
        for bucket in _TECH_REVOLVER_BUCKETS:
            seen_in_bucket: set = set()
            for lab in _labels_for_tech_bucket(c, bucket):
                if not lab or lab in seen_in_bucket:
                    continue
                seen_in_bucket.add(lab)
                if lab not in label_buckets:
                    label_buckets[lab] = set()
                label_buckets[lab].add(bucket)
                if lab not in label_case_map:
                    label_case_map[lab] = {}
                label_case_map[lab][cid_key] = c

    names_sorted = sorted(
        label_case_map.keys(),
        key=lambda lab: (-len(label_case_map[lab]), lab.lower()),
    )
    return total_cases, label_buckets, label_case_map, names_sorted


def _revolver_text_case_ids(
    label_case_map: Dict[str, Dict[str, Dict[str, Any]]],
    names_sorted: List[str],
    per_label: int = _TECH_REVOLVER_TEXT_IDS_PER_LABEL,
    cap: int = _TECH_REVOLVER_TEXT_IDS_CAP,
) -> List[str]:
    """Case ids to load with narrative — capped batch so we never hydrate the full corpus.

    Pass 1 adds up to ``per_label`` distinct ids per label while traversing labels by popularity,
    stopping when ``cap`` ids are queued (existing behavior).

    Pass 2 adds one id for any label that had **no** representative in pass 1. Otherwise rare
    tags (e.g. single-case ``Mega.nz``) never get narrative loaded and excerpts always show empty
    even though counts are correct from slim rows.
    """
    ids: List[str] = []
    seen: set = set()
    for label in names_sorted:
        if len(ids) >= cap:
            break
        n_add = 0
        for cid_key in label_case_map[label].keys():
            if cid_key.startswith("__"):
                continue
            if cid_key in seen:
                continue
            seen.add(cid_key)
            ids.append(cid_key)
            n_add += 1
            if n_add >= per_label:
                break

    for label in names_sorted:
        cmap = label_case_map.get(label) or {}
        label_ids = [k for k in cmap.keys() if not str(k).startswith("__")]
        if not label_ids:
            continue
        if any(k in seen for k in label_ids):
            continue
        cid_key = label_ids[0]
        if cid_key not in seen:
            seen.add(cid_key)
            ids.append(cid_key)

    return ids


def _chambers_technology_revolver(
    label_buckets: Dict[str, set],
    label_case_map: Dict[str, Dict[str, Dict[str, Any]]],
    names_sorted: List[str],
    text_by_id: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    from collections import Counter

    chambers_out: List[Dict[str, Any]] = []
    for label in names_sorted:
        subset = list(label_case_map[label].values())
        n = len(subset)
        pat = _platform_token_regex(label)
        snippets: List[str] = []
        snippet_case_ids: List[str] = []
        seen_norm: set = set()
        text_cap = 20000
        for cid_key in label_case_map[label].keys():
            if cid_key.startswith("__"):
                continue
            full = text_by_id.get(cid_key)
            if not full:
                continue
            raw_txt = full.get("case_text") or ""
            if not raw_txt and isinstance(full.get("raw_data"), dict):
                raw_txt = str((full.get("raw_data") or {}).get("case_text") or "")
            snippet = _snippet_for_platform(raw_txt[:text_cap], pat)
            if not snippet:
                continue
            key = snippet.lower()
            if key in seen_norm:
                continue
            seen_norm.add(key)
            snippets.append(snippet)
            snippet_case_ids.append(cid_key)
            if len(snippets) >= 5:
                break

        topics = Counter()
        severities = Counter()
        for c in subset:
            for t in _parse_jsonish_list(c.get("case_topics")):
                topics[t] += 1
            for s in _parse_jsonish_list(c.get("severity_indicators")):
                severities[s] += 1
        cohort_tags = {
            "case_topics": [
                {"tag": t, "count": ct, "pct_of_platform_cases": round(100 * ct / n, 1)}
                for t, ct in topics.most_common(5)
                if t
            ],
            "severity_indicators": [
                {"tag": s, "count": ct, "pct_of_platform_cases": round(100 * ct / n, 1)}
                for s, ct in severities.most_common(5)
                if s
            ],
        }

        chambers_out.append(
            {
                "label": label,
                "buckets": sorted(label_buckets.get(label, set())),
                "case_count": n,
                "snippets": snippets,
                "snippet_case_ids": snippet_case_ids,
                "cohort_tags": cohort_tags,
            }
        )

    return chambers_out


def _generic_tag_rows(
    label_buckets: Dict[str, set],
    label_case_map: Dict[str, Dict[str, Dict[str, Any]]],
    names: List[str],
) -> List[Dict[str, Any]]:
    return [
        {
            "label": lab,
            "buckets": sorted(label_buckets.get(lab, set())),
            "case_count": len(label_case_map[lab]),
        }
        for lab in names
    ]


def _technology_revolver_payload_dict(
    total_cases: int,
    chambers_out: List[Dict[str, Any]],
    eras_block: Optional[Dict[str, Any]] = None,
    generic_tags: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "total_cases": total_cases,
        "chambers": chambers_out,
        "generic_tags": generic_tags or [],
        "bucket_keys": list(_TECH_REVOLVER_BUCKETS),
        "extraction_code_hook": (
            "src/processing/pattern/pattern_processing.py — "
            "extract_platforms() (column platforms_used) and extract_technology_signals() "
            "(investigation_technology, anonymization_network, p2p_clients in extracted_features)."
        ),
        "coverage_note": (
            "Counts are per extracted label after re-ingest; regex gaps in either extractor still undercount. "
            "online, internet, social media, and chat are generic_tags, not chambers."
        ),
        "snippet_ver": _TECHNOLOGY_REVOLVER_SNIPPET_VER,
    }
    if eras_block is not None:
        out["eras"] = eras_block
    return out


def _compute_technology_revolver_payload(scope: str = "all") -> Dict[str, Any]:
    """Slim scan + batched narrative load; suitable for cold cache without reading every case_text."""
    slim_cases = cases_in_scope(storage, scope) or []
    slim_annotated = _slim_cases_with_era_tag(slim_cases)
    total_cases, label_buckets, label_case_map, names_sorted = _aggregate_technology_revolver(
        slim_annotated, era_filter=None
    )
    named = [n for n in names_sorted if not _is_generic_platform_tag(n)]
    generic = [n for n in names_sorted if _is_generic_platform_tag(n)]
    ids = _revolver_text_case_ids(label_case_map, named)
    loaded = storage.get_cases_by_ids(ids, include_raw_data=True) if ids else []
    text_by_id = {str(c["id"]): c for c in loaded}
    chambers = _chambers_technology_revolver(label_buckets, label_case_map, named, text_by_id)
    generic_tags = _generic_tag_rows(label_buckets, label_case_map, generic)

    eras_block: Dict[str, Any] = {}
    for i, roman in enumerate(_TECH_REVOLVER_ERA_ROMANS):
        lo, hi, _facet_label = ERA_PERIOD_BUCKETS[i]
        etot, ebuckets, elcm, enames = _aggregate_technology_revolver(slim_annotated, era_filter=roman)
        enamed = [n for n in enames if not _is_generic_platform_tag(n)]
        egeneric = [n for n in enames if _is_generic_platform_tag(n)]
        echambers = _chambers_technology_revolver(ebuckets, elcm, enamed, text_by_id)
        eras_block[roman] = {
            "roman": roman,
            "years": f"{lo}–{hi}",
            "facet_label": _facet_label,
            "total_cases": etot,
            "distinct_tags": len(echambers),
            "chambers": echambers,
            "generic_tags": _generic_tag_rows(ebuckets, elcm, egeneric),
        }

    return _technology_revolver_payload_dict(
        total_cases, chambers, eras_block=eras_block, generic_tags=generic_tags
    )


@app.get("/api/technology-revolver")
@limiter.limit("30/minute")
def get_technology_revolver(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Technology revolver: distinct labels across platforms_used and technology-signal buckets,
    per-label case counts, text excerpts, and co-occurring case_topics / severity_indicators.

    Payload includes top-level ``total_cases`` / ``chambers`` for the full corpus and an ``eras``
    object keyed by Roman numerals ``I``..``IV`` (years aligned with ``facet_tree.ERA_PERIOD_BUCKETS``
    / Case Studies). Each era entry has ``total_cases``, ``distinct_tags``, ``chambers``, ``years``,
    and ``facet_label`` for filtering the UI without a second request.
    """
    global _technology_revolver_cache, _technology_revolver_cache_case_count, _technology_revolver_cache_snippet_ver
    try:
        current_case_count, (row, _fp, _ids) = scope_version(scope), scoped_corpus(scope)

        if (
            _technology_revolver_cache is not None
            and _technology_revolver_cache_case_count == current_case_count
            and _technology_revolver_cache_snippet_ver == _TECHNOLOGY_REVOLVER_SNIPPET_VER
        ):
            out = dict(_technology_revolver_cache)
            out["cached"] = True
            return out

        cache_key = get_cache_key(
            "technology-revolver", version=current_case_count, snippet_v=_TECHNOLOGY_REVOLVER_SNIPPET_VER
        )
        cached = get_cached(cache_key)
        if cached is not None:
            _technology_revolver_cache = cached
            _technology_revolver_cache_case_count = current_case_count
            _technology_revolver_cache_snippet_ver = _TECHNOLOGY_REVOLVER_SNIPPET_VER
            out = dict(cached)
            out["cached"] = True
            return out

        slim_row = storage.get_technology_revolver_slim(row)
        if (
            slim_row is not None
            and int(slim_row.get("total_cases", -1)) == len(_ids)
            and slim_row.get("snippet_ver") == _TECHNOLOGY_REVOLVER_SNIPPET_VER
        ):
            payload = dict(slim_row)
            payload["cached"] = True
            payload["source"] = "database"
            set_cached(cache_key, payload, ttl=3600)
            _technology_revolver_cache = payload
            _technology_revolver_cache_case_count = current_case_count
            _technology_revolver_cache_snippet_ver = _TECHNOLOGY_REVOLVER_SNIPPET_VER
            return payload

        # Cold miss: never compute on Railway (OOM). Precompute via script.
        if scope != "pacer" and not _runtime_cluster_compute_allowed():
            return JSONResponse(
                status_code=503,
                content={
                    "error": "Technology-revolver cache not precomputed for this corpus. "
                    "Run scripts/run/precompute_clusters.py (runtime compute disabled).",
                    "total_cases": len(_ids),
                    "chambers": [],
                    "generic_tags": [],
                    "cached": False,
                    "status": "cache_miss",
                },
            )

        payload = _compute_technology_revolver_payload(scope)
        payload["cached"] = False
        if scope != "pacer":
            storage.store_technology_revolver_slim(payload, row)
        set_cached(cache_key, payload, ttl=3600)
        _technology_revolver_cache = payload
        _technology_revolver_cache_case_count = current_case_count
        _technology_revolver_cache_snippet_ver = _TECHNOLOGY_REVOLVER_SNIPPET_VER
        return payload
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("technology-revolver failed: %s", e)
        raise HTTPException(status_code=503, detail="Technology revolver unavailable") from e


@app.get("/api/cluster-groups")
@limiter.limit("60/minute")
async def cluster_groups_endpoint(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Lightweight endpoint for cluster / case-group visualizations.
    Returns slimmed case_groups (IDs only) - full case data fetched on click.
    Load order: memory → Redis → DB slim. Cold miss: 202 if runtime compute
    allowed, else 503 (Railway never spawns AA — avoids OOM).
    """
    global _cluster_groups_cache, _cluster_groups_cache_case_count
    try:
        row, _fp, _ids = scoped_corpus(scope)

        # 1. In-memory cache (fastest - no network/DB). Keyed by the id fingerprint,
        # not the case count: a renumber that keeps the count must miss.
        if (_cluster_groups_cache is not None and
                _cluster_groups_cache_case_count == _fp and
                _payload_is_current(_cluster_groups_cache, scope)):
            _cluster_groups_cache['_cache_source'] = 'memory'
            return _cluster_groups_cache

        cache_key = get_cache_key('cluster-groups', version=_fp)

        # 2. Redis cache
        cached_result = get_cached(cache_key)
        if cached_result is not None and _payload_is_current(cached_result, scope):
            cached_result['_cache_source'] = 'redis'
            _cluster_groups_cache = cached_result
            _cluster_groups_cache_case_count = _fp
            return cached_result

        # 3. Slim table is still stored by case count. Refuse it when it cites
        # ids that are not in this corpus (the count can stay the same).
        slim_groups = await asyncio.to_thread(storage.get_cluster_groups_slim, row)
        if slim_groups and len(slim_groups) > 0 and _payload_is_current(slim_groups, scope):
            result = {
                "success": True,
                "case_groups": slim_groups,
                "cached": True,
                "source": "database"
            }
            set_cached(cache_key, result, ttl=86400)
            _cluster_groups_cache = result
            _cluster_groups_cache_case_count = _fp
            return result

        if scope == "pacer":
            analysis = await asyncio.to_thread(_analyze_court_cases)
            result = {"success": True, "case_groups": _slim_for_cluster_groups(analysis.get("case_groups", [])), "cached": False, "source": "live"}
            set_cached(cache_key, result, ttl=86400)
            return result

        # 4. Cold: never compute inline. On Railway (default) refuse to spawn
        # background AA — that OOMs the dyno. Local may schedule warmup.
        if _schedule_automated_analysis_warmup(row, reason="cluster-groups", scope=scope):
            return JSONResponse(
                status_code=202,
                content={"status": "warming", "success": False, "case_groups": []},
            )
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "status": "cache_miss",
                "case_groups": [],
                "error": "Cluster cache not precomputed for this corpus. "
                "Run scripts/run/precompute_clusters.py (runtime compute disabled).",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("cluster-groups failed: %s", e)
        raise HTTPException(status_code=503, detail="Cluster groups unavailable") from e


@app.get("/api/automated-analysis")
@limiter.limit("30/minute")
async def automated_analysis_endpoint(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Full automated analysis (case groups, triaged cases, insights).
    Load order: memory → Redis → Postgres slim. Cold miss returns 202 only when
    runtime compute is allowed; otherwise 503 (never OOMs Railway).
    """
    global _automated_analysis_mem_cache, _automated_analysis_mem_case_count
    try:
        row, _fp, _ids = scoped_corpus(scope)

        if (
            _automated_analysis_mem_cache is not None
            and _automated_analysis_mem_case_count == _fp
            and _payload_is_current(_automated_analysis_mem_cache, scope)
        ):
            analysis = _automated_analysis_mem_cache.get("analysis")
            return _build_automated_analysis_response(
                analysis if isinstance(analysis, dict) else {},
                source="memory",
                cached=True,
                public=not _has_bulk_corpus_access(request),
            )

        cache_key = get_cache_key('automated-analysis', version=_fp)

        cached_result = get_cached(cache_key)
        if cached_result is not None and _payload_is_current(cached_result, scope):
            analysis = cached_result.get("analysis")
            if isinstance(analysis, dict):
                out = _build_automated_analysis_response(
                    analysis, source="redis", cached=True, public=not _has_bulk_corpus_access(request)
                )
                _automated_analysis_mem_cache = {
                    "success": True,
                    "analysis": analysis,
                    "cached": True,
                    "source": "redis",
                }
                _automated_analysis_mem_case_count = _fp
                return out

        # Postgres slim is source of truth when Redis is cold. A row for this
        # count that cites the previous ids is a miss, not a hit.
        aa_from_db = await asyncio.to_thread(
            storage.get_automated_analysis_slim, row
        )
        if aa_from_db and _payload_is_current(aa_from_db, scope):
            result = {
                "success": True,
                "analysis": aa_from_db,
                "cached": True,
                "source": "database",
            }
            set_cached(cache_key, result, ttl=86400)
            _automated_analysis_mem_cache = result
            _automated_analysis_mem_case_count = _fp
            return _build_automated_analysis_response(
                aa_from_db, source="database", cached=True, public=not _has_bulk_corpus_access(request)
            )

        if scope == "pacer":
            analysis = await asyncio.to_thread(_analyze_court_cases)
            set_cached(cache_key, {"success": True, "analysis": analysis, "cached": True, "source": "live"}, ttl=86400)
            return _build_automated_analysis_response(analysis, source="live", cached=False)

        # Cold: never compute inline. Refuse spawn on Railway.
        if _schedule_automated_analysis_warmup(row, reason="automated-analysis", scope=scope):
            return JSONResponse(
                status_code=202,
                content={"status": "warming", "success": False},
            )
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "status": "cache_miss",
                "error": "Automated-analysis cache not precomputed for this corpus. "
                "Run scripts/run/precompute_clusters.py (runtime compute disabled).",
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("automated-analysis failed: %s", e)
        raise HTTPException(status_code=503, detail="Automated analysis unavailable") from e


@app.get("/api")
def api_root():
    """API root endpoint"""
    return {"message": "CaseLinker API", "version": "1.0"}


@app.get("/healthz")
async def healthz():
    """Liveness probe: no DB, Redis, or compute dependencies."""
    return Response(content="ok", media_type="text/plain", status_code=200)


# Crawlers that collect pages to train AI models. They are refused the whole site. People, search
# engines, user-triggered AI agents (ChatGPT-User, Claude-User, Perplexity-User), MCP clients and SPARQL
# users are not affected: robots.txt governs crawlers, and the API, MCP and /sparql have their own limits.
AI_TRAINING_CRAWLERS = (
    "GPTBot", "ClaudeBot", "anthropic-ai", "CCBot", "Google-Extended", "Applebot-Extended",
    "Meta-ExternalAgent", "Bytespider", "cohere-training-data-crawler", "Reflectionbot",
)


@app.get("/robots.txt")
async def robots_txt():
    """Refuse AI-training crawlers; keep other crawlers off expensive API/ontology/SPARQL routes."""
    training = "".join(f"User-agent: {ua}\n" for ua in AI_TRAINING_CRAWLERS) + "Disallow: /\n"
    general = "User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /ontology/\nDisallow: /sparql\n"
    return PlainTextResponse(content=training + "\n" + general)


@app.get("/favicon.ico")
async def favicon():
    """Minimal favicon so crawlers/browsers stop probing other routes."""
    # 16x16 indigo pixel PNG
    import base64
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    return Response(content=png, media_type="image/png")


@app.get("/visualization", response_class=HTMLResponse)
async def serve_visualization():
    """Serve the HTML visualization page"""
    html_path = Path(__file__).parent.parent / "visualization" / "visualization.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Visualization not found</h1>", status_code=404)

@app.get("/analysis", response_class=HTMLResponse)
async def serve_analysis():
    """Serve the HTML analysis page"""
    html_path = Path(__file__).parent.parent / "visualization" / "analysis.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Analysis page not found</h1>", status_code=404)

_wording_lock = threading.Lock()
_wording: Tuple[Any, Dict[str, Any]] = (None, {})  # the corpus it was counted in, the counts


@app.get("/api/wording")
@limiter.limit("60/minute")
def get_wording(request: Request):
    """What documents call child sexual abuse material, which this site calls CSAM whatever its source wrote.

    For press releases and court filings: how many documents there are, and for each wording how many use it and how
    many times. A document can use several. Each release is read once per corpus, which takes some seconds.
    """
    global _wording
    corpus = (current_corpus()[1], _court_version())
    with _wording_lock:
        if _wording[0] != corpus:
            _wording = (corpus, storage.count_wording())
        return _wording[1]


@app.get("/api/location-stats")
@limiter.limit("60/minute")
def get_location_stats(request: Request, scope: CorpusScope = Query("all", description="all | press | pacer")):
    """
    Get aggregated location statistics (no raw cases).
    Returns location data with counts and case IDs for US map visualization.
    This endpoint is optimized for performance - returns only aggregated data.
    """
    try:
        # Get current case count for cache versioning
        current_case_count = scope_version(scope)
        
        # Build cache key
        cache_key = get_cache_key('location-stats', version=current_case_count)
        
        # Try Redis cache first
        cached_result = get_cached(cache_key)
        if cached_result is not None:
            return cached_result
        
        # Cache miss - aggregate location data
        cases = cases_in_scope(storage, scope)
        
        # Aggregate locations
        location_map = {}
        for case in cases:
            locations = case.get('locations', [])
            if isinstance(locations, str):
                import json
                try:
                    locations = json.loads(locations)
                except:
                    locations = []
            
            if not isinstance(locations, list):
                locations = []
            
            case_id = case.get('id', 'unknown')
            
            for loc in locations:
                if loc and isinstance(loc, str) and loc.strip():
                    loc_clean = loc.strip()
                    if loc_clean not in location_map:
                        location_map[loc_clean] = {
                            'location': loc_clean,
                            'count': 0,
                            'caseIds': []
                        }
                    location_map[loc_clean]['count'] += 1
                    location_map[loc_clean]['caseIds'].append(case_id)
        
        # Convert to list
        location_data = list(location_map.values())
        
        # Store in cache (1 hour TTL)
        set_cached(cache_key, location_data, ttl=3600)
        
        return location_data
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("location-stats failed: %s", e)
        raise HTTPException(status_code=503, detail="Location stats unavailable") from e


@app.get("/search", response_class=HTMLResponse)
async def serve_search():
    """Serve the HTML search page"""
    html_path = Path(__file__).parent.parent / "visualization" / "search.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Search page not found</h1>", status_code=404)






@app.post("/api/llm/chat")
@limiter.limit("15/minute")
def api_llm_chat(request: Request, body: LlmChatBody):
    """
    Public natural-language assistant (Groq by default, or Gemini when the model field starts with ``gemini``); may run validated SELECT on ``cases`` only.
    Requires ``GROQ_API_KEY`` for the default (Groq) path. If the model field starts with ``gemini``, only a Gemini API key is required (Groq key optional).
    Disable with ``CASLINKER_DISABLE_LLM_CHAT=1``.
    """
    off = os.getenv("CASLINKER_DISABLE_LLM_CHAT", "").strip().lower()
    if off in ("1", "true", "yes", "on"):
        raise HTTPException(status_code=403, detail="LLM chat is disabled by the operator.")
    mo = (body.model or "").strip()
    use_gemini_route = mo.lower().startswith("gemini")
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not use_gemini_route and not key:
        raise HTTPException(
            status_code=503,
            detail="LLM chat is not configured (set GROQ_API_KEY on the server).",
        )
    _enforce_llm_daily_limit(request)
    try:
        return nl_llm(
            body.question.strip(),
            provider=body.provider,
            model_override=body.model,
            api_key=key or "unset",
        )
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else None
        if status == 429:
            raise HTTPException(
                status_code=429,
                detail="The language model is rate-limited. Try again in a minute.",
            ) from e
        raise HTTPException(status_code=502, detail="The language model request failed.") from e
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail="The upstream request failed.") from e
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


_SPARQL_NL_SYSTEM = """You translate natural-language questions into SPARQL 1.1 Query for the CaseLinker CASE/UCO/CAC graph store.

Rules:
- Output ONLY a single SPARQL query. No prose, no markdown fences, no comments outside SPARQL.
- Query forms only: SELECT, ASK, CONSTRUCT, or DESCRIBE. Never Update, INSERT, DELETE, LOAD, CLEAR, DROP, or SERVICE.
- Prefer SELECT with an outer LIMIT <= 50 unless the user asks for a count/ASK.
- Use the union default graph (no GRAPH) unless the user asks about one case; then use GRAPH <https://w3id.org/caselinker/resource/case/{case_id}>.
- Evidence for one case: the case node dcterms:provenance points at GRAPH <https://w3id.org/caselinker/resource/case/{case_id}/provenance>. Inside it, the case IRI prov:wasGeneratedBy the extraction activity, and each annotation prov:wasGeneratedBy that same activity. Do not treat the provenance graph as a case.
- Case ids look like nj_ag_2017_001. dcterms:identifier on cac:CACInvestigation holds the case_id.
- Platform IRIs: https://w3id.org/caselinker/resource/platform/{slug}
- Agency IRIs: https://w3id.org/caselinker/resource/agency/{slug}. A slug ending in -{st}-unverified is a label the registry could not confirm, shared only within releases from that state. An agency under https://w3id.org/caselinker/resource/case/{case_id}/agency/{slug} belongs to that one case and links no others.
- ESP (CyberTip reporter) IRIs: https://w3id.org/caselinker/resource/esp/{slug}

Prefixes (use as needed):
PREFIX cac: <https://cacontology.projectvic.org#>
PREFIX cac-core: <https://cacontology.projectvic.org/core#>
PREFIX uco-core: <https://ontology.unifiedcyberontology.org/uco/core/>
PREFIX uco-identity: <https://ontology.unifiedcyberontology.org/uco/identity/>
PREFIX ncmec: <https://cacontology.projectvic.org/us/ncmec#>
PREFIX hotlines: <https://cacontology.projectvic.org/hotlines#>
PREFIX cac-multi: <https://cacontology.projectvic.org/multi-jurisdiction#>
PREFIX cac-plat: <https://cacontology.projectvic.org/platforms#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX oa: <http://www.w3.org/ns/oa#>

Useful patterns:
- Investigation: ?case a cac:CACInvestigation
- Platform use: ?case uco-core:object ?platform . ?platform a cac-core:DigitalSystemEntity ; rdfs:label ?label (cac:usesChannel exists only when the case has one event)
- People: ?case uco-core:object ?person . ?person a uco-identity:Person . ?rel uco-core:source ?person ; uco-core:target ?role . ?role a ?roleClass
- CyberTip and who sent it: ?case uco-core:object ?tip . ?tip a ncmec:NCMECCybertipReport . OPTIONAL { ?tip hotlines:reportedBy ?role . ?rel uco-core:target ?role ; uco-core:source ?esp . ?esp rdfs:label ?reporter }
- Agency: ?case cac-multi:involvesAgency ?agency . ?agency rdfs:label ?label
- Quote behind a node: GRAPH <case-iri/provenance> { ?ann a oa:Annotation ; uco-core:object ?node ; oa:hasTarget/oa:hasSelector ?q . ?q oa:exact ?quote } (ages, sentences, CyberTip report and reporter role)
- Press-release case graphs only: FILTER(STRSTARTS(STR(?g), "https://w3id.org/caselinker/resource/case/") && !STRENDS(STR(?g), "/provenance"))
"""


def nl_sparql_from_text(
    question: str,
    *,
    api_key: str,
    model_override: Optional[str] = None,
    timeout_per_request: float = 60.0,
) -> Dict[str, Any]:
    """Groq chat → SPARQL string, validated with ``prepare_sparql_query``."""
    model = _nl_pick_groq_model(None, model_override)
    data = _nl_openai_compatible_chat(
        chat_url=_GROQ_CHAT_URL,
        api_key=api_key,
        model=model,
        messages=[
            {"role": "system", "content": _SPARQL_NL_SYSTEM},
            {"role": "user", "content": question.strip()},
        ],
        tools=None,
        timeout=timeout_per_request,
        log_label="Groq-SPARQL",
    )
    msg = _nl_message_from_response(data)
    content = msg.get("content") or ""
    if isinstance(content, list):
        content = "".join(
            (p.get("text") or "") if isinstance(p, dict) else str(p) for p in content
        )
    sparql = extract_sparql_from_llm_text(str(content))
    try:
        prepared = prepare_sparql_query(sparql)
    except SparqlRejected as exc:
        raise ValueError(f"Generated SPARQL rejected: {exc.detail}") from exc
    return {
        "sparql": prepared.query,
        "kind": prepared.kind,
        "model": model,
        "limit_injected": prepared.limit_injected,
    }


@app.post("/api/sparql/from-nl")
@limiter.limit("15/minute")
def api_sparql_from_nl(request: Request, body: SparqlFromNlBody):
    """
    Convert natural language to a SPARQL 1.1 Query via Groq (no SQL tools).
    Requires ``GROQ_API_KEY``. Disabled with ``CASLINKER_DISABLE_LLM_CHAT=1``.
    Shares the same daily LLM cap as ``/api/llm/chat``.
    """
    off = os.getenv("CASLINKER_DISABLE_LLM_CHAT", "").strip().lower()
    if off in ("1", "true", "yes", "on"):
        raise HTTPException(status_code=403, detail="LLM chat is disabled by the operator.")
    _nl_reload_dotenv_for_llm()
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise HTTPException(
            status_code=503,
            detail="SPARQL NL is not configured (set GROQ_API_KEY on the server).",
        )
    _enforce_llm_daily_limit(request)
    try:
        return nl_sparql_from_text(
            body.question.strip(),
            api_key=key,
            model_override=body.model,
        )
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else None
        if status == 429:
            raise HTTPException(
                status_code=429,
                detail="The language model is rate-limited. Try again in a minute.",
            ) from e
        raise HTTPException(status_code=502, detail="The language model request failed.") from e
    except requests.RequestException as e:
        raise HTTPException(status_code=502, detail="The upstream request failed.") from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


def _court_machines() -> Dict[str, Any]:
    from state_machines.trajectories.court import build_payload

    return build_payload(storage.get_document_sequences())


def _lifecycle_payload_html_snippet() -> str:
    """Embed both sets of cases in /lifecycle so the public page needs no API key."""
    from state_machines.trajectories.payload import build_payload

    out = []
    for tag, build in (("lifecycle-payload", build_payload), ("court-payload", _court_machines)):
        try:
            safe = json.dumps(build(), ensure_ascii=False).replace("</", "<\\/")
            out.append(f'  <script id="{tag}" type="application/json">{safe}</script>\n')
        except Exception as exc:
            logging.getLogger(__name__).error("%s embed failed: %s", tag, exc, exc_info=True)
    return "".join(out)


@app.get("/lifecycle", response_class=HTMLResponse)
def serve_lifecycle():
    """Lifecycle analysis page (public; data embedded server-side)."""
    viz_dir = Path(__file__).parent.parent / "visualization"
    html_path = viz_dir / "lifecycle.html"
    if not html_path.exists():
        return HTMLResponse(content="<h1>Lifecycle page not found</h1>", status_code=404)
    html = read_utf8_text_file(html_path)
    for name in ("lifecycle-court.js", "lifecycle.js", "lifecycle.css"):
        path = viz_dir / "assets" / name
        if path.is_file():
            html = html.replace(f"/viz-assets/{name}", f"/viz-assets/{name}?v={int(path.stat().st_mtime)}", 1)
    snippet = _lifecycle_payload_html_snippet()
    if snippet and "</body>" in html:
        html = html.replace("</body>", snippet + "</body>", 1)
    return HTMLResponse(content=html)


@app.get("/api/lifecycle/cases")
@limiter.limit("100/minute")
def get_lifecycle_cases(
    request: Request,
    source: Literal["afh", "court"] = Query("afh", description="afh (the AfH release, coded act by act) | court (court cases read by rules)"),
):
    """
    ``afh``: documented PACER event graphs and their derived trajectories, from the current release
    (state_machines/trajectories/payload.py). ``court``: the legal stages and dated offenses of every
    court case in the database (state_machines/trajectories/court.py). Codes, statuses, dates and page
    provenance; no quotes, descriptions or names. Trusted key or localhost only; the public
    /lifecycle page embeds the same payloads server-side.
    """
    if not _has_bulk_corpus_access(request):
        raise HTTPException(status_code=403, detail=_LIFECYCLE_API_FORBIDDEN_DETAIL)
    from state_machines.trajectories.payload import build_payload

    try:
        return build_payload() if source == "afh" else _court_machines()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lifecycle data unavailable: {e}") from e


@app.get("/api/lifecycle/analysis")
@limiter.limit("60/minute")
def get_lifecycle_analysis(request: Request, case_id: str = "", threshold: str = "INFERRED"):
    """
    AfH quantities over the current PACER release: per case Aff(c) and minor-directed H(c),
    psi_C(o) across cases, the coverage identity, and per track the derived chains, unordered
    pairs and possible-identity links. Trusted key or localhost only.
    """
    if not _has_bulk_corpus_access(request):
        raise HTTPException(status_code=403, detail=_LIFECYCLE_API_FORBIDDEN_DETAIL)
    if threshold not in ("DIRECT", "INFERRED"):
        raise HTTPException(status_code=400, detail="threshold must be DIRECT or INFERRED")
    from state_machines.trajectories.afh import release_analysis

    try:
        return release_analysis(threshold=threshold, case_id=case_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Trajectory analysis unavailable: {e}") from e


_LIFECYCLE_GONE = (
    "Retired. PACER lifecycles are documented event graphs; use GET /api/lifecycle/cases "
    "(see state_machines/README.md)."
)


@app.get("/api/lifecycle/lstar")
def get_lifecycle_lstar(request: Request):
    """Retired endpoint: 410 Gone with a pointer to /api/lifecycle/cases."""
    raise HTTPException(status_code=410, detail=_LIFECYCLE_GONE)


@app.get("/api/lifecycle/anchors")
def get_lifecycle_anchors(request: Request):
    """Retired endpoint: 410 Gone with a pointer to /api/lifecycle/cases."""
    raise HTTPException(status_code=410, detail=_LIFECYCLE_GONE)




@app.get("/api/triage-eval")
def api_triage_eval(
    model: str = Query("rf", description="rf or tree"),
    criterion: str = Query("entropy", description="gini, entropy, or log_loss"),
    no_agencies: bool = Query(False),
    seed: int = Query(42),
    test_size: float = Query(0.2, ge=0.05, le=0.45),
):
    """
    Run the same 80/20-style eval as scripts/verify/test_triage.py on the live DB,
    using train_triage_model.train_pipeline and rule-based triage labels.
    """
    try:
        import math

        import numpy as np
        from sklearn.metrics import accuracy_score, classification_report, confusion_matrix
        from sklearn.model_selection import train_test_split
        from train_triage_model import (
            cases_to_dataframe,
            make_labels,
            priority_scores_by_id,
            train_pipeline,
        )
    except ImportError as e:
        raise HTTPException(status_code=503, detail=f"Triage eval unavailable: {e}") from e

    if model not in ("rf", "tree"):
        raise HTTPException(status_code=400, detail="model must be rf or tree")
    if criterion not in ("gini", "entropy", "log_loss"):
        raise HTTPException(status_code=400, detail="criterion must be gini, entropy, or log_loss")

    current_count = cases_version()
    eval_ph = None
    if REDIS_AVAILABLE:
        eval_ph = _redis_cache_payload_hash(
            {
                "model": model,
                "criterion": criterion,
                "no_agencies": bool(no_agencies),
                "seed": int(seed),
                "test_size": float(test_size),
            }
        )
        eval_rk = get_cache_key("triage-eval", h=eval_ph, version=current_count)
        cached_eval = get_cached(eval_rk)
        if cached_eval is not None:
            return cached_eval

    cases = storage.get_all_cases(include_raw_data=False)
    min_cases = max(20, int(math.ceil(1.0 / test_size)) + 5)
    if len(cases) < min_cases:
        raise HTTPException(
            status_code=400,
            detail=f"Need at least {min_cases} cases for stratified split; found {len(cases)}",
        )

    use_agencies = not no_agencies
    id_to_score = priority_scores_by_id(cases)
    scores = np.array([id_to_score[c["id"]] for c in cases])
    y, class_names, bin_edges = make_labels(scores, n_bins=3)
    df = cases_to_dataframe(cases, include_agencies=use_agencies)
    X = df.drop(columns=["id"])

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=seed, stratify=y
    )

    pipe = train_pipeline(
        X_train,
        y_train,
        model,
        seed,
        use_agencies=use_agencies,
        criterion=criterion,
    )
    y_pred = pipe.predict(X_test)

    acc = float(accuracy_score(y_test, y_pred))
    cm = confusion_matrix(y_test, y_pred, labels=list(range(len(class_names))))
    report_dict = classification_report(
        y_test, y_pred, target_names=class_names, zero_division=0, output_dict=True
    )

    case_ids_by_tier: Dict[str, List[str]] = {name: [] for name in class_names}
    for i, c in enumerate(cases):
        tier = class_names[int(y[i])]
        cid = c.get("id")
        if cid is not None:
            case_ids_by_tier[tier].append(str(cid))
    for tier in case_ids_by_tier:
        case_ids_by_tier[tier] = sorted(case_ids_by_tier[tier])

    out: Dict[str, Any] = {
        "n_cases": len(cases),
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
        "accuracy": acc,
        "classification_report": report_dict,
        "confusion_matrix": cm.tolist(),
        "class_names": class_names,
        "bin_edges": bin_edges,
        "case_ids_by_tier": case_ids_by_tier,
        "model": model,
        "criterion": criterion,
        "use_agencies": use_agencies,
        "seed": seed,
        "test_size": test_size,
    }

    if REDIS_AVAILABLE and eval_ph is not None:
        set_cached(
            get_cache_key("triage-eval", h=eval_ph, version=current_count),
            out,
            ttl=86400,
        )
    return out


@app.get("/api/triage-model-corpus")
@limiter.limit("60/minute")
def api_triage_model_corpus(
    request: Request,
    facet_constraints: Optional[str] = Query(
        None,
        description='JSON object: { field_key: [allowed values, ...], ... }; any tag may match.',
    ),
):
    """
    Model-predicted tiers from the saved bundle over the live database (and optional
    facet filter). Does not read triage_corpus_predictions.json.
    """
    constraints = _parse_facet_constraints_param(facet_constraints)
    current_count = cases_version()
    rk = None
    if REDIS_AVAILABLE:
        ph = _redis_cache_payload_hash({"facet_constraints": facet_constraints or ""})
        rk = get_cache_key("triage-corpus", h=ph, version=current_count)
        cached = get_cached(rk)
        if cached is not None and cached.get("corpus_predictions_available"):
            return cached
    out = _triage_saved_bundle_corpus_live(constraints)
    if REDIS_AVAILABLE and rk and out.get("corpus_predictions_available"):
        set_cached(rk, out, ttl=3600)
    return out


class LiveTriageRequest(BaseModel):
    raw: str = Field("", description="Pasted batch text (Case 1 : … Case 2 : …)")


@app.post("/api/triage-live")
def api_triage_live(body: LiveTriageRequest):
    """
    Process pasted narratives through the normal extraction pipeline (in memory only),
    classify tiers with the saved triage bundle. Does not persist case text or features.
    """
    if not (body.raw or "").strip():
        raise HTTPException(status_code=400, detail="raw text is required")

    try:
        from caselinker.analysis.triage import run_live_triage
    except ImportError as e:
        raise HTTPException(status_code=503, detail=f"Live triage unavailable: {e}") from e

    try:
        out = run_live_triage(body.raw)
    except FileNotFoundError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        logger.exception("live triage failed")
        raise HTTPException(status_code=500, detail=str(e)) from e

    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("message", "empty_input"))

    return {
        "class_names": out["class_names"],
        "case_ids_by_tier": out["case_ids_by_tier"],
        "predictions": out["predictions"],
        "n_cases": out["n_cases"],
        "bundle_path": out.get("bundle_path"),
        "use_agencies": out.get("use_agencies"),
    }




# ---- Case Studies content + community notes ----------------------------------
# Content lives in data/case_studies.json (eras + studies). Community notes live
# in data/case_study_notes.json. Notes are best-effort persistence: on Railway's
# default ephemeral filesystem they reset on redeploy. Mount a volume at /data
# (or swap to the DB) for durable storage.

_PLATFORM_AFFORDANCE_EVIDENCE_PATH = Path(__file__).parent.parent / "ontology" / "platform_affordance_evidence" / "platform_affordance_evidence.json"
_PLATFORM_AFFORDANCE_EVIDENCE_VALID_TIERS = frozenset({"stated", "inferred", "named_only"})

_CASE_STUDIES_CONTENT_PATH = Path(__file__).parent.parent / "data" / "case_studies.json"
_CASE_STUDIES_NOTES_PATH = Path(__file__).parent.parent / "data" / "case_study_notes.json"
_CASE_STUDIES_NOTES_MAX_NAME = 80
_CASE_STUDIES_NOTES_MAX_TEXT = 1500


def _live_platform_affordance_corpus() -> Optional[Dict[str, Any]]:
    """Case count, extraction-run fingerprint, platform pairs and code versions for the served database.

    None means the comparison was not run. Callers must treat that as unverified,
    not as a match.
    """
    conn = None
    pooled = False
    try:
        if os.getenv("DATABASE_URL"):
            from caselinker.storage.storage_postgres import get_connection, return_connection

            conn = get_connection()
            pooled = True
            return read_live_identity(conn)
        from caselinker.storage.storage import get_connection

        conn = get_connection(str(storage.db_path))
        return read_live_identity(conn)
    except Exception:
        logger.exception("platform affordance corpus identity unavailable")
        return None
    finally:
        if conn is not None:
            try:
                if pooled:
                    from caselinker.storage.storage_postgres import return_connection

                    return_connection(conn)
                else:
                    conn.close()
            except Exception:
                logger.exception("platform affordance corpus connection close failed")


def _load_platform_affordance_evidence() -> Dict[str, Any]:
    if not _PLATFORM_AFFORDANCE_EVIDENCE_PATH.exists():
        raise HTTPException(status_code=404, detail="platform affordance evidence data not available")
    try:
        data = json.loads(read_utf8_text_file(_PLATFORM_AFFORDANCE_EVIDENCE_PATH))
    except (json.JSONDecodeError, OSError) as e:
        logger.exception("platform affordance evidence load failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to load platform affordance evidence")
    if not isinstance(data, dict) or not isinstance(data.get("records"), list):
        raise HTTPException(status_code=500, detail="Invalid platform affordance evidence format")
    return data


def _platform_affordance_evidence_resolve_platform_name(records: List[Dict[str, Any]], platform: str) -> Optional[str]:
    """Case-insensitive match to canonical platform label in evidence records."""
    needle = platform.strip().casefold()
    if not needle:
        return None
    for rec in records:
        label = rec.get("platform")
        if isinstance(label, str) and label.casefold() == needle:
            return label
    return None


def _platform_affordance_evidence_index(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_platform: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        plat = rec.get("platform")
        tier = rec.get("stated_vs_inferred")
        if not isinstance(plat, str) or not plat:
            continue
        if tier not in _PLATFORM_AFFORDANCE_EVIDENCE_VALID_TIERS:
            continue
        row = by_platform.get(plat)
        if row is None:
            row = {
                "platform": plat,
                "platform_type": rec.get("platform_type") or "",
                "case_count": 0,
                "tier_counts": {"stated": 0, "inferred": 0, "named_only": 0},
            }
            by_platform[plat] = row
        row["case_count"] += 1
        row["tier_counts"][tier] += 1

    platforms = sorted(by_platform.values(), key=lambda r: (-r["case_count"], r["platform"].casefold()))
    return {"platforms": platforms, "count": len(platforms)}


def _platform_affordance_evidence_cases(
    records: List[Dict[str, Any]],
    platform: str,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    canonical = _platform_affordance_evidence_resolve_platform_name(records, platform)
    if not canonical:
        raise HTTPException(status_code=404, detail=f"Unknown platform: {platform}")

    cases: List[Dict[str, Any]] = []
    for rec in records:
        if rec.get("platform") != canonical:
            continue
        rec_tier = rec.get("stated_vs_inferred")
        if rec_tier not in _PLATFORM_AFFORDANCE_EVIDENCE_VALID_TIERS:
            continue
        if tier and rec_tier != tier:
            continue
        cases.append(
            {
                "case_id": rec.get("case_id"),
                "tier": rec_tier,
                "evidence_quote": (rec.get("evidence_quote") or "").strip(),
            }
        )

    cases.sort(key=lambda c: (c.get("case_id") or ""))
    return {
        "platform": canonical,
        "platform_type": next(
            (r.get("platform_type") or "" for r in records if r.get("platform") == canonical),
            "",
        ),
        "case_count": len(cases),
        "cases": cases,
    }


def _load_case_studies_content() -> Dict[str, Any]:
    if not _CASE_STUDIES_CONTENT_PATH.exists():
        return {"version": 0, "eras": [], "case_studies": [], "default_google_form_url": ""}
    return json.loads(read_utf8_text_file(_CASE_STUDIES_CONTENT_PATH))


def _load_case_study_notes() -> List[Dict[str, Any]]:
    if not _CASE_STUDIES_NOTES_PATH.exists():
        return []
    try:
        data = json.loads(read_utf8_text_file(_CASE_STUDIES_NOTES_PATH))
        notes = data.get("notes", []) if isinstance(data, dict) else []
        return notes if isinstance(notes, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _save_case_study_notes(notes: List[Dict[str, Any]]) -> None:
    _CASE_STUDIES_NOTES_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "_note": "Community notes for case studies. Reset on Railway redeploy unless a persistent volume is mounted at /data.",
        "notes": notes,
    }
    with open(_CASE_STUDIES_NOTES_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


@app.get("/api/platform-affordance-evidence")
@limiter.limit("60/minute")
def api_platform_affordance_evidence(
    request: Request,
    platform: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    require_fresh: bool = Query(default=False),
):
    """Frozen platform affordance evidence index or cohort.

    ``require_fresh=true`` returns 409 when the snapshot is stale, unverified,
    over the db_gaps warning threshold, or under the coverage bar.
    """
    if tier is not None:
        tier_norm = tier.strip().lower()
        if tier_norm not in _PLATFORM_AFFORDANCE_EVIDENCE_VALID_TIERS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid tier; expected one of: {', '.join(sorted(_PLATFORM_AFFORDANCE_EVIDENCE_VALID_TIERS))}",
            )
        tier = tier_norm

    data = _load_platform_affordance_evidence()
    records = data.get("records") or []
    meta = data.get("_meta") or {}
    live = _live_platform_affordance_corpus()

    if platform is None or not platform.strip():
        payload = _platform_affordance_evidence_index(records)
    else:
        payload = _platform_affordance_evidence_cases(records, platform, tier)
        if tier:
            payload["tier"] = tier
    payload = with_snapshot_freshness(payload, meta, live)
    if require_fresh:
        reason = require_fresh_block(payload["freshness"])
        if reason:
            raise HTTPException(status_code=409, detail=reason)
    return payload


@app.get("/api/case-studies")
@limiter.limit("60/minute")
def api_case_studies_content(request: Request):
    """Return the case-studies content document (eras + studies)."""
    try:
        return _load_case_studies_content()
    except Exception as e:
        logger.exception("case-studies content load failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to load case studies content")


@app.get("/api/case-studies/notes/{case_id}")
@limiter.limit("120/minute")
def api_case_studies_notes_get(request: Request, case_id: str):
    """Return community notes for a single case study, oldest first."""
    notes = _load_case_study_notes()
    filtered = [n for n in notes if isinstance(n, dict) and n.get("case_id") == case_id]
    filtered.sort(key=lambda n: n.get("ts", ""))
    return {"case_id": case_id, "notes": filtered, "count": len(filtered)}


class CaseStudyNoteRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=200)
    text: str = Field(..., min_length=1, max_length=4000)


@app.post("/api/case-studies/notes/{case_id}")
@limiter.limit("6/minute")
def api_case_studies_notes_post(request: Request, case_id: str, body: CaseStudyNoteRequest):
    """Append a community note for a case study. Light validation; no auth."""
    content = _load_case_studies_content()
    valid_ids = {c.get("id") for c in content.get("case_studies", []) if isinstance(c, dict)}
    if case_id not in valid_ids:
        raise HTTPException(status_code=404, detail="Unknown case_id")

    name = (body.name or "").strip()[:_CASE_STUDIES_NOTES_MAX_NAME] or "Anonymous"
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Note text required")
    text = text[:_CASE_STUDIES_NOTES_MAX_TEXT]

    import uuid
    note = {
        "id": uuid.uuid4().hex,
        "case_id": case_id,
        "name": name,
        "text": text,
        "ts": datetime.utcnow().isoformat() + "Z",
    }
    notes = _load_case_study_notes()
    notes.append(note)
    try:
        _save_case_study_notes(notes)
    except OSError as e:
        logger.warning("case-studies notes persist failed: %s", e)
        raise HTTPException(status_code=500, detail="Failed to save note")
    return note




@app.get("/sources", response_class=HTMLResponse)
async def serve_sources():
    """Serve the HTML sources page"""
    html_path = Path(__file__).parent.parent / "visualization" / "sources.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Sources page not found</h1>", status_code=404)

@app.get("/audit", response_class=HTMLResponse)
async def serve_audit():
    """Serve the HTML audit page"""
    html_path = Path(__file__).parent.parent / "visualization" / "audit.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Audit page not found</h1>", status_code=404)


@app.get("/under-the-hood", response_class=HTMLResponse)
async def serve_under_the_hood():
    """Serve the HTML under-the-hood architecture page"""
    html_path = Path(__file__).parent.parent / "visualization" / "under-the-hood.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Under the Hood</h1><p>Page not found</p>", status_code=404)


@app.get("/explore", response_class=HTMLResponse)
async def serve_explore():
    """Walk a case graph by hand: case id or IRI → nodes → provenance → passages."""
    html_path = Path(__file__).parent.parent / "visualization" / "explore.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    return HTMLResponse(content="<h1>Explore</h1><p>Page not found</p>", status_code=404)


@app.get("/crash-course", response_class=HTMLResponse)
async def serve_crash_course():
    """Serve the crash-course briefing (slides + atlas). Linked from Under the Hood."""
    html_path = Path(__file__).parent.parent / "visualization" / "crash-course.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Crash course</h1><p>Page not found</p>", status_code=404)

@app.get("/patterns", response_class=HTMLResponse)
async def serve_patterns():
    """Serve the graph-first Patterns / ontology explorer."""
    html_path = Path(__file__).parent.parent / "visualization" / "patterns-graph.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    else:
        return HTMLResponse(content="<h1>Patterns page not found</h1>", status_code=404)


@app.get("/patterns/graph", response_class=HTMLResponse)
async def serve_patterns_graph():
    """Alias for the graph / ontology explorer (same as /patterns)."""
    return await serve_patterns()


@app.get("/patterns/questions/{question_id}", response_class=HTMLResponse)
async def serve_patterns_question(question_id: str):
    """
    Serve an interactive question findings page (Q1–Q3).

    Expected IDs:
      - q01 .. q03
      - q1  .. q3 (normalized to zero-padded)
    """
    q = (question_id or "").strip().lower()
    # Normalize q1 → q01 (and q001 → q01 if someone pastes it)
    if re.fullmatch(r"q\d{1,3}", q or ""):
        n = int(q[1:])
        q = f"q{n:02d}"

    if not re.fullmatch(r"q0[1-3]", q):
        return HTMLResponse(content="<h1>Question page not found</h1>", status_code=404)

    html_path = Path(__file__).parent.parent / "visualization" / "questions" / f"{q}.html"
    if html_path.exists():
        return HTMLResponse(content=read_utf8_text_file(html_path))
    return HTMLResponse(content="<h1>Question page not found</h1>", status_code=404)


_viz_assets = Path(__file__).resolve().parent.parent / "visualization" / "assets"
if _viz_assets.is_dir():
    app.mount("/viz-assets", StaticFiles(directory=str(_viz_assets)), name="viz_assets")

# Serve ontology/graph_output/ (staging root + universe/ + big_bang/ + analysis/).
# Find/load/compare use staging (pool=full, ~10k). Secret merge modes use subdirs.
_graph_output = Path(__file__).resolve().parent.parent / "ontology" / "graph_output"
_graph_output.mkdir(parents=True, exist_ok=True)
app.mount(
    "/ontology/graph_output",
    StaticFiles(directory=str(_graph_output)),
    name="graph_output",
)

# Serve ontology/question_data/ JSON files for interactive question pages.
_question_data = Path(__file__).resolve().parent.parent / "ontology" / "question_data"
if _question_data.is_dir():
    app.mount(
        "/ontology/question_data",
        StaticFiles(directory=str(_question_data)),
        name="question_data",
    )

# Platform affordance evidence: only the two files the pages fetch. The directory also holds the
# builder, candidates and the AfH manifest (with a local corpus snapshot), which are not served.
_platform_affordance_evidence_data = Path(__file__).resolve().parent.parent / "ontology" / "platform_affordance_evidence"
_PLATFORM_AFFORDANCE_EVIDENCE_PUBLIC_FILES = frozenset({
    "platform_affordance_evidence.json",
    "platform_affordance_evidence_afh-2.0.json",       # numbers/platform_map.py: the AfH 2.0 release, case ids only
    "platform_affordance_evidence_harm_analysis.json",
})


@app.api_route("/ontology/platform-affordance-evidence/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def platform_affordance_evidence_file(name: str):
    path = _platform_affordance_evidence_data / name
    if name not in _PLATFORM_AFFORDANCE_EVIDENCE_PUBLIC_FILES or not path.is_file():
        raise HTTPException(status_code=404, detail="Not Found")
    return FileResponse(str(path), media_type="application/json")

# Q02 lifecycle table: q2_evidence.json, q2_lifecycle.json (manual pathway synthesis).
_q2_data = Path(__file__).resolve().parent.parent / "ontology" / "q2"
if _q2_data.is_dir():
    app.mount(
        "/ontology/q2",
        StaticFiles(directory=str(_q2_data)),
        name="q2_data",
    )

# Q03 intervention table: q3_evidence.json, q3_interventions.json (manual leverage synthesis).
_q3_data = Path(__file__).resolve().parent.parent / "ontology" / "q3"
if _q3_data.is_dir():
    app.mount(
        "/ontology/q3",
        StaticFiles(directory=str(_q3_data)),
        name="q3_data",
    )

_ontology_dir = Path(__file__).resolve().parent.parent / "ontology"
_q_results_path = _ontology_dir / "q_results.json"
if _q_results_path.is_file():

    @app.get("/ontology/q_results.json")
    def serve_q_results():
        return FileResponse(str(_q_results_path), media_type="application/json")

def _compare_pool_id_order() -> List[str]:
    """Stratified 200 ids for Patterns demo chips (from select_cases.py output)."""
    p = _ontology_dir / "pools" / "selected_200_ids.txt"
    if not p.is_file():
        return []
    return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _graph_pool_subdir(pool: str) -> Optional[str]:
    """Filesystem subdir under graph_output/ for a Patterns pool.

    ``full`` is the staging root (``graph_output/*.jsonld``) — not a subdir.
    """
    p = (pool or "compare").strip().lower()
    if p == "full":
        return None
    if p == "compare":
        return "universe"
    if p in ("all", "big_bang"):
        return "big_bang"
    if p == "universe":
        return "universe"
    if p == "analysis":
        return "analysis"
    raise ValueError(f"unknown graph pool: {pool}")


_ontology_entries_mem: Dict[str, Dict[str, Any]] = {}


def _ontology_graph_case_entries(
    pool: str = "all",
) -> Dict[str, Dict[str, Any]]:
    """case_id -> {case_id, path, ttl_path} for graphs in the pool directory."""
    by_id: Dict[str, Dict[str, Any]] = {}
    subdir = _graph_pool_subdir(pool)
    if subdir is None:
        scan_dir = _graph_output
        url_prefix = "/ontology/graph_output"
    else:
        scan_dir = _graph_output / subdir
        url_prefix = f"/ontology/graph_output/{subdir}"
    if not scan_dir.is_dir():
        return by_id
    # Assume paired .ttl next to each .jsonld (avoids thousands of exists() stats on Railway FS).
    # Non-recursive: staging root only — never walk universe/big_bang/analysis.
    for entry in scan_dir.glob("*.jsonld"):
        case_id = entry.stem
        by_id[case_id] = {
            "case_id": case_id,
            "path": f"{url_prefix}/{entry.name}",
            "ttl_path": f"{url_prefix}/{case_id}.ttl",
        }
    return by_id


def _ontology_graph_case_entries_cached(pool: str) -> Dict[str, Dict[str, Any]]:
    """Process-local catalog cache — Railway graph_output walks are multi-second."""
    pool_norm = (pool or "all").strip().lower()
    hit = _ontology_entries_mem.get(pool_norm)
    if isinstance(hit, dict):
        return hit
    built = _ontology_graph_case_entries(pool_norm)
    _ontology_entries_mem[pool_norm] = built
    return built


def _universe_graph_count() -> int:
    d = _graph_output / "universe"
    return len(list(d.glob("*.jsonld"))) if d.is_dir() else 0


def _staging_graph_count() -> int:
    """Mapped press-release graphs at graph_output/*.jsonld (full Oxigraph corpus)."""
    if not _graph_output.is_dir():
        return 0
    return len(list(_graph_output.glob("*.jsonld")))


@app.get("/api/ontology/cases")
def api_ontology_cases(
    pool: str = Query(
        "compare",
        description="compare | full (staging ~10k) | all (Big Bang) | universe | analysis",
    ),
):
    """
    Patterns graph case catalog (metadata only — no JSON-LD bodies).

    - pool=compare (default): up to 200 curated cases with graphs in graph_output/universe/
    - pool=full: every staging graph at graph_output/*.jsonld (~10k; Find/load paths)
    - pool=all: Big Bang half-sample at graph_output/big_bang/
    - pool=universe: every graph in graph_output/universe/
    - pool=analysis: analysis_ids.txt cases in graph_output/analysis/ (MCP/research cohorts)
    """
    from fastapi.responses import JSONResponse

    pool_norm = (pool or "compare").strip().lower()
    if pool_norm not in ("compare", "full", "all", "universe", "analysis"):
        raise HTTPException(
            status_code=400,
            detail="pool must be 'compare', 'full', 'all', 'universe', or 'analysis'",
        )

    if pool_norm == "compare" and pool_norm in _ontology_catalog_mem:
        payload = _ontology_catalog_mem[pool_norm]
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    from caselinker.graphs.merge_graph_cache import graph_dir_for_pool, graph_manifest  # noqa: E402

    staging_total = _staging_graph_count()
    universe_total = _universe_graph_count()

    if pool_norm == "compare":
        manifest = graph_manifest(graph_dir_for_pool("compare"))
        redis_key = get_cache_key("ontology_catalog", pool="compare", manifest=manifest)
        redis_hit = get_cached(redis_key)
        if isinstance(redis_hit, dict) and redis_hit.get("graph_manifest") == manifest:
            # Refresh corpus_total without invalidating the curated chip list.
            redis_hit = dict(redis_hit)
            redis_hit["corpus_total"] = staging_total or redis_hit.get("corpus_total") or universe_total
            redis_hit["universe_total"] = universe_total
            _ontology_catalog_mem["compare"] = redis_hit
            return JSONResponse(
                content=redis_hit,
                headers={"Cache-Control": "public, max-age=3600"},
            )
        graphs = _ontology_graph_case_entries("compare")
        compare_ids = _compare_pool_id_order()
        cases = [graphs[cid] for cid in compare_ids if cid in graphs]
        payload = {
            "pool": "compare",
            "cases": cases,
            "corpus_total": staging_total or universe_total,
            "universe_total": universe_total,
            "compare_pool_size": len(cases),
            "graph_manifest": manifest,
        }
        _ontology_catalog_mem["compare"] = payload
        set_cached(
            get_cache_key("ontology_catalog", pool="compare", manifest=manifest),
            payload,
            ttl=86400 * 7,
        )
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    if pool_norm == "full":
        if "full" in _ontology_catalog_mem:
            return JSONResponse(
                content=_ontology_catalog_mem["full"],
                headers={"Cache-Control": "public, max-age=300"},
            )
        graphs = _ontology_graph_case_entries_cached("full")
        cases = sorted(graphs.values(), key=lambda r: r["case_id"])
        payload = {
            "pool": "full",
            "cases": cases,
            "corpus_total": len(cases),
            "universe_total": universe_total,
            "graph_manifest": f"staging:{len(cases)}",
        }
        _ontology_catalog_mem["full"] = payload
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "public, max-age=300"},
        )

    if pool_norm in ("all", "universe", "analysis"):
        scan_pool = (
            "all" if pool_norm == "all"
            else "analysis" if pool_norm == "analysis"
            else "universe"
        )
        manifest = graph_manifest(graph_dir_for_pool(scan_pool))
        graphs = _ontology_graph_case_entries(scan_pool)
        cases = sorted(graphs.values(), key=lambda r: r["case_id"])
        payload = {
            "pool": pool_norm,
            "cases": cases,
            "corpus_total": staging_total or universe_total,
            "universe_total": universe_total,
            "graph_manifest": manifest,
        }
        if pool_norm == "analysis":
            payload["analysis_pool_size"] = len(cases)
        if pool_norm == "all":
            payload["big_bang_pool_size"] = len(cases)
        if pool_norm == "universe":
            payload["universe_pool_size"] = len(cases)
        return JSONResponse(
            content=payload,
            headers={"Cache-Control": "public, max-age=300"},
        )

    raise HTTPException(status_code=400, detail=f"unknown pool: {pool_norm}")


_PACER_CASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
_pacer_investigation_mem: Dict[str, List[Dict[str, Any]]] = {}


def _pacer_local_type(value: Any) -> str:
    s = str(value or "")
    if "://" not in s and ":" in s:
        s = s.rsplit(":", 1)[-1]
    if "#" in s:
        s = s.rsplit("#", 1)[-1]
    if "/" in s:
        s = s.rsplit("/", 1)[-1]
    return s


def _pacer_literal(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        raw = value.get("@value")
        return str(raw).strip() if raw is not None else ""
    if isinstance(value, list):
        for item in value:
            text = _pacer_literal(item)
            if text:
                return text
    return ""


_INVESTIGATION_SKIP = {
    "Relationship", "UcoObject", "ObservableObject", "ProvenanceRecord", "FunctionalComplex",
}


def _investigation_row(case_id: str, path: str, file: Path, kind: str) -> Dict[str, Any]:
    """What the graph page searches a PACER graph by: its classes, agencies and labels."""
    try:
        doc = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        doc = {}
    classes: set = set()
    agencies: set = set()
    text_bits = [case_id]
    for node in (doc.get("@graph") or [] if isinstance(doc, dict) else doc):
        if not isinstance(node, dict):
            continue
        types = node.get("@type")
        local = {_pacer_local_type(typ) for typ in (types if isinstance(types, list) else [types])} - _INVESTIGATION_SKIP - {""}
        classes |= local
        name = _pacer_literal(node.get("uco-core:name") or node.get("http://www.w3.org/2000/01/rdf-schema#label"))
        if name:
            text_bits.append(name)
            if any(t == "Organization" or t.endswith("Agency") for t in local):
                agencies.add(name)
    return {
        "id": case_id, "kind": kind, "path": path, "label": case_id, "classes": sorted(classes), "agencies": sorted(agencies),
        "search_text": " ".join(text_bits).casefold(),
    }


def _pacer_investigations(root: Optional[Path], case_ids: List[str]) -> List[Dict[str, Any]]:
    """Catalog rows the graph page opens: a graph per court case, then the coded events of each released case."""
    court = [(cid, meta["path"], _graph_output / f"{cid}.jsonld", "court case")
             for cid, meta in sorted(_ontology_graph_case_entries_cached("full").items()) if cid.startswith(COURT_ID_PREFIX)]
    coded = [(cid, f"/api/ontology/pacer/{cid}.evidence.jsonld", root / "graphs" / f"{cid}.evidence.jsonld", "coded events")
             for cid in case_ids] if root else []
    files = [(row, row[2].stat().st_mtime_ns) for row in court + coded if row[2].is_file()]
    key = hashlib.sha256(repr([(row[0], row[1], at) for row, at in files]).encode()).hexdigest()
    if key not in _pacer_investigation_mem:
        _pacer_investigation_mem.clear()
        _pacer_investigation_mem[key] = [_investigation_row(*row) for row, _at in files]
    return _pacer_investigation_mem[key]


@app.get("/api/ontology/pacer/{case_id}.evidence.jsonld")
def api_ontology_pacer_evidence(case_id: str):
    """The evidence graph for one released PACER case, the document the graph page draws."""
    if not _PACER_CASE_ID.fullmatch(case_id):
        raise HTTPException(status_code=404, detail="unknown case")
    from state_machines.trajectories.payload import release_dir

    root = release_dir()
    if root is None:
        raise HTTPException(status_code=404, detail="no PACER release")
    graphs = (root / "graphs").resolve()
    path = (graphs / f"{case_id}.evidence.jsonld").resolve()
    if graphs not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="no evidence graph")
    return FileResponse(str(path), media_type="application/ld+json")


@app.get("/api/ontology/pacer")
def api_ontology_pacer():
    """
    The current PACER graph release: one entry per case with its named graphs
    (urn:caselinker:pacer:<case_id>:evidence, :trajectories and, where the release has them, :observations), review mode, SHACL conformance and
    review status, read from the release manifest (state_machines/graphs/release.py).
    ``investigations`` lists every graph the page can open, the graphs of ingested court cases first.
    """
    from fastapi.responses import JSONResponse
    from state_machines.trajectories.payload import release_dir

    root = release_dir()
    if root is None:
        return JSONResponse(content={"release": None, "cases": [], "n": 0, "investigations": _pacer_investigations(None, [])},
                            headers={"Cache-Control": "public, max-age=300"})
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    # Only graphs a store holds: an empty trajectory or observation graph is not loaded.
    cases = [{"case_id": c["case_id"],
              "graphs": {k: v["iri"] for k, v in c["graphs"].items() if 0 not in (v.get("chains"), v.get("observations"))},
              "shacl": c["shacl"]["conformance"], "review": c["review"]} for c in manifest["cases"]]
    return JSONResponse(
        content={"release": manifest["release_id"], "adjudicated": manifest["adjudicated"],
                 "review_mode": manifest.get("review_mode") or ("adjudicated" if manifest["adjudicated"] else "preview"),
                 "schema_version": manifest["schema_version"], "cases": cases, "n": len(cases),
                 "investigations": _pacer_investigations(root, [c["case_id"] for c in cases]),
                 "release_graph": f"urn:caselinker:pacer-release:{manifest['release_id']}",
                 "note": "Query these named graphs through /sparql; the release graph states how their acts were published."},
        headers={"Cache-Control": "public, max-age=600"},
    )


_ontology_catalog_mem: Dict[str, Any] = {}
_ontology_merged_mem: Dict[str, Dict[str, Any]] = {}


@app.get("/api/ontology/merged")
def api_ontology_merged(
    pool: str = Query("compare", description="compare | all | universe | analysis"),
):
    """
    Pre-merged flat RDF nodes for Patterns (Redis + disk + in-process cache).

    After graph_output changes, manifest rotates and cache rebuilds on first request.
    ``pool=full`` is not supported (too large); Find/load merges client-side up to 2000.
    """
    pool_norm = (pool or "compare").strip().lower()
    if pool_norm not in ("compare", "all", "universe", "analysis"):
        raise HTTPException(
            status_code=400,
            detail="pool must be 'compare', 'all', 'universe', or 'analysis'",
        )

    mem_key = pool_norm
    if mem_key in _ontology_merged_mem:
        out = dict(_ontology_merged_mem[mem_key])
        out["cache"] = "memory"
        return out

    ontology_dir = Path(__file__).resolve().parent.parent / "ontology"
    from caselinker.graphs.merge_graph_cache import get_or_build_merged  # noqa: E402

    try:
        payload = get_or_build_merged(
            pool_norm,
            redis_get=get_cached,
            redis_set=lambda k, v, ttl=604800: set_cached(k, v, ttl=ttl),
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    # Slim response for Redis round-trips; full flat_nodes always returned to client
    _ontology_merged_mem[mem_key] = payload
    return {
        "pool": payload.get("pool"),
        "manifest": payload.get("manifest"),
        "n_cases": payload.get("n_cases"),
        "n_nodes": payload.get("n_nodes"),
        "flat_nodes": payload.get("flat_nodes"),
        "cache": payload.get("cache"),
    }


def _ontology_lookup_text(value: Any) -> str:
    """Return a compact searchable representation of a JSON-LD value."""
    if isinstance(value, dict):
        return " ".join(_ontology_lookup_text(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_ontology_lookup_text(v) for v in value)
    return str(value or "")


def _ontology_parse_list_field(field: Any) -> list:
    if isinstance(field, str):
        try:
            field = json.loads(field)
        except Exception:
            return []
    return field if isinstance(field, list) else []


def _ontology_local_types(node: Dict[str, Any]) -> list:
    types = node.get("@type") or []
    if not isinstance(types, list):
        types = [types]
    return [str(t).rsplit("#", 1)[-1].rsplit("/", 1)[-1] for t in types if t]


_ontology_class_facet_mem: Dict[str, Any] = {}
_ontology_class_index_mem: Dict[str, Any] = {}
_ontology_feature_rows_mem: Optional[List[Dict[str, Any]]] = None
_ontology_feature_rows_count: int = -1


def _ontology_feature_rows_cached() -> List[Dict[str, Any]]:
    """Lean id/platform/agency rows; invalidated when corpus case count changes."""
    global _ontology_feature_rows_mem, _ontology_feature_rows_count
    count = scope_version()
    if (
        _ontology_feature_rows_mem is not None
        and _ontology_feature_rows_count == count
    ):
        return _ontology_feature_rows_mem
    getter = getattr(storage, "get_ontology_lookup_rows", None)
    if callable(getter):
        rows = (getter() or []) + storage.get_document_cases()
    else:
        # Fallback for older storage builds: still better than full get_all_cases path
        # when demographics joins dominate, but prefer the lean method.
        rows = []
        for case in storage.get_all_cases(include_raw_data=False) or []:
            rows.append(
                {
                    "id": case.get("id"),
                    "source": case.get("source") or "",
                    "platforms_used": _ontology_parse_list_field(case.get("platforms_used")),
                    "agencies_involved": _ontology_parse_list_field(
                        case.get("agencies_involved")
                    ),
                    "organizations": _ontology_parse_list_field(case.get("organizations")),
                }
            )
    _ontology_feature_rows_mem = rows
    _ontology_feature_rows_count = count
    return rows


def _ontology_class_index_cached(pool_norm: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build class facets + type→case_ids (+ shared cases) once per merged manifest.
    Avoids rescanning flat_nodes on every class_name lookup.
    """
    manifest = payload.get("manifest") or ""
    mem_key = f"{pool_norm}:{manifest}"
    hit = _ontology_class_index_mem.get(mem_key)
    if isinstance(hit, dict) and "by_class" in hit:
        return hit

    class_facets: Dict[str, int] = {}
    by_class: Dict[str, set] = {}
    shared_cases: set = set()
    for node in payload.get("flat_nodes") or []:
        local_types = _ontology_local_types(node)
        case_ids = [str(cid) for cid in (node.get("_cases") or []) if cid]
        if node.get("_isShared"):
            shared_cases.update(case_ids)
        for item in set(local_types):
            class_facets[item] = class_facets.get(item, 0) + 1
            key = item.casefold()
            bucket = by_class.get(key)
            if bucket is None:
                bucket = set()
                by_class[key] = bucket
            bucket.update(case_ids)

    facets_out = [
        {"name": name, "count": count}
        for name, count in sorted(class_facets.items(), key=lambda x: (-x[1], x[0]))[:150]
    ]
    out = {
        "facets": facets_out,
        "by_class": by_class,
        "shared_cases": shared_cases,
    }
    _ontology_class_index_mem[mem_key] = out
    _ontology_class_facet_mem[mem_key] = facets_out
    return out


def _ontology_merged_for_lookup(pool_norm: str) -> Dict[str, Any]:
    """Prefer in-process merged payload; fall back to disk/redis/build."""
    # pool=full has no pre-merged payload — borrow universe facets/index.
    merge_pool = "universe" if pool_norm == "full" else pool_norm
    mem = _ontology_merged_mem.get(merge_pool)
    if isinstance(mem, dict) and mem.get("flat_nodes") is not None:
        return mem
    from caselinker.graphs.merge_graph_cache import get_or_build_merged  # noqa: E402
    payload = get_or_build_merged(
        merge_pool,
        redis_get=get_cached,
        redis_set=lambda k, v, ttl=604800: set_cached(k, v, ttl=ttl),
    )
    _ontology_merged_mem[merge_pool] = payload
    return payload


def _ontology_class_case_ids_via_sparql(
    class_token: str,
) -> tuple[Optional[set[str]], bool]:
    """Resolve case IDs with a given CAC/UCO type from Oxigraph (full corpus).

    Returns ``(ids, waking)``. ``waking`` means the store was asleep after one
    retry — callers must surface the wake envelope instead of an empty result.
    ``(None, False)`` keeps the previous local-index fallback.
    """
    oxi = os.environ.get("OXIGRAPH_URL", "").strip().rstrip("/")
    if not oxi or not class_token:
        return None, False
    local = class_token.rsplit("#", 1)[-1].rsplit("/", 1)[-1].strip()
    if not local or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", local):
        return None, False
    query = (
        "PREFIX dcterms: <http://purl.org/dc/terms/>\n"
        "PREFIX cac: <https://cacontology.projectvic.org#>\n"
        "SELECT DISTINCT ?id WHERE {\n"
        "  GRAPH ?g {\n"
        "    ?inv a cac:CACInvestigation ;\n"
        "         dcterms:identifier ?id .\n"
        "    ?s a ?type .\n"
        f'    FILTER(STRENDS(STR(?type), "#{local}") || STRENDS(STR(?type), "/{local}"))\n'
        "  }\n"
        "}\n"
    )

    def _post():
        return requests.post(
            f"{oxi}/query",
            data={"query": query},
            headers={"Accept": "application/sparql-results+json"},
            timeout=(5, 20),
        )

    try:
        kind, resp = query_once_then_retry(_post, sleep=time.sleep)
    except Exception:
        return None, False
    if kind == "waking":
        return None, True
    if kind != "ok" or resp is None or resp.status_code >= 400:
        return None, False
    try:
        payload = resp.json()
    except Exception:
        return None, False
    bindings = (payload.get("results") or {}).get("bindings") or []
    out: set[str] = set()
    for row in bindings:
        cell = row.get("id") or {}
        val = cell.get("value")
        if val:
            out.add(str(val))
    return out, False


def _ontology_lookup_waking(pool_norm: str, class_facets: list) -> JSONResponse:
    """Normal lookup shape plus the agent-facing wake envelope."""
    body = {
        "pool": pool_norm,
        "matched_case_count": 0,
        "cases": [],
        "class_facets": class_facets,
    }
    body.update(waking_envelope())
    return JSONResponse(body, headers=waking_headers())


@app.get("/api/ontology/lookup")
def api_ontology_lookup(
    q: str = Query("", max_length=160),
    platform: str = Query("", max_length=120),
    agency: str = Query("", max_length=160),
    class_name: str = Query("", max_length=120),
    shared_only: bool = Query(False),
    pool: str = Query("full"),
    limit: int = Query(120, ge=1, le=2000),
    scope: CorpusScope = Query("all", description="all | press | pacer"),
):
    """
    Case lookup for Ontology & Graphs.

    ``scope`` keeps to press releases or to court cases (PACER).

    Default ``pool=full`` searches every staging graph (``graph_output/*.jsonld``).
    Platform / agency / free-text ``q`` filter lean stored features.
    ``class_name`` on pool=full prefers Oxigraph SPARQL; other pools use merged indexes.
    Secret merge pools (universe / all / analysis) remain available for Big Bang modes.
    """
    pool_norm = (pool or "full").strip().lower()
    if pool_norm not in ("compare", "full", "all", "universe", "analysis"):
        raise HTTPException(status_code=400, detail="unknown graph pool")

    plat = (platform or "").strip().casefold()
    ag = (agency or "").strip().casefold()
    query = (q or "").strip().casefold()
    class_raw = (class_name or "").strip()
    wanted_class = class_raw.casefold()

    entries = _ontology_graph_case_entries_cached(
        "all" if pool_norm == "all" else pool_norm
    )
    if pool_norm == "compare":
        compare_ids = set(_compare_pool_id_order())
        entries = {cid: meta for cid, meta in entries.items() if cid in compare_ids}
    if scope != "all":
        entries = {cid: meta for cid, meta in entries.items() if cid.startswith(COURT_ID_PREFIX) == (scope == "pacer")}

    matched_cases: Optional[set[str]] = None
    need_feature_filter = bool(plat or ag or query)

    if need_feature_filter:
        feature_hits: set[str] = set()
        for case in _ontology_feature_rows_cached():
            cid = case.get("id")
            if not cid or cid not in entries:
                continue
            platforms = [
                str(p).casefold()
                for p in _ontology_parse_list_field(case.get("platforms_used"))
                if p
            ]
            agencies = [
                str(a).casefold()
                for a in _ontology_parse_list_field(case.get("agencies_involved"))
                if a
            ]
            organizations = [
                str(o).casefold()
                for o in _ontology_parse_list_field(case.get("organizations"))
                if o
            ]
            agency_blob = agencies + organizations
            if plat and not any(plat in p for p in platforms):
                continue
            if ag and not any(ag in a for a in agency_blob):
                continue
            if query:
                hay = " ".join(
                    [
                        str(cid).casefold(),
                        str(case.get("source") or "").casefold(),
                        " ".join(platforms),
                        " ".join(agency_blob),
                    ]
                )
                if query not in hay:
                    continue
            feature_hits.add(str(cid))
        # Staging ID substring match even when lean feature rows omit a case.
        if query:
            for cid in entries:
                if query in str(cid).casefold():
                    feature_hits.add(str(cid))
        matched_cases = feature_hits

    class_facets: list = []
    # Facets always come from a mergeable pool (universe when pool=full).
    facet_pool = "universe" if pool_norm == "full" else pool_norm
    index: Optional[Dict[str, Any]] = None
    try:
        payload = _ontology_merged_for_lookup(facet_pool)
        index = _ontology_class_index_cached(facet_pool, payload)
        class_facets = index["facets"]
    except Exception:
        for key, facets in _ontology_class_facet_mem.items():
            if key.startswith(f"{facet_pool}:") and isinstance(facets, list):
                class_facets = facets
                break
        if not class_facets:
            for facets in _ontology_class_facet_mem.values():
                if isinstance(facets, list) and facets:
                    class_facets = facets
                    break

    if wanted_class or shared_only:
        graph_hits: Optional[set[str]] = None
        if pool_norm == "full" and class_raw and not shared_only:
            graph_hits, oxigraph_waking = _ontology_class_case_ids_via_sparql(class_raw)
            if oxigraph_waking:
                return _ontology_lookup_waking(pool_norm, class_facets)
        if graph_hits is None:
            if index is None:
                try:
                    payload = _ontology_merged_for_lookup(facet_pool)
                    index = _ontology_class_index_cached(facet_pool, payload)
                    class_facets = index["facets"]
                except Exception as exc:
                    raise HTTPException(status_code=500, detail=str(exc)) from exc
            if wanted_class and shared_only:
                graph_hits = index["by_class"].get(wanted_class, set()) & index["shared_cases"]
            elif wanted_class:
                graph_hits = set(index["by_class"].get(wanted_class, set()))
            else:
                graph_hits = set(index["shared_cases"])
        matched_cases = graph_hits if matched_cases is None else (matched_cases & graph_hits)

    if matched_cases is None:
        matched_cases = set(entries.keys())

    def _lookup_rank(cid: str) -> tuple:
        c = str(cid).casefold()
        if query:
            if c.startswith(query):
                return (0, c)
            if query in c:
                return (1, c)
            return (2, c)
        return (0, c)

    ordered = sorted(
        (cid for cid in matched_cases if cid in entries),
        key=_lookup_rank,
    )
    return {
        "pool": pool_norm,
        "matched_case_count": len(ordered),
        "cases": [entries[cid] for cid in ordered[:limit]],
        "class_facets": class_facets,
    }


@app.post("/api/ontology/cache/warm")
def api_ontology_cache_warm(
    pool: str = Query("all", description="compare, all, universe, analysis, or both (all four)"),
):
    """Rebuild merged graph disk/redis caches (run after batch graph generation)."""
    global _ontology_feature_rows_mem, _ontology_feature_rows_count
    ontology_dir = Path(__file__).resolve().parent.parent / "ontology"
    from caselinker.graphs.merge_graph_cache import get_or_build_merged, warm_all_caches  # noqa: E402

    _ontology_catalog_mem.clear()
    _ontology_merged_mem.clear()
    _ontology_class_facet_mem.clear()
    _ontology_class_index_mem.clear()
    _ontology_entries_mem.clear()
    _ontology_feature_rows_mem = None
    _ontology_feature_rows_count = -1
    pool_arg = pool.strip().lower()
    pools = (
        ["compare", "all", "universe", "analysis"]
        if pool_arg == "both"
        else [pool_arg]
    )
    results = []
    for p in pools:
        if p not in ("compare", "all", "universe", "analysis"):
            continue
        payload = get_or_build_merged(
            p,
            redis_get=get_cached,
            redis_set=lambda k, v, ttl=604800: set_cached(k, v, ttl=ttl),
        )
        # Keep lookup class index warm after rebuild.
        _ontology_merged_mem[p] = payload
        _ontology_class_index_cached(p, payload)
        results.append(
            {
                "pool": p,
                "n_cases": payload.get("n_cases"),
                "n_nodes": payload.get("n_nodes"),
                "cache": payload.get("cache"),
            }
        )
    return {"warmed": results}


_OXIGRAPH_URL = os.environ.get("OXIGRAPH_URL", "").strip().rstrip("/")
_SPARQL_HTTP_TIMEOUT_S = float(os.environ.get("SPARQL_HTTP_TIMEOUT_S", "32"))
_SPARQL_OXIGRAPH_CONCURRENCY = max(1, int(os.environ.get("SPARQL_OXIGRAPH_CONCURRENCY", "2")))
_SPARQL_OXIGRAPH_QUEUE_S = float(os.environ.get("SPARQL_OXIGRAPH_QUEUE_S", "5"))
_OXIGRAPH_SEM: Optional[asyncio.Semaphore] = None


def _oxigraph_sem() -> asyncio.Semaphore:
    global _OXIGRAPH_SEM
    if _OXIGRAPH_SEM is None:
        _OXIGRAPH_SEM = asyncio.Semaphore(_SPARQL_OXIGRAPH_CONCURRENCY)
    return _OXIGRAPH_SEM


def _sparql_query_log_fields(query_text: str) -> tuple[str, str]:
    digest = hashlib.sha256(query_text.encode("utf-8", errors="replace")).hexdigest()
    preview = " ".join(query_text.split())[:200]
    return digest, preview


async def _wait_oxigraph_slot(request: Request) -> str:
    """Acquire an Oxigraph slot, or 'busy' / 'disconnected' if not."""
    sem = _oxigraph_sem()
    deadline = time.monotonic() + _SPARQL_OXIGRAPH_QUEUE_S
    while True:
        if await request.is_disconnected():
            return "disconnected"
        try:
            await asyncio.wait_for(sem.acquire(), timeout=0.05)
            return "acquired"
        except asyncio.TimeoutError:
            if time.monotonic() >= deadline:
                return "busy"


async def _watch_client_disconnect(request: Request) -> None:
    """Block until the HTTP client hangs up.

    Starlette's is_disconnected() polls receive() under a cancelled cancel
    scope, which misses disconnects that arrive later. After the SPARQL body
    is consumed, the next ASGI message is http.disconnect — await it.
    """
    while True:
        message = await request._receive()
        if message.get("type") == "http.disconnect":
            return


async def _post_oxigraph_cancellable(
    request: Request,
    *,
    url: str,
    query: str,
    accept: str,
    digest: str,
) -> Optional[httpx.Response]:
    """POST to Oxigraph; cancel immediately if the client hangs up.

    Returns None when the client disconnected (upstream call cancelled).
    """
    timeout = httpx.Timeout(_SPARQL_HTTP_TIMEOUT_S, connect=5.0)

    async def _post(client: httpx.AsyncClient) -> httpx.Response:
        return await client.post(
            url,
            content=query.encode("utf-8"),
            headers={
                "Content-Type": "application/sparql-query",
                "Accept": accept,
            },
        )

    async with httpx.AsyncClient(timeout=timeout) as client:
        post_task = asyncio.create_task(_post(client))
        disc_task = asyncio.create_task(_watch_client_disconnect(request))
        done, _pending = await asyncio.wait(
            {post_task, disc_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if disc_task in done and not post_task.done():
            post_task.cancel()
            await client.aclose()
            try:
                await post_task
            except (asyncio.CancelledError, httpx.RequestError):
                pass
            logger.info("SPARQL cancelled (client disconnect) sha256=%s", digest)
            return None
        disc_task.cancel()
        try:
            await disc_task
        except asyncio.CancelledError:
            pass
        return await post_task



async def _sparql_query_from_request(request: Request) -> str:
    """Read a SPARQL 1.1 Protocol query from GET or POST; reject Update payloads."""
    if request.query_params.get("update"):
        raise HTTPException(
            status_code=405,
            detail="SPARQL Update is not allowed on this endpoint.",
        )
    if request.method == "GET":
        query = request.query_params.get("query")
        if not query or not str(query).strip():
            raise HTTPException(status_code=400, detail="Missing query parameter.")
        return str(query)

    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type == "application/sparql-update":
        raise HTTPException(
            status_code=405,
            detail="SPARQL Update is not allowed on this endpoint.",
        )
    if content_type == "application/sparql-query":
        raw = (await request.body()).decode("utf-8", errors="replace")
        if not raw.strip():
            raise HTTPException(status_code=400, detail="Missing SPARQL query.")
        return raw

    form = await request.form()
    if form.get("update"):
        raise HTTPException(
            status_code=405,
            detail="SPARQL Update is not allowed on this endpoint.",
        )
    query = form.get("query")
    if not query or not str(query).strip():
        raise HTTPException(
            status_code=400,
            detail="Missing SPARQL query (POST application/sparql-query or form field query=).",
        )
    return str(query)


@app.api_route(
    "/sparql",
    methods=["GET", "POST"],
    tags=["SPARQL"],
    summary="SPARQL 1.1 Query (public)",
)
@limiter.limit("30/minute")
async def sparql_query(request: Request):
    """Public SPARQL 1.1 Query proxy over the CASE/UCO/CAC case graphs.

    Query-only (`SELECT`, `CONSTRUCT`, `ASK`, `DESCRIBE`). GET `?query=` or POST
    `application/sparql-query` / form `query=`. Default `Accept` is SPARQL Results
    JSON. Named graph per case; default graph is the union. 30/minute per IP.
    Update and `SERVICE` are rejected. User-facing guide: ontology/docs/SPARQL.md.

    Cold start (Oxigraph serverless): one retry, then HTTP 200 with SPARQL
    Results JSON plus ``status=waking``, ``retry=true``,
    ``retry_after_seconds``, and ``reason=oxigraph_cold_start``. Empty
    ``results.bindings`` is not an answer — check ``retry`` before using it.
    Same envelope is what MCP / tool clients receive; they do not need to
    catch a 502.
    """
    if not _OXIGRAPH_URL:
        raise HTTPException(
            status_code=503,
            detail="SPARQL store is not configured (set OXIGRAPH_URL).",
        )
    if rebuild_in_progress():
        raise HTTPException(
            status_code=503,
            detail="SPARQL store is being rebuilt. Retry shortly.",
        )

    query_text = await _sparql_query_from_request(request)
    digest, preview = _sparql_query_log_fields(query_text)
    logger.info("SPARQL sha256=%s preview=%r", digest, preview)
    try:
        prepared = prepare_sparql_query(query_text)
    except SparqlRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    slot = await _wait_oxigraph_slot(request)
    if slot == "disconnected":
        logger.info("SPARQL client disconnected before Oxigraph sha256=%s", digest)
        return Response(status_code=499)
    if slot == "busy":
        raise HTTPException(
            status_code=429,
            detail="SPARQL store is busy (max 2 concurrent queries). Retry shortly.",
        )

    accept = request.headers.get("accept") or "application/sparql-results+json"

    async def _call():
        return await _post_oxigraph_cancellable(
            request,
            url=f"{_OXIGRAPH_URL}/query",
            query=prepared.query,
            accept=accept,
            digest=digest,
        )

    try:
        kind, upstream = await aquery_once_then_retry(
            _call,
            sleep=asyncio.sleep,
            is_disconnected=request.is_disconnected,
        )
    finally:
        _oxigraph_sem().release()

    if kind == "waking":
        logger.info("SPARQL oxigraph still waking sha256=%s", digest)
        return JSONResponse(
            sparql_waking_body(),
            headers=waking_headers(),
            media_type="application/sparql-results+json",
        )
    if kind == "disconnected" or upstream is None:
        logger.info("SPARQL client disconnected before Oxigraph sha256=%s", digest)
        return Response(status_code=499)

    media_type = upstream.headers.get("content-type") or "application/sparql-results+json"
    try:
        check_sparql_json_body(upstream.status_code, media_type, upstream.content)
    except SparqlRejected as exc:
        logger.warning("SPARQL truncated upstream body sha256=%s", digest)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=media_type,
    )


_OXIGRAPH_WARM_QUERY = "SELECT ?s WHERE { ?s ?p ?o } LIMIT 1"
_OXIGRAPH_WARM_BUDGET_S = float(os.environ.get("OXIGRAPH_WARM_BUDGET_S", "45"))


@app.post("/api/oxigraph/warm", tags=["SPARQL"])
@limiter.limit("6/minute")
async def api_oxigraph_warm(request: Request):
    """Wake Oxigraph before a demo.

    Polls the store until it answers or the budget runs out. Awake:
    ``status=awake``, ``retry=false``. Still opening: the same waking
    envelope as ``/sparql`` (``retry=true``, ``reason=oxigraph_cold_start``).
    """
    if not _OXIGRAPH_URL:
        raise HTTPException(
            status_code=503,
            detail="SPARQL store is not configured (set OXIGRAPH_URL).",
        )
    if rebuild_in_progress():
        raise HTTPException(
            status_code=503,
            detail="SPARQL store is being rebuilt. Retry shortly.",
        )

    timeout = httpx.Timeout(15.0, connect=5.0)

    async def _call():
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.post(
                f"{_OXIGRAPH_URL}/query",
                content=_OXIGRAPH_WARM_QUERY.encode("utf-8"),
                headers={
                    "Content-Type": "application/sparql-query",
                    "Accept": "application/sparql-results+json",
                },
            )

    body = await warm_until_ready(
        _call,
        sleep=asyncio.sleep,
        budget_s=_OXIGRAPH_WARM_BUDGET_S,
    )
    headers = waking_headers() if body.get("status") == "waking" else {
        "X-CaseLinker-Status": "awake",
    }
    return JSONResponse(body, headers=headers)


def _oxigraph_base() -> str:
    return os.environ.get("OXIGRAPH_URL", "").strip().rstrip("/")


@app.get("/ns/provenance", tags=["Dereference"])
async def provenance_vocabulary(request: Request):
    """The provenance vocabulary. Browsers get HTML; ``Accept: text/turtle`` gets the ontology."""
    import deref

    media = deref.preferred_media(request.headers.get("accept"), vocabulary=True)
    graph = deref.provenance_graph()
    if media == "text/turtle":
        body = deref.PROVENANCE_TTL.read_text(encoding="utf-8")
        return Response(body, media_type="text/turtle; charset=utf-8")
    return HTMLResponse(deref.render_html(graph, focus=deref.PROVENANCE_IRI))


@app.get("/resource/{path:path}", tags=["Dereference"])
async def dereference_resource(path: str, request: Request):
    """Describe one w3id resource from Oxigraph.

    A case IRI and ``{case}/provenance`` are named graphs. An agency, platform,
    or location IRI is a node that lives inside those case graphs. HTML links
    every CAC class to its cacontology.projectvic.org IRI.
    """
    import deref

    try:
        iri = deref.resource_iri(path)
    except ValueError:
        raise HTTPException(status_code=404, detail="Unknown resource.")
    base = _oxigraph_base()
    if not base:
        raise HTTPException(status_code=503, detail="SPARQL store is not configured (set OXIGRAPH_URL).")
    query = deref.construct_query(iri)
    hub = deref.is_hub_resource(iri)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
            upstream = await client.post(
                f"{base}/query",
                content=query.encode("utf-8"),
                headers={"Content-Type": "application/sparql-query", "Accept": "text/turtle"},
            )
            refs_payload = None
            if hub and upstream.status_code < 400:
                refs = await client.post(
                    f"{base}/query",
                    content=deref.referencing_cases_query(iri).encode("utf-8"),
                    headers={
                        "Content-Type": "application/sparql-query",
                        "Accept": "application/sparql-results+json",
                    },
                )
                if refs.status_code < 400:
                    refs_payload = refs.text
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="SPARQL store did not answer.") from exc
    if upstream.status_code >= 400:
        raise HTTPException(status_code=502, detail="SPARQL store rejected the description query.")
    graph = deref.parse_turtle(upstream.text)
    if len(graph) == 0:
        raise HTTPException(status_code=404, detail="No description is stored for this IRI.")
    media = deref.preferred_media(request.headers.get("accept"))
    if media == "text/html":
        cases = deref.parse_sparql_json_bindings(refs_payload) if hub else None
        return HTMLResponse(
            deref.render_html(graph, focus=iri, referencing_cases=cases)
        )
    return Response(deref.serialize_graph(graph, media), media_type=f"{media}; charset=utf-8")


def _proposals_enabled():
    from caselinker.proposals import enabled

    if not enabled():
        raise HTTPException(status_code=404, detail="Proposals are not enabled.")


def _proposals_admin(request: Request) -> None:
    from caselinker.proposals import admin_token

    expected = admin_token()
    supplied = request.headers.get("x-proposals-token", "")
    if not expected or supplied != expected:
        raise HTTPException(status_code=403, detail="Review token required.")


@app.post("/api/proposals")
@limiter.limit("10/hour")
async def create_proposal(request: Request):
    """Accept a URL and a CaseLinker signature. Does not fetch the URL."""
    _proposals_enabled()
    raw = await request.body()
    if len(raw) > 8192:
        raise HTTPException(status_code=413, detail="Proposal is larger than 8192 bytes.")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Proposal must be JSON.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Proposal must be an object.")
    from caselinker.proposals import ALLOWED_KEYS, insert_proposal

    extra = set(payload) - ALLOWED_KEYS
    if extra or any(key not in payload for key in ALLOWED_KEYS - {"signer"}):
        raise HTTPException(status_code=400, detail="Proposal fields are not the signature record.")
    subject = str(payload.get("subject") or "")
    from caselinker.gate import screen_url

    reason = screen_url(subject)
    if reason:
        raise HTTPException(status_code=400, detail=reason)
    try:
        proposal_id = insert_proposal(payload, request.client.host if request.client else "")
    except OverflowError:
        raise HTTPException(status_code=429, detail="Review queue is full.")
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"id": proposal_id, "status": "pending"}


@app.get("/api/proposals")
async def list_proposals(request: Request):
    _proposals_enabled()
    _proposals_admin(request)
    from caselinker.proposals import list_pending

    return list_pending()


@app.post("/api/proposals/{proposal_id}/decision")
async def decide_proposal(proposal_id: int, request: Request):
    _proposals_enabled()
    _proposals_admin(request)
    body = await request.json()
    decision = str((body or {}).get("decision") or "")
    if decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be approve or reject.")
    from caselinker.proposals import decide

    if not decide(proposal_id, decision):
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return {"id": proposal_id, "decision": decision}


# MCP mounts: legacy SSE at /mcp/sse + Streamable HTTP at /mcp-http
try:
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from caselinker_mcp.server import build_mcp_sse_app, build_mcp_streamable_app

    app.mount("/mcp", build_mcp_sse_app())
    # Legacy SSE: GET /mcp/sse, POST /mcp/messages?session_id=...
    mcp_http_app = build_mcp_streamable_app()
    app.mount("/mcp-http", mcp_http_app)
    # Streamable HTTP: GET+POST /mcp-http/ (single endpoint; trailing slash avoids 307)
    app.state.mcp_streamable_manager = mcp_http_app.caselinker_session_manager
    globals()["_mcp_streamable_enabled"] = True
except Exception as _mcp_mount_err:
    print(f"Warning: MCP mount failed: {_mcp_mount_err}", file=sys.stderr)


if __name__ == "__main__":
    import uvicorn
    import sys
    import os
    from pathlib import Path
    
    # Add project root to path for config import
    project_root = Path(__file__).parent.parent
    sys.path.insert(0, str(project_root))
    
    try:
        from config import API_HOST, API_PORT, API_RELOAD
    except ImportError:
        # Fallback to defaults if config not found
        API_HOST = "0.0.0.0"
        API_PORT = 8000
        API_RELOAD = False
    
    # Use environment variables for production hosting (Railway, Render, etc.)
    port = int(os.environ.get("PORT", API_PORT))
    host = os.environ.get("HOST", API_HOST)
    
    # Disable reload when running directly (causes warning)
    # Use: uvicorn run.main:app --reload (from project root) for reload
    uvicorn.run(app, host=host, port=port, reload=False)

