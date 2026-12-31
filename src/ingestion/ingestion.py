"""
ingestion

Purpose: Handle diverse, messy data sources and normalize them into a consistent format for processing.

Design Ideas from Architecture:
- Keep it very simple: parse file (start with text-based), simple pre-processing
- Nothing too fancy - just take the info from the source to the data processing layer
- Data validation & sanitization
- Basic cleaning, pandas-based
- Modular so can upload website/pdf
"""

import importlib.util
import pandas as pd
from pathlib import Path

_EXTERNAL_PDF_NAME = "external.pdf"

_suc_path = Path(__file__).resolve().parents[1] / "processing" / "source_url_continuations.py"
import caselinker.processing.source_url_continuations as _suc_mod
from caselinker.sources import detect_source, find_source
try_append_source_url_continuation = _suc_mod.try_append_source_url_continuation
consume_same_line_slug_after_url = _suc_mod.consume_same_line_slug_after_url

from typing import Dict, List, Any, Optional
import warnings
import logging
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
    logging.getLogger("pdfplumber").setLevel(logging.ERROR)
    # pdfplumber → pdfminer: suppress FontBBox / font descriptor noise on malformed PDFs
    logging.getLogger("pdfminer").setLevel(logging.ERROR)
    warnings.filterwarnings("ignore", category=UserWarning)
except ImportError:
    PDFPLUMBER_AVAILABLE = False

try:
    # PyMuPDF 1.28+ prefers `import pymupdf`; older installs still expose `fitz`.
    try:
        import pymupdf as _pymupdf  # type: ignore
    except ImportError:
        import fitz as _pymupdf  # type: ignore
    PYMUPDF_AVAILABLE = True
except ImportError:
    _pymupdf = None  # type: ignore
    PYMUPDF_AVAILABLE = False

# Below this many chars, treat PyMuPDF output as empty and fall back to pdfplumber.
_PDF_TEXT_EMPTY_CHARS = 50


def detect_source_from_content(text: str, filename: str) -> str:
    """The source label of a PDF, from its name or else from its text. ``Other`` when none fits.

    The rules are in ``data/sources.toml``.
    """
    # Default mixed-scrape PDF: canonical name → source Other (Case 1 : … batching)
    if Path(filename).name.lower() == _EXTERNAL_PDF_NAME:
        return "Other"
    return detect_source(text, filename) or "Other"


def _clean_url(url: str) -> str:
    """Normalize and trim trailing punctuation from extracted URLs."""
    if not isinstance(url, str):
        return ""
    return url.strip().rstrip('.,);]')


_SOURCE_FIELD_BREAK_RE = re.compile(r"^(?:[A-Za-z][A-Za-z ]{0,40}:|Case\s+\d+\s*:)", re.IGNORECASE)


def _extract_source_url_marker_value(text: str) -> Optional[str]:
    """
    Extract `Source: <url>` with support for PDF-wrapped URL lines.
    Example:
      Source: https://...-who-disse
      minated-child...   -> joined into one URL.
    Spaced path fragments after a date slug (e.g. ``.../202109-16`` + next line title) are
    hyphenated and appended.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^\s*Source:\s*(https?://\S*)", line, flags=re.IGNORECASE)
        if not m:
            continue
        url = m.group(1).strip()
        spaced_slug_segments = 0
        extra, add = consume_same_line_slug_after_url(url, line[m.end() :])
        url = extra
        spaced_slug_segments += add
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if not nxt:
                break
            if _SOURCE_FIELD_BREAK_RE.match(nxt):
                break
            if nxt.lower().startswith("http://") or nxt.lower().startswith("https://"):
                break
            tup = try_append_source_url_continuation(url, nxt, spaced_slug_segments)
            if tup is None:
                break
            frag, is_spaced = tup
            url += frag
            if is_spaced:
                spaced_slug_segments += 1
            j += 1
            if url.lower().endswith(".pdf"):
                break
        return _clean_url(url)
    return None


def extract_source_url_from_text(text: str) -> Optional[str]:
    """
    Extract canonical source URL from text using only `Source: <url>`.
    """
    return _extract_source_url_marker_value(text)


def get_source_url_fallback(source: str) -> Optional[str]:
    """The agency's own page, for a release that has no link."""
    row = find_source(source)
    return row.link if row else None


def _extract_pdf_text_pymupdf(pdf_path: str) -> str:
    """Fast text extract via PyMuPDF. Returns '' on failure / empty layout."""
    if not PYMUPDF_AVAILABLE or _pymupdf is None:
        return ""
    try:
        doc = _pymupdf.open(pdf_path)
        try:
            parts: List[str] = []
            for page in doc:
                page_text = page.get_text("text") or ""
                if page_text.strip():
                    parts.append(page_text)
            return "\n".join(parts)
        finally:
            doc.close()
    except Exception as exc:
        logging.getLogger(__name__).debug(
            "PyMuPDF extract failed for %s: %s", pdf_path, exc
        )
        return ""


def _extract_pdf_text_pdfplumber(pdf_path: str) -> str:
    """Slower but layout-robust extract via pdfplumber."""
    if not PDFPLUMBER_AVAILABLE:
        raise ImportError(
            "pdfplumber is required for PDF extraction. Install with: pip install pdfplumber"
        )
    text_content: List[str] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text_content.append(page_text)
    return "\n".join(text_content)


def _prepare_international_text(text: str, source: str) -> str:
    """English-normalize international press text before it reaches the processor.

    Detection still sees the original PDF text. English sources stay as written.
    Portuguese is translated locally. A missing model or a failed translation
    stops ingest instead of handing foreign text to the processor.
    """
    from caselinker.ingestion.international_text import ( InternationalTranslationError, is_international_source, normalize_international_text, )

    if not is_international_source(source):
        return text
    try:
        updated = normalize_international_text(text, source)
    except InternationalTranslationError:
        raise
    if updated == text:
        print(f"✓ International source {source}: English text left unchanged", file=sys.stderr)
    else:
        print(
            f"✓ International source {source}: translated to English locally "
            f"({len(text):,} → {len(updated):,} characters)",
            file=sys.stderr,
        )
    return updated


def extract_pdf_text(pdf_path: str) -> str:
    """
    Extract all text from a PDF file.

    Prefers PyMuPDF (pymupdf/fitz) for speed on text-heavy press-release PDFs.
    Falls back to pdfplumber when PyMuPDF is missing, errors, or returns an
    empty/near-empty layout (scanned or odd encodings).

    Args:
        pdf_path: Path to the PDF file

    Returns:
        Extracted text as a string
    """
    if not PYMUPDF_AVAILABLE and not PDFPLUMBER_AVAILABLE:
        raise ImportError(
            "PDF extraction requires pymupdf and/or pdfplumber. "
            "Install with: pip install pymupdf pdfplumber"
        )

    fast = _extract_pdf_text_pymupdf(pdf_path)
    if len(fast.strip()) >= _PDF_TEXT_EMPTY_CHARS:
        return fast

    if not PDFPLUMBER_AVAILABLE:
        if fast.strip():
            return fast
        raise Exception(
            f"Error extracting text from PDF: PyMuPDF returned empty layout "
            f"and pdfplumber is not installed ({pdf_path})"
        )

    try:
        return _extract_pdf_text_pdfplumber(pdf_path)
    except Exception as e:
        if fast.strip():
            return fast
        raise Exception(f"Error extracting text from PDF: {str(e)}") from e


_INGEST_COLUMNS = ["source_file", "extracted_text", "source", "source_url"]
_NO_TEXT_MESSAGE = "no text found; a scanned PDF needs OCR first"


def _empty_text_error(path: Path) -> ValueError:
    return ValueError(f"{path.name}: {_NO_TEXT_MESSAGE}")


def _other_kind_row(path: Path, text: str) -> Optional[Dict[str, Any]]:
    """The row of a PDF that is not a press release, or None. Its kind reads the file itself."""
    from caselinker.processing.document_kinds import PRESS_RELEASE, kind_of

    kind = kind_of(path.name, text)
    if kind == PRESS_RELEASE:
        return None
    return {
        "source_file": path.name,
        "extracted_text": text,
        "source": kind,
        "source_url": None,
        "document_kind": kind,
        "source_path": str(path),
    }


def ingest_file(file_path: str, file_type: Optional[str] = None, source_url: Optional[str] = None) -> pd.DataFrame:
    """
    Ingest a file and return a DataFrame.
    Supports PDF files (extracts text) and other formats as needed.
    
    Args:
        file_path: Path to the file to ingest
        file_type: Optional file type hint (e.g., 'pdf', 'csv', 'txt')
                   If None, will be inferred from file extension
        source_url: Optional canonical source URL for custom/manual PDFs
        
    Returns:
        DataFrame with ingested data
    """
    path = Path(file_path)
    
    if file_type is None:
        file_type = path.suffix.lower().lstrip('.')
    
    if file_type == 'pdf':
        text = extract_pdf_text(str(path))
        other = _other_kind_row(path, text)
        if other:
            return pd.DataFrame([other])
        if not text.strip():
            raise _empty_text_error(path)
        source = detect_source_from_content(text, path.name)
        text = _prepare_international_text(text, source)
        detected_source_url = extract_source_url_from_text(text)
        resolved_source_url = source_url or detected_source_url or get_source_url_fallback(source)
        
        df = pd.DataFrame({
            'source_file': [path.name],
            'extracted_text': [text],
            'source': [source],
            'source_url': [resolved_source_url],
        })
        
        return df
    
    elif file_type == 'csv':
        return pd.read_csv(file_path)
    
    elif file_type == 'txt':
        with open(file_path, 'r', encoding='utf-8') as f:
            text = f.read()
        
        df = pd.DataFrame({
            'source_file': [path.name],
            'extracted_text': [text],
            'source': ['unknown'],
        })
        
        return df
    
    else:
        raise ValueError(f"Unsupported file type: {file_type}")


def _ingest_one_pdf_row(
    pdf_path: str,
    source_urls_by_file: Optional[Dict[str, str]] = None,
    default_source_url: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Extract one PDF into a DataFrame row dict, or None if skipped/failed."""
    path = Path(pdf_path)

    if not path.exists():
        print(f"⚠️  Warning: File not found, skipping: {pdf_path}")
        return None

    if path.suffix.lower() != ".pdf":
        print(f"⚠️  Warning: Not a PDF file, skipping: {pdf_path}")
        return None

    from caselinker.ingestion.international_text import InternationalTranslationError

    try:
        text = extract_pdf_text(str(path))
        other = _other_kind_row(path, text)
        if other:
            print(f"✓ Ingested: {path.name} ({len(text):,} characters) - Document kind: {other['document_kind']}")
            return other

        if not text.strip():
            print(f"❌ Error processing {path.name}: {_NO_TEXT_MESSAGE}")
            return None

        org_name = detect_source_from_content(text, path.name)
        text = _prepare_international_text(text, org_name)
        detected_source_url = extract_source_url_from_text(text)
        resolved_source_url = (
            (source_urls_by_file or {}).get(str(path))
            or (source_urls_by_file or {}).get(path.name)
            or default_source_url
            or detected_source_url
            or get_source_url_fallback(org_name)
        )

        print(
            f"✓ Ingested: {path.name} ({len(text):,} characters) "
            f"- Detected source: {org_name}"
        )
        return {
            "source_file": path.name,
            "extracted_text": text,
            "source": org_name,
            "source_url": resolved_source_url,
        }
    except InternationalTranslationError:
        raise
    except Exception as e:
        print(f"❌ Error processing {path.name}: {e}")
        return None


def ingest_multiple_pdfs(
    pdf_paths: List[str],
    source_urls_by_file: Optional[Dict[str, str]] = None,
    default_source_url: Optional[str] = None,
    max_workers: Optional[int] = None,
    unread: Optional[List[str]] = None,
) -> pd.DataFrame:
    """
    Ingest multiple PDF files and return a combined DataFrame.

    Step 1 extracts overlap across PDFs (default 4 workers). Set
    INGEST_PDF_WORKERS=1 to force sequential extract.
    
    Args:
        pdf_paths: List of paths to PDF files
        source_urls_by_file: Optional mapping of filename or full path to source URL
        default_source_url: Optional fallback source URL for files not in mapping
        max_workers: Parallel extract workers (default env INGEST_PDF_WORKERS or 4)
        unread: When given, the paths of the PDFs that could not be read are appended
            to it. The call then returns an empty frame instead of raising when none
            of the PDFs could be read.

    Returns:
        DataFrame with ingested data from all PDFs (same order as pdf_paths)
    """
    if not pdf_paths:
        raise ValueError("No PDF paths provided")

    if max_workers is None:
        try:
            max_workers = int(os.environ.get("INGEST_PDF_WORKERS", "4"))
        except ValueError:
            max_workers = 4
    max_workers = max(1, min(max_workers, len(pdf_paths)))

    all_data: List[Optional[Dict[str, Any]]] = [None] * len(pdf_paths)

    if max_workers == 1:
        for i, pdf_path in enumerate(pdf_paths):
            all_data[i] = _ingest_one_pdf_row(
                pdf_path, source_urls_by_file, default_source_url
            )
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(
                    _ingest_one_pdf_row,
                    pdf_path,
                    source_urls_by_file,
                    default_source_url,
                ): i
                for i, pdf_path in enumerate(pdf_paths)
            }
            for fut in as_completed(futures):
                all_data[futures[fut]] = fut.result()

    rows = [row for row in all_data if row is not None]
    if unread is not None:
        unread.extend(path for path, row in zip(pdf_paths, all_data) if row is None)
    if not rows:
        if unread is None:
            raise ValueError("No PDFs were successfully ingested")
        return pd.DataFrame(columns=_INGEST_COLUMNS)

    return pd.DataFrame(rows)



