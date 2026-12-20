"""
processing - Backward Compatibility Module

This module provides backward compatibility for imports like:
    from caselinker.processing.processing import process_cases

It re-exports all functions from the pattern and Batching module.
"""

# Re-export everything from pattern and Batching
# Handle spaces in directory name using importlib
import importlib.util
import os
import sys
import time
from pathlib import Path
import pandas as pd
import re
from typing import Dict, Any, List
from datetime import datetime

# Try to import tqdm for progress bars, fallback gracefully if not available
try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False
    # Create a dummy tqdm that just returns the iterable unchanged
    def tqdm(iterable, *args, **kwargs):
        return iterable

# Import batching functions directly from batching module
_batching_path = Path(__file__).parent / "batching.py"
import caselinker.processing.batching as batching
try_append_source_url_continuation = batching.try_append_source_url_continuation
consume_same_line_slug_after_url = batching.consume_same_line_slug_after_url

# Import from pattern (ai_extraction_patterns lives in same directory)
_pattern_layer_dir = Path(__file__).parent / "pattern"
import caselinker.processing.pattern.pattern_processing as pattern_processing
# Import batching functions directly from batching module (shared by both layers)
case_batching = batching.case_batching
clean_artifacts_from_text = batching.clean_artifacts_from_text
clean_urls_from_text = batching.clean_artifacts_from_text  # Backward compatibility alias

# Import pattern processing functions
_pattern_process_cases = pattern_processing.process_cases
extract_features = pattern_processing.extract_features
assign_comparison_values = pattern_processing.assign_comparison_values
extract_date_range = pattern_processing.extract_date_range
extract_victim_count = pattern_processing.extract_victim_count
extract_case_demographics = pattern_processing.extract_case_demographics
extract_perpetrator_demographics = pattern_processing.extract_perpetrator_demographics
extract_relationship = pattern_processing.extract_relationship
extract_previous_conviction = pattern_processing.extract_previous_conviction
extract_platforms = pattern_processing.extract_platforms
extract_evidence_volume = pattern_processing.extract_evidence_volume
extract_investigation_info = pattern_processing.extract_investigation_info
extract_prosecution_outcome = pattern_processing.extract_prosecution_outcome
extract_severity = pattern_processing.extract_severity
extract_topics = pattern_processing.extract_topics
extract_severity_phrases = pattern_processing.extract_severity_phrases

import importlib
merge_module = importlib.import_module("caselinker.processing.merge_processing")

MergeProcessing = merge_module.MergeProcessing
merge_processing = merge_module.merge_processing

# Import NER extractor from ml
_ml_layer_path = Path(__file__).parent / "ml" / "ner_extraction.py"
import caselinker.processing.ml.ner_extraction as ner_module
NERExtractor = ner_module.NERExtractor
create_primary_ner_extractor = ner_module.create_primary_ner_extractor

# Import semantic concept detector from ml
_semantic_path = Path(__file__).parent / "ml" / "semantic_concepts.py"
import caselinker.processing.ml.semantic_concepts as semantic_module
SemanticConcepts = semantic_module.SemanticConcepts

# CaseLinker 3.0 assertions / resolution (assertions.py is loaded once by merge_processing)
assertions_module = merge_module._assertions()
_llm_path = Path(__file__).parent / "ml" / "llm_extraction.py"
import caselinker.processing.ml.llm_extraction as llm_module
# Pins for the extraction_runs row of the most recent process_cases() call.
last_extraction_versions: Dict[str, str] = {}


def _extraction_versions(ner_backend: str, llm_cfg: Any, llm_digest: Any) -> Dict[str, str]:
    try:
        import stanza
        stanza_version = f"stanza {stanza.__version__}" if ner_backend == "stanza" else ner_backend
    except Exception:
        stanza_version = ner_backend
    versions = {
        "ner_backend": ner_backend,
        "stanza_version": stanza_version,
        "rule_set_version": assertions_module.resolution.RULE_SET_VERSION,
        "pattern_layer_version": assertions_module.patterns.REGEX_VERSION,
        "compiled_rules": ",".join(r["id"] for r in assertions_module.compiled_rules.APPROVED) or "none",
        **assertions_module.spacy_patterns.spacy_status(),
        "extraction_mode": "deterministic",
    }
    if llm_cfg:
        versions.update({
            "extraction_mode": "llm",
            "llm_provider": llm_cfg["provider"],
            "llm_model": llm_cfg["model"],
            "llm_model_digest": llm_digest,
            "prompt_id": f"{llm_module.PROMPT_ID}@{llm_module.PROMPT_SHA}",
        })
    return versions


def _extract_source_url(case_text: str) -> str:
    """Extract URL only from `Source: <url>` lines."""
    if not isinstance(case_text, str) or not case_text:
        return ""
    lines = case_text.splitlines()
    break_re = re.compile(r"^(?:[A-Za-z][A-Za-z ]{0,40}:|Case\s+\d+\s*:)", re.IGNORECASE)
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
            if not nxt or break_re.match(nxt):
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
        return url.rstrip('.,);]')
    return ""


def process_cases(df, fingerprint_index=None):
    """
    Process cases: batch → pattern extract → NER extract → merge → comparison values.
    
    Expects ingestion DataFrame rows with ``extracted_text`` (or the column name your
    ingestion step uses), ``source`` (e.g. NCMEC, AZICAC, ALEA, VT AG), ``source_file``,
    and optional ``source_url``.
    
    Pipeline:
    1. Batch cases using batching.py
    2. Extract pattern features using pattern
    3. Extract NER features using ml (if available)
    4. Merge: ages, sentences, and CyberTip origin from resolve_v3.0; organizations and locations from pattern plus NER
    5. Assign comparison values
    6. Return cases ready for storage
    
    Args:
        df: DataFrame from ingestion layer (parsed PDF data with 'extracted_text')
        
    Returns:
        List of structured case dictionaries ready for storage
    """
    from caselinker.contracts import require_ingestion_frame, require_stored_case

    require_ingestion_frame(df)
    # NER: Stanza primary; transformers only when Stanza cannot load (see create_primary_ner_extractor)
    ner_extractor = None
    ner_backend = "none"
    try:
        ner_extractor = create_primary_ner_extractor()
        if ner_extractor is not None:
            ner_backend = ner_extractor.active_backend
    except Exception:
        ner_extractor = None
        ner_backend = "none"
    if HAS_TQDM and ner_backend != "none":
        tqdm.write(f"NER backend: {ner_backend}")
    elif ner_backend != "none":
        print(f"NER backend: {ner_backend}", file=sys.stderr)

    # Initialize semantic concepts detector (optional; ML deps may be missing)
    semantic_detector = None
    try:
        semantic_detector = SemanticConcepts()
        if not semantic_detector.is_available():
            semantic_detector = None
    except Exception:
        semantic_detector = None
    
    processed_cases = []
    merger = MergeProcessing()

    # LLM layer is additive: only when CASELINKER_LLM=1 and the provider answers.
    llm_cfg = llm_cache = llm_digest = None
    if llm_module.llm_enabled():
        llm_cfg = llm_module.llm_config()
        llm_digest = llm_module.model_digest(llm_cfg)
        if llm_digest.startswith(("unreachable", "model_not_pulled")):
            print(f"⚠️  LLM layer disabled for this run ({llm_digest}); deterministic-only", file=sys.stderr)
            llm_cfg = None
        else:
            llm_cache = llm_module.LLMCache(llm_cfg["cache_path"])
    global last_extraction_versions
    last_extraction_versions = _extraction_versions(ner_backend, llm_cfg, llm_digest)

    profile = os.environ.get("CASELINKER_PROFILE", "").strip().lower() in ("1", "true", "yes", "on")
    stages = {"batching": 0.0, "stanza": 0.0, "pattern": 0.0, "minilm": 0.0, "spacy": 0.0,
              "assertions": 0.0, "resolve": 0.0, "merge": 0.0}

    # First pass: Collect all case batches to get total count for progress bar
    all_case_batches = []
    t_batch = time.perf_counter()
    for idx, row in df.iterrows():
        extracted_text = row.get('extracted_text', '')
        source = row.get('source', 'unknown')
        source_file = row.get('source_file', 'unknown')
        
        # Step 1: Batch cases (batching.py handles its own logic)
        org_name = source.lower() if source and source != 'unknown' else 'case'
        if org_name == 'case' and source_file:
            org_match = re.search(r'([A-Z]+)', source_file)
            if org_match:
                org_name = org_match.group(1).lower()
        
        case_batches = case_batching(
            extracted_text,
            org_name=org_name,
            source=source,
            source_file=source_file,
            fingerprint_index=fingerprint_index,
        )
        
        # Store batches with metadata for processing
        for case_batch in case_batches:
            all_case_batches.append({
                'case_batch': case_batch,
                'source': source,
                'source_file': source_file,
                'source_url': row.get('source_url'),
            })
    stages["batching"] = time.perf_counter() - t_batch
    
    # Second pass: Process all cases with progress bar
    total_cases = len(all_case_batches)
    if total_cases == 0:
        return processed_cases
    
    # Feature extract → batched semantic encode → NER merge.
    ner_by_case_id: Dict[str, Any] = {}
    if (
        ner_extractor
        and ner_extractor.is_available()
        and getattr(ner_extractor, "backend", None) == "stanza"
        and getattr(ner_extractor, "_stanza_use_bulk", False)
    ):
        prefetch_texts: List[str] = []
        prefetch_ids: List[str] = []
        for batch_info in all_case_batches:
            case_batch = batch_info["case_batch"]
            text = (case_batch.get("case_text") or "").strip()
            cid = case_batch.get("case_id")
            if text and cid:
                prefetch_texts.append(text)
                prefetch_ids.append(cid)
        if prefetch_texts:
            t_stanza = time.perf_counter()
            if HAS_TQDM:
                tqdm.write(
                    f"Stanza NER bulk prefetch: {len(prefetch_texts)} cases "
                    f"(batch_size={getattr(ner_extractor, '_stanza_batch_size', 16)})",
                    file=sys.stderr,
                )
                with tqdm(total=len(prefetch_texts), desc="Stanza NER", unit="case") as ner_bar:
                    prefetched = ner_extractor.extract_entities_bulk(
                        prefetch_texts, on_progress=ner_bar.update
                    )
            else:
                print(
                    f"Stanza NER bulk prefetch: {len(prefetch_texts)} cases",
                    file=sys.stderr,
                )
                prefetched = ner_extractor.extract_entities_bulk(prefetch_texts)
            for cid, entities in zip(prefetch_ids, prefetched):
                ner_by_case_id[cid] = entities
            stages["stanza"] = time.perf_counter() - t_stanza

    if HAS_TQDM:
        extract_iterator = tqdm(
            all_case_batches,
            desc="Extracting features",
            unit="case",
            total=total_cases,
        )
    else:
        extract_iterator = all_case_batches

    work: List[tuple] = []
    t_pattern = time.perf_counter()
    for batch_info in extract_iterator:
        case_batch = batch_info['case_batch']
        source = batch_info['source']
        source_file = batch_info['source_file']

        raw_case = {
            'case_text': case_batch.get('case_text'),
            'month_year': case_batch.get('month_year'),
            'month': case_batch.get('month'),
            'year': case_batch.get('year'),
            'case_id': case_batch.get('case_id'),
            'source': source,
            'source_file': source_file,
        }
        row_source_url = batch_info.get('source_url')
        if isinstance(row_source_url, str) and row_source_url.strip():
            raw_case['source_url'] = row_source_url.strip()
        if 'state' in case_batch:
            raw_case['state'] = case_batch['state']
        if 'source_url' in case_batch:
            raw_case['source_url'] = case_batch['source_url']
        if not raw_case.get('source_url'):
            inferred_url = _extract_source_url(raw_case.get('case_text', ''))
            if inferred_url:
                raw_case['source_url'] = inferred_url

        pattern_features = extract_features(raw_case)
        work.append((batch_info, pattern_features, raw_case))
    stages["pattern"] = time.perf_counter() - t_pattern

    if semantic_detector and semantic_detector.is_available() and work:
        try:
            if HAS_TQDM:
                tqdm.write(f"Semantic concepts: batch-encoding {len(work)} cases…")
            else:
                print(
                    f"Semantic concepts: batch-encoding {len(work)} cases…",
                    file=sys.stderr,
                )
            t_mini = time.perf_counter()
            semantic_detector.enhance_cases_with_concepts([w[1] for w in work])
            stages["minilm"] = time.perf_counter() - t_mini
        except Exception:
            pass

    spacy_by_id: Dict[str, Any] = {}
    nlp = assertions_module.spacy_patterns.load_spacy()
    if nlp is not None and work:
        if HAS_TQDM:
            tqdm.write(f"spaCy parse: {len(work)} cases")
        else:
            print(f"spaCy parse: {len(work)} cases", file=sys.stderr)
        pairs = [(raw.get("case_id"), raw.get("case_text") or "") for _, _, raw in work]
        t_spacy = time.perf_counter()
        parsed = nlp.pipe((text for _, text in pairs), batch_size=8)
        for (cid, _), doc in zip(pairs, parsed):
            if cid:
                spacy_by_id[cid] = doc
        stages["spacy"] = time.perf_counter() - t_spacy

    if HAS_TQDM:
        merge_iterator = tqdm(work, desc="Processing cases", unit="case", total=len(work))
    else:
        merge_iterator = work

    for batch_info, pattern_features, raw_case in merge_iterator:
        ner_entities = None
        if ner_extractor and ner_extractor.is_available():
            case_text = raw_case.get('case_text', '')
            cid = raw_case.get('case_id')
            if case_text:
                try:
                    if cid and cid in ner_by_case_id:
                        ner_entities = ner_by_case_id[cid]
                    else:
                        ner_entities = ner_extractor.extract_entities(case_text)
                except Exception:
                    ner_entities = None

        case_text = raw_case.get('case_text') or ''
        year = raw_case.get('year')
        t_assert = time.perf_counter()
        assertions = assertions_module.collect_assertions(
            case_text,
            case_id=raw_case.get('case_id') or '',
            ner_entities=ner_entities,
            batch_year=int(year) if str(year or '').isdigit() else None,
            doc_kind=raw_case.get('document_kind') or 'press_release',
            spacy_doc=spacy_by_id.get(raw_case.get('case_id')),
        )
        stages["assertions"] += time.perf_counter() - t_assert
        batch_date = (pattern_features.get('date_range') or {}).get('start')
        t_resolve = time.perf_counter()
        resolutions = assertions_module.resolve(assertions, batch_date=batch_date, text=case_text)
        stages["resolve"] += time.perf_counter() - t_resolve
        if llm_cfg:
            llm_assertions, _meta = llm_module.run_llm(
                case_text, resolutions, assertions, assertions_module.gate_assertion,
                cfg=llm_cfg, cache=llm_cache, digest=llm_digest,
            )
            if llm_assertions:
                assertions = assertions + llm_assertions
                resolutions = assertions_module.resolve(assertions, batch_date=batch_date, text=case_text)

        t_merge = time.perf_counter()
        merged_features = merger.merge_features(
            pattern_features, ner_entities, assertions=assertions, resolutions=resolutions
        )
        case_with_values = assign_comparison_values(merged_features)
        stages["merge"] += time.perf_counter() - t_merge

        timestamp = datetime.now().isoformat()
        case_with_values['created_at'] = timestamp
        case_with_values['updated_at'] = timestamp

        processed_cases.append(require_stored_case(case_with_values))

    if profile and processed_cases:
        n = len(processed_cases)
        print(f"PROFILE cases={n}", file=sys.stderr)
        for name, seconds in stages.items():
            print(f"PROFILE {name:12} {seconds:8.2f}s  {seconds / n:6.3f}s/case", file=sys.stderr)

    return processed_cases

__all__ = [
    'case_batching',
    'process_cases',
    'extract_features',
    'assign_comparison_values',
    'extract_date_range',
    'extract_victim_count',
    'extract_case_demographics',
    'extract_perpetrator_demographics',
    'extract_relationship',
    'extract_previous_conviction',
    'extract_platforms',
    'extract_evidence_volume',
    'extract_investigation_info',
    'extract_prosecution_outcome',
    'extract_severity',
    'extract_topics',
    'extract_severity_phrases',
    'clean_urls_from_text',  # Backward compatibility
    'clean_artifacts_from_text',
    'MergeProcessing',      # Intersection class
    'merge_processing',     # Convenience function
    'NERExtractor',         # ml NER extractor
]
