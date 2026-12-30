"""
CaseLinker - main code
Simple pipeline: ingest -> process -> analyze -> store -> visualize
"""

import sys
from pathlib import Path
from typing import List, Dict, Any, Optional, Sequence

src_path = Path(__file__).parent

from caselinker.storage.case_storage_utils import CaseIdCollision
from caselinker.processing.processing import process_cases
import difflib
import os
import re

# Use PostgreSQL if DATABASE_URL is set, otherwise use SQLite
if os.getenv("DATABASE_URL"):
    try:
        from caselinker.storage.storage_postgres import CaseStorage
        print("✅ Using PostgreSQL database for storage")
    except ImportError:
        print("⚠️  PostgreSQL storage not available, falling back to SQLite")
        from caselinker.storage.storage import CaseStorage
else:
    from caselinker.storage.storage import CaseStorage
    print("✅ Using SQLite database for storage")


def main():
    print("CaseLinker - Starting up...")
    print("\n✓ All layers loaded successfully!")
    
    print("\n" + "="*60)
    print("CaseLinker Pipeline: Ingest → Process → Store → Output")
    print("="*60)
    print("\nEnter PDF file path(s) - separate multiple files with spaces")
    print("Or press Enter to use default test file")
    print("Default: 2014 Cases and Arrests – AZICAC.ORG.pdf")
    
    try:
        if len(sys.argv) > 1:
            # Multiple files provided as command line arguments
            file_paths = sys.argv[1:]
            print(f"\nUsing {len(file_paths)} provided file(s):")
            for fp in file_paths:
                print(f"  - {fp}")
        else:
            user_input = input("\nPDF file path(s): ").strip()
            
            if not user_input:
                file_paths = ["2014 Cases and Arrests – AZICAC.ORG.pdf"]
                print(f"Using default: {file_paths[0]}")
            else:
                # Split by spaces to handle multiple files
                file_paths = user_input.split()
                print(f"\nProcessing {len(file_paths)} file(s)...")

        from caselinker.parallel import ingest_workers

        result = run_pipeline(file_paths, workers=ingest_workers())
        unread = (result or {}).get("unread_files") or []
        if unread:
            print(f"\n❌ {len(unread)} PDF(s) could not be read:", file=sys.stderr)
            for path in unread:
                print(f"  - {path}", file=sys.stderr)
            sys.exit(1)

    except CaseIdCollision as e:
        print(f"\n❌ Case ID collision: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()


def run_pipeline(file_paths: List[str], workers: int = 1) -> Dict[str, int]:
    """
    Run ingest → process → store → optional clusters for the given PDF paths,
    processing cases in ``workers`` processes.

    Safe to call repeatedly in one process (models stay warm after first group).
    Returns ``{"parsed", "attempted", "stored"}``: cases found, cases left after the
    duplicate-URL gate, and cases written. A run is complete when ``stored == attempted``.
    """
    print("\n" + "="*60)
    print("Step 1: Ingesting PDF(s)...")
    print("="*60)
    from caselinker.ingestion.ingestion import ingest_multiple_pdfs
    from caselinker.pipeline import process_frame

    unread: List[str] = []
    if len(file_paths) == 1:
        from caselinker.ingestion.ingestion import ingest_file
        try:
            df = ingest_file(file_paths[0], file_type='pdf')
        except Exception as exc:
            unread.append(file_paths[0])
            print(f"❌ Cannot read {file_paths[0]}: {exc}", file=sys.stderr)
            df = _empty_ingest_frame()
        else:
            text = str(df.iloc[0].get('extracted_text', '') or '')
            source = str(df.iloc[0].get('source', 'unknown') or 'unknown')
            source_url = df.iloc[0].get('source_url')
            print(f"✓ Extracted {len(text):,} characters from {file_paths[0]}")
            print(f"✓ Detected source: {source}")
            if source_url:
                print(f"✓ Source URL: {source_url}")
    else:
        df = ingest_multiple_pdfs(file_paths, unread=unread)
        print(f"\n✓ Successfully ingested {len(df)} PDF file(s)")

    print("\n" + "="*60)
    print("Step 2: Processing cases (batch, extract features, merge ml and pattern approaches)...")
    print("="*60)
    db_path = get_database_path()
    fingerprint_storage = CaseStorage(db_path) if db_path else CaseStorage()
    fingerprint_index = fingerprint_storage.load_fingerprint_index()
    cases = process_frame(df, fingerprint_index=fingerprint_index, workers=workers) if len(df) else []
    if fingerprint_index.pending_duplicates:
        print(
            f"✓ fingerprint gate: skipped {len(fingerprint_index.pending_duplicates)} "
            "duplicate article(s) (same normalized text already has an id)"
        )
        for row in fingerprint_index.pending_duplicates[:20]:
            print(
                f"  duplicate_of {row.get('duplicate_of_case_id')} "
                f"from {row.get('source_file') or 'this ingest'}"
            )
    print(f"✓ Found {len(cases)} cases across all PDFs")

    print("\n" + "="*60)
    print("Step 3: Storing cases in database...")
    print("="*60)
    db_path = get_database_path()
    counts: Dict[str, int] = {}
    stored_count = store_cases(cases, db_path, ingest_paths=file_paths, counts=counts)
    print(f"✓ Stored {stored_count}/{len(cases)} cases in database")

    print("\n" + "="*60)
    print("Step 4: Summary")
    print("="*60)
    # Bulk ingest: skip full-corpus reload after every PDF (slow over Railway and
    # re-runs schema DDL). This-batch counts are enough when clusters are skipped.
    skip_clusters = os.environ.get("SKIP_PRECOMPUTE_CLUSTERS", "").strip().lower() in (
        "1", "true", "yes", "on",
    )
    all_stored_cases = []
    if skip_clusters:
        print(f"✓ This batch stored {stored_count}/{len(cases)} cases (skipping full DB recount)")
        sources = {}
        for case in cases:
            source = case.get("source", "Unknown")
            sources[source] = sources.get(source, 0) + 1
        print("\nThis batch by source:")
        for source, count in sorted(sources.items()):
            print(f"  - {source}: {count} cases")
    else:
        try:
            all_stored_cases = get_all_stored_cases(db_path)
            print(f"✓ Total cases in database: {len(all_stored_cases)}")
            sources = {}
            for case in all_stored_cases:
                source = case.get("source", "Unknown")
                sources[source] = sources.get(source, 0) + 1
            print("\nCases by source:")
            for source, count in sorted(sources.items()):
                print(f"  - {source}: {count} cases")
        except Exception as e:
            print(f"⚠️  Summary skipped ({e})")

    print("\n" + "="*60)
    print("Step 5: Pre-computing clusters...")
    print("="*60)
    if skip_clusters:
        print("Skipping cluster pre-compute (SKIP_PRECOMPUTE_CLUSTERS is set).")
    else:
        try:
            from caselinker.analysis.analysis import run_automated_analysis
            cluster_data = run_automated_analysis(all_stored_cases)
            if db_path:
                storage = CaseStorage(db_path)  # SQLite
            else:
                storage = CaseStorage()  # PostgreSQL
            stored = storage.store_precomputed_clusters(cluster_data, len(all_stored_cases))
            if stored:
                print(f"✓ Pre-computed clusters stored ({len(all_stored_cases)} cases)")
            else:
                print(f"❌ Failed to store pre-computed clusters ({len(all_stored_cases)} cases)")
        except Exception as e:
            print(f"⚠️  Warning: Could not pre-compute clusters: {e}")
            import traceback
            traceback.print_exc()
    return {"parsed": len(cases), "attempted": counts.get("attempted", len(cases)),
            "stored": counts.get("stored", stored_count), "unread": len(unread),
            "unread_files": list(unread)}


def _empty_ingest_frame():
    """An ingestion frame with no rows, for a run where no PDF could be read."""
    import pandas as pd

    return pd.DataFrame(columns=["source_file", "extracted_text", "source", "source_url"])


def get_database_path() -> Optional[str]:
    """
    Get database path from config or use default.
    Returns None if using PostgreSQL (DATABASE_URL set).
    
    Returns:
        Path to database file (SQLite) or None (PostgreSQL)
    """
    if os.getenv("DATABASE_URL"):
        return None  # PostgreSQL doesn't use file path
    scratch = os.getenv("CASELINKER_DB", "").strip()
    if scratch:
        return scratch
    try:
        from config import DATABASE_PATH
        return DATABASE_PATH
    except ImportError:
        return "caselinker.db"


def store_cases(
    cases: List[Dict[str, Any]],
    db_path: Optional[str],
    *,
    ingest_paths: Optional[Sequence[str]] = None,
    counts: Optional[Dict[str, int]] = None,
) -> int:
    """
    Store cases in the database.
    
    This abstracts storage operations to maintain layer boundaries.
    The main orchestration layer doesn't need to know about storage
    implementation details.
    
    Args:
        cases: List of case dictionaries to store
        db_path: Path to database file (SQLite) or None (PostgreSQL)
        ingest_paths: Original PDF paths supplied to the ingest command. These
            retain the directories that case source_file basenames omit.
        counts: When given, filled with ``attempted`` (cases left after the
            duplicate-URL gate, without the court cases no release is about) and ``stored``.
        
    Returns:
        Number of successfully stored cases
    """
    from caselinker.contracts import require_stored_case

    for case in cases:
        require_stored_case(case)
    from caselinker.processing.document_kinds import is_press_release

    if db_path:
        storage = CaseStorage(db_path)  # SQLite
    else:
        storage = CaseStorage()  # PostgreSQL (uses DATABASE_URL)

    # A row in ``cases`` is one press release. Other kinds have tables of their own, linked to it.
    read_from_filings = [case for case in cases if not is_press_release(case)]
    cases = [case for case in cases if is_press_release(case)]

    # Text-similarity novelty filter stays off (difflib over full case text).
    # Processing gate: do not write a case whose article URL is already held
    # by another source. Same-source repeats are a source-PDF problem.
    cases_to_store = cases
    try:
        from caselinker.processing.source_url_gate import drop_obvious_duplicate_cases

        cases_to_store, skipped = drop_obvious_duplicate_cases(
            cases,
            storage.list_source_url_rows(),
        )
        if skipped:
            print(
                f"✓ source_url gate: skipped {len(skipped)} obvious duplicate(s) "
                "(canonical URL already stored under another source)"
            )
            for row in skipped[:20]:
                print(
                    f"  {row['id']} ({row['source']}) duplicate_of "
                    f"{row['duplicate_of_case_id']} ({row['duplicate_of_source']})"
                )
            if len(skipped) > 20:
                print(f"  … +{len(skipped) - 20} more")
    except Exception as exc:
        print(f"⚠️  source_url gate skipped (ingest continues): {exc}")
        cases_to_store = cases

    try:
        import caselinker.processing.processing as processing
        from caselinker.storage.provenance import attach_ingest_provenance

        attach_ingest_provenance(
            storage,
            cases_to_store,
            source_files=ingest_paths,
            extractor_versions=processing.last_extraction_versions,
        )
    except Exception as exc:
        print(f"⚠️  Provenance attach skipped (ingest continues): {exc}")

    stored_count = storage.store_cases(cases_to_store) if cases_to_store else 0
    left_out: List[str] = []  # court cases that no release is about; nothing failed, so they are not attempts
    if read_from_filings:
        stored_count += storage.store_document_cases(read_from_filings, left_out)  # after the releases, so new ones are linked too
    if counts is not None:
        counts.update(attempted=len(cases_to_store) + len(read_from_filings) - len(left_out), stored=stored_count)
    return stored_count


def _normalize_text_for_exact_match(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text.strip().lower())


def _get_case_text(case: Dict[str, Any]) -> str:
    t = case.get("case_text")
    if not t and isinstance(case.get("raw_data"), dict):
        t = case.get("raw_data", {}).get("case_text")
    return t if isinstance(t, str) else ""


def _ncmec_novelty_corpus_year(case: Dict[str, Any]) -> Optional[int]:
    """2022–2024 NCMEC media / state PDFs only; other years pass through without this filter."""
    if str(case.get("source", "")).upper() != "NCMEC":
        return None
    sf = ""
    if isinstance(case.get("raw_data"), dict):
        sf = str(case.get("raw_data", {}).get("source_file") or "")
    if not sf:
        sf = str(case.get("source_file") or "")
    for y in (2024, 2023, 2022):
        if str(y) in sf:
            return y
    cid = str(case.get("id") or "")
    m = re.search(r"_(202[234])_\d{3}", cid, re.I)
    if m:
        return int(m.group(1))
    return None


def _is_ncmec_novelty_target(case: Dict[str, Any]) -> bool:
    return _ncmec_novelty_corpus_year(case) is not None


def _norm_text_duplicate_ratio(
    norm_candidate: str, pool_norm_texts: List[str], threshold: float
) -> bool:
    """True if normalized candidate is >= ``threshold`` similar to any pooled normalized text (difflib)."""
    if not norm_candidate:
        return False
    ln = len(norm_candidate)
    for other in pool_norm_texts:
        if not other:
            continue
        lo = len(other)
        if min(ln, lo) / max(ln, lo, 1) < 0.97:
            continue
        sm = difflib.SequenceMatcher(None, norm_candidate, other)
        if sm.quick_ratio() < threshold:
            continue
        if sm.ratio() >= threshold:
            return True
    return False


def _filter_incoming_cases_by_novelty(
    incoming_cases: List[Dict[str, Any]],
    storage: "CaseStorage",
    *,
    doj_similarity_threshold: float = 0.98,
    ncmec_norm_ratio_threshold: float = 0.99,
) -> List[Dict[str, Any]]:
    """
    Ordered novelty gate before insert:

    - **DOJ CEOS / DOJ ARCHIVES**: skip empty text; skip if normalized ``case_text`` already seen (DB or earlier
      in this batch); skip if ``calculate_case_similarity`` vs any case in the pool (DB + kept so
      far) is >= ``doj_similarity_threshold``.

    - **NCMEC (2022–2024 only)**: skip empty normalized text; skip exact normalized duplicate; skip
      if difflib ratio on **normalized** text vs pool is >= ``ncmec_norm_ratio_threshold``.
      Does **not** use ``calculate_case_similarity`` (NCMEC prose is structurally similar).

    - **All other sources**: pass through, but each kept row is added to the pool so later DOJ/NCMEC
      rows can match against them.
    """
    if not incoming_cases:
        return incoming_cases

    try:
        from caselinker.analysis.analysis import calculate_case_similarity
    except Exception:
        calculate_case_similarity = None

    DOJ_SOURCES = {"DOJ CEOS", "DOJ AI CSAM", "DOJ ARCHIVES", "DOJ SAFE CHILDHOOD"}

    pool: List[Dict[str, Any]] = list(storage.get_all_cases(include_raw_data=True))
    norm_seen: set[str] = set()
    pool_norm_texts: List[str] = []
    for ex in pool:
        nt = _normalize_text_for_exact_match(_get_case_text(ex))
        if nt:
            norm_seen.add(nt)
            pool_norm_texts.append(nt)

    out: List[Dict[str, Any]] = []
    dropped_doj_empty = dropped_doj_exact = dropped_doj_sim = 0
    dropped_ncmec_empty = dropped_ncmec_exact = dropped_ncmec_near = 0

    for c in incoming_cases:
        src_u = str(c.get("source", "")).upper()
        text = _get_case_text(c)
        ntext = _normalize_text_for_exact_match(text)

        if src_u in DOJ_SOURCES:
            if not ntext:
                dropped_doj_empty += 1
                continue
            if ntext in norm_seen:
                dropped_doj_exact += 1
                continue
            if calculate_case_similarity is not None:
                max_sim = 0.0
                # Only compare to other DOJ press rows — not the full AG/ICAC pool.
                for ex in pool:
                    ex_src = str(ex.get("source", "")).upper().replace("_", " ")
                    if ex_src not in DOJ_SOURCES:
                        continue
                    try:
                        sim = float(calculate_case_similarity(c, ex))
                    except Exception:
                        sim = 0.0
                    max_sim = max(max_sim, sim)
                    if max_sim >= doj_similarity_threshold:
                        break
                if max_sim >= doj_similarity_threshold:
                    dropped_doj_sim += 1
                    continue
            out.append(c)
            norm_seen.add(ntext)
            pool_norm_texts.append(ntext)
            pool.append(c)
            continue

        if _is_ncmec_novelty_target(c):
            if not ntext:
                dropped_ncmec_empty += 1
                continue
            if ntext in norm_seen:
                dropped_ncmec_exact += 1
                continue
            if _norm_text_duplicate_ratio(ntext, pool_norm_texts, ncmec_norm_ratio_threshold):
                dropped_ncmec_near += 1
                continue
            out.append(c)
            norm_seen.add(ntext)
            pool_norm_texts.append(ntext)
            pool.append(c)
            continue

        out.append(c)
        if ntext:
            norm_seen.add(ntext)
            pool_norm_texts.append(ntext)
        pool.append(c)

    if dropped_doj_empty or dropped_doj_exact or dropped_doj_sim:
        n_doj = sum(
            1 for x in incoming_cases if str(x.get("source", "")).upper() in DOJ_SOURCES
        )
        kept_doj = sum(1 for x in out if str(x.get("source", "")).upper() in DOJ_SOURCES)
        print(
            f"✓ DOJ novelty filter: kept {kept_doj}/{n_doj} "
            f"(dropped empty={dropped_doj_empty}, exact={dropped_doj_exact}, "
            f"similar={dropped_doj_sim}, threshold={doj_similarity_threshold:.2f})"
        )
    if dropped_ncmec_empty or dropped_ncmec_exact or dropped_ncmec_near:
        n_nc = sum(1 for x in incoming_cases if _is_ncmec_novelty_target(x))
        kept_nc = sum(1 for x in out if _is_ncmec_novelty_target(x))
        print(
            f"✓ NCMEC (2022–2024) novelty filter: kept {kept_nc}/{n_nc} "
            f"(dropped empty={dropped_ncmec_empty}, exact={dropped_ncmec_exact}, "
            f"norm-difflib>={ncmec_norm_ratio_threshold:.2f}={dropped_ncmec_near})"
        )

    return out


def get_all_stored_cases(db_path: Optional[str]) -> List[Dict[str, Any]]:
    """
    Retrieve all cases from the database.
    
    Args:
        db_path: Path to database file (SQLite) or None (PostgreSQL)
        
    Returns:
        List of all case dictionaries
    """
    if db_path:
        storage = CaseStorage(db_path)  # SQLite
    else:
        storage = CaseStorage()  # PostgreSQL (uses DATABASE_URL)
    return storage.get_all_cases()



if __name__ == "__main__":
    main()
