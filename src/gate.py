"""Propose a public case report by URL, and check the signature on review.

``propose`` builds the PDF itself from the URL. A justice.gov URL is resolved
through the DOJ News API (``resolve_press_urls``), never fetched as HTML and
never sent through Jina. Other allowlisted hosts use ``aggregate``. A
user-supplied PDF is not accepted and is not signed.

The server that receives a proposal does not fetch the URL. Review, on the
maintainer's machine, builds the case again and compares signatures.
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import tempfile
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from caselinker.graph_canonical import sha256_text, signing_canonical
from caselinker.processing.case_fingerprint import fingerprint_case_text

# Hosts already used as collector sources. Not a blanket .gov.
ALLOWLIST = (
    "justice.gov",
    "dia.govt.nz",
    "scotland.police.uk",
    "alert-ab.ca",
    "michigan.gov",
    "nbi.gov.ph",
    "wisdoj.gov",
    "garda.ie",
    "mdsp.maryland.gov",
    "vsp.virginia.gov",
    "dps.mn.gov",
)
BODY_CAP = 1_500_000
SIGNING_ID = "CASE"
# Corpus files are named for this harvest, so the id prefix follows the filename.
PSC_SOURCE = "DOJ SAFE CHILDHOOD"
PSC_PREFIX = "doj_safe_childhood_"
CEOS_PREFIX = "doj_ceos_"


@dataclass
class Verdict:
    eligible: bool
    reason: str
    case_record: Optional[dict] = None
    graph_ttl: Optional[str] = None
    title: str = ""
    body: str = ""


@dataclass
class Attestation:
    subject: str
    source_digest: str
    graph_digest: str
    caselinker_version: str
    model_versions: dict
    python: str
    signature: str
    signer: Optional[str] = None

    def public_dict(self) -> dict:
        payload = asdict(self)
        return payload


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def allowlisted(url: str) -> bool:
    host = host_of(url)
    return any(host == name or host.endswith("." + name) for name in ALLOWLIST)


def host_is_public(host: str) -> bool:
    """False for a literal or resolved private, loopback, or link-local address."""
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, 443)
        except socket.gaierror:
            return False
        addresses = []
        for info in infos:
            try:
                addresses.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                return False
    if not addresses:
        return False
    for ip in addresses:
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def screen_url(url: str) -> Optional[str]:
    """Scheme, allowlist, and public-address checks. None when the URL may be built."""
    parsed = urlsplit(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        return "not_public"
    if not allowlisted(url):
        return "not_allowlisted"
    if not host_is_public(parsed.hostname):
        return "not_public"
    return None


def _psc(text: str) -> bool:
    import re

    return re.search(r"Project\s+Safe\s+Childhood", text or "", re.I) is not None


def corpus_source_for(url: str, text: str, current: str) -> tuple[str, str]:
    """Return (source label, id prefix) using the corpus filename convention.

    A one-off PDF named ``release.pdf`` is labeled ``doj_ceos`` because the
    Project Safe Childhood detector also requires ``safe_childhood`` in the
    filename, and the body mentions CEOS. Corpus releases live in a PDF whose
    name contains ``safe_childhood``, so their ids are ``doj_safe_childhood_``.
    """
    if "justice.gov" in host_of(url) and _psc(text):
        return PSC_SOURCE, PSC_PREFIX
    prefix = ""
    if current.startswith(CEOS_PREFIX):
        prefix = CEOS_PREFIX
    elif current.startswith(PSC_PREFIX):
        prefix = PSC_PREFIX
    return current if not prefix else current, prefix or ""


def export_case(case: dict, turtle: str, url: str) -> tuple[dict, str]:
    """Copy for ``caselinker store`` / ``graph-load``. PSC uses the corpus id prefix."""
    text = _case_text(case)
    label, prefix = corpus_source_for(url, text, str(case.get("source") or ""))
    exported = dict(case)
    if prefix == PSC_PREFIX or (label == PSC_SOURCE and str(case.get("id") or "").startswith(CEOS_PREFIX)):
        old = str(case.get("id") or "")
        if old.startswith(CEOS_PREFIX):
            new = PSC_PREFIX + old[len(CEOS_PREFIX):]
            turtle = turtle.replace(old, new)
            exported["id"] = new
            exported["case_id"] = new
        exported["source"] = PSC_SOURCE
    return exported, turtle


def _case_text(case: dict) -> str:
    raw = case.get("raw_data")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    if isinstance(raw, dict):
        for key in ("case_text", "extracted_text"):
            if raw.get(key):
                return str(raw[key])
    for key in ("case_text", "extracted_text"):
        if case.get(key):
            return str(case[key])
    return ""


def acquire(url: str, dest: Path) -> Optional[dict]:
    """Build the proposal PDF from the URL. Never reads a caller-supplied PDF.

    justice.gov goes through the DOJ API. Jina is not used for that host.
    """
    from caselinker.collector.case_release_filter import classify_release
    from caselinker.collector.resolve_press_urls import is_justice_gov_url, resolve_justice_gov_url

    dest.mkdir(parents=True, exist_ok=True)
    if is_justice_gov_url(url):
        record = resolve_justice_gov_url(url)
        if record.get("mode") != "resolved":
            return None
        body = record.get("body") or ""
        if len(body) > BODY_CAP or "<img" in body.lower():
            return None
        title = record.get("title") or ""
        if classify_release(title, body) != "keep":
            return {"germane": False, "title": title, "body": body}
        from caselinker.collector.build_press_pdf import write_pdf

        pub = record.get("pub_date")
        when = date.fromisoformat(pub) if pub else None
        name = "doj_safe_childhood_proposal.pdf" if _psc(f"{title}\n{body}") else "proposal.pdf"
        pdf = dest / name
        if not write_pdf(pdf, title, record.get("byline") or "", body, url, when):
            return None
        return {"pdf": pdf, "title": title, "body": body, "germane": True}
    from caselinker.pipeline import collect

    url_file = dest / "urls.txt"
    url_file.write_text(url.strip() + "\n", encoding="utf-8")
    try:
        collected = collect(str(url_file), str(dest), out_name="proposal.pdf")
    except Exception:
        return None
    pdf = Path(collected["pdf"])
    if not pdf.is_file() or pdf.stat().st_size < 500:
        return None
    return {"pdf": pdf, "title": "", "body": "", "germane": True}


def _corpus_hits(url: str, text: str, corpus_db: Optional[str]) -> bool:
    if not corpus_db:
        return False
    import sqlite3

    from caselinker.processing.source_url_gate import article_url_key

    key = article_url_key(url)
    digest = fingerprint_case_text(text) if text else ""
    conn = sqlite3.connect(f"file:{corpus_db}?mode=ro", uri=True)
    try:
        if key:
            for (raw,) in conn.execute("select source_url from cases where source_url is not null"):
                if article_url_key(raw) == key:
                    return True
        if digest:
            row = conn.execute(
                "select 1 from case_fingerprints where fingerprint = ? limit 1",
                (digest,),
            ).fetchone()
            if row:
                return True
    finally:
        conn.close()
    return False


def bounce_gate(url: str, *, corpus_db: Optional[str] = None, work: Optional[Path] = None) -> Verdict:
    """Build a case from ``url`` and say whether it can be proposed."""
    reason = screen_url(url)
    if reason:
        return Verdict(False, reason)
    folder = work or Path(tempfile.mkdtemp(prefix="caselinker-propose-"))
    try:
        built = acquire(url, folder)
    except Exception:
        return Verdict(False, "unreachable")
    if not built:
        return Verdict(False, "unreachable")
    if built.get("germane") is False:
        return Verdict(False, "not_germane", title=built.get("title") or "")
    pdf = built.get("pdf")
    if pdf is None:
        return Verdict(False, "unreachable")
    from caselinker.contracts import ContractError, require_graph_result, require_stored_case
    from caselinker.pipeline import process, store

    try:
        cases = process(str(pdf))
    except Exception:
        return Verdict(False, "invalid_record")
    if not cases:
        return Verdict(False, "not_germane")
    case = cases[0]
    try:
        require_stored_case(case)
    except ContractError:
        return Verdict(False, "invalid_record")
    text = _case_text(case) or built.get("body") or ""
    if _corpus_hits(url, text, corpus_db):
        return Verdict(False, "duplicate", case_record=case)
    db = folder / "cases.db"
    graphs = folder / "graphs"
    try:
        store([case], str(db))
        from caselinker.graphs.graph_generate import graph

        result = graph([case["id"]], graphs, db_path=db)
        require_graph_result(result)
    except Exception:
        return Verdict(False, "invalid_graph", case_record=case)
    if result.get("failed") or not result.get("generated"):
        return Verdict(False, "invalid_graph", case_record=case)
    ttl_path = graphs / f"{case['id']}.ttl"
    if not ttl_path.is_file():
        return Verdict(False, "invalid_graph", case_record=case)
    return Verdict(
        True,
        "eligible",
        case_record=case,
        graph_ttl=ttl_path.read_text(encoding="utf-8"),
        title=built.get("title") or "",
        body=text,
    )


def _versions() -> tuple[str, str, dict]:
    import importlib.metadata
    import platform

    def dist(name: str) -> str:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return "missing"

    python = ".".join(platform.python_version_tuple()[:2])
    models = {
        "en_core_web_sm": dist("en-core-web-sm"),
        "sentence-transformers": dist("sentence-transformers"),
        "spacy": dist("spacy"),
        "stanza": dist("stanza"),
        "torch": dist("torch"),
        "transformers": dist("transformers"),
    }
    return dist("caselinker"), python, models


def _signature(subject: str, source_digest: str, graph_digest: str, caselinker_version: str, python: str, models: dict, signer: Optional[str]) -> str:
    material = "\n".join([
        subject,
        source_digest,
        graph_digest,
        caselinker_version,
        python,
        json.dumps(models, sort_keys=True, separators=(",", ":")),
        signer or "",
    ])
    return sha256_text(material)


def attest(url: str, *, corpus_db: Optional[str] = None, signer: Optional[str] = None) -> Attestation | Verdict:
    """Sign a case built from ``url``. A bounce is returned instead of a signature."""
    verdict = bounce_gate(url, corpus_db=corpus_db)
    if not verdict.eligible or verdict.case_record is None or not verdict.graph_ttl:
        return verdict
    case = verdict.case_record
    source_digest = fingerprint_case_text(_case_text(case) or verdict.body)
    graph_digest = sha256_text(signing_canonical(verdict.graph_ttl, str(case.get("id") or "")))
    version, python, models = _versions()
    signature = _signature(url, source_digest, graph_digest, version, python, models, signer)
    return Attestation(
        subject=url,
        source_digest=source_digest,
        graph_digest=graph_digest,
        caselinker_version=version,
        model_versions=models,
        python=python,
        signature=signature,
        signer=signer,
    )


def compare(submitted: Attestation, local: Attestation) -> str:
    if (
        local.caselinker_version != submitted.caselinker_version
        or local.python != submitted.python
        or local.model_versions != submitted.model_versions
    ):
        return "version_mismatch"
    if local.source_digest != submitted.source_digest:
        return "source_changed"
    if local.graph_digest != submitted.graph_digest or local.signature != submitted.signature:
        return "signature_mismatch"
    return "verified"


def verify(attestation: Attestation, *, corpus_db: Optional[str] = None) -> str:
    """Rebuild from the URL and compare. Does not load the contributor's graph."""
    local = attest(attestation.subject, corpus_db=corpus_db)
    if isinstance(local, Verdict):
        return local.reason
    return compare(attestation, local)


def summary_of(verdict: Verdict) -> dict:
    """Review fields. No case text."""
    case = verdict.case_record or {}
    topics = case.get("case_topics") or case.get("tags") or []
    if isinstance(topics, str):
        try:
            topics = json.loads(topics)
        except json.JSONDecodeError:
            topics = [topics]
    agencies = case.get("agencies_involved") or []
    if isinstance(agencies, str):
        try:
            agencies = json.loads(agencies)
        except json.JSONDecodeError:
            agencies = [agencies]
    nodes = 0
    if verdict.graph_ttl:
        nodes = sum(1 for line in verdict.graph_ttl.splitlines() if line.strip())
    return {
        "domain": host_of(case.get("source_url") or ""),
        "verdict": verdict.reason,
        "agency": case.get("source") or "",
        "agencies": list(agencies)[:8],
        "offense_types": list(topics)[:8],
        "node_count": nodes,
        "case_id": case.get("id") or "",
    }


def attest_parts(
    url: str,
    *,
    source_text: str,
    turtle: str,
    case_id: str,
    signer: Optional[str] = None,
    caselinker_version: Optional[str] = None,
    python: Optional[str] = None,
    model_versions: Optional[dict] = None,
) -> Attestation:
    """Sign already-built text and Turtle. Tests use this; propose does not."""
    version, py, models = _versions()
    if caselinker_version is not None:
        version = caselinker_version
    if python is not None:
        py = python
    if model_versions is not None:
        models = model_versions
    source_digest = fingerprint_case_text(source_text)
    graph_digest = sha256_text(signing_canonical(turtle, case_id))
    return Attestation(
        subject=url,
        source_digest=source_digest,
        graph_digest=graph_digest,
        caselinker_version=version,
        model_versions=models,
        python=py,
        signature=_signature(url, source_digest, graph_digest, version, py, models, signer),
        signer=signer,
    )
