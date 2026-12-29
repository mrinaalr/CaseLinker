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
from contextlib import closing
from itertools import islice
from pathlib import Path
import pandas as pd
import re
from typing import Dict, Any, Iterator, List
from datetime import datetime

from tqdm import tqdm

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


# Cases handed to a process at a time. spaCy reads them together.
_CASES_PER_TASK = 8


def _raw_case(case_batch: Dict[str, Any], source: str, source_file: str, row_source_url: Any) -> Dict[str, Any]:
    raw_case = {
        'case_text': case_batch.get('case_text'),
        'month_year': case_batch.get('month_year'),
        'month': case_batch.get('month'),
        'year': case_batch.get('year'),
        'case_id': case_batch.get('case_id'),
        'source': source,
        'source_file': source_file,
    }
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
    return raw_case


def _entities(raw_cases: List[Dict[str, Any]], ner_extractor: Any, seconds: Dict[str, float]) -> Iterator[Any]:
    """Yield what NER found in each case, or None. Stanza reads the texts in chunks, so the
    first cases can move on while it reads the next ones."""
    if not (ner_extractor and ner_extractor.is_available()):
        yield from (None for _ in raw_cases)
        return
    if not (getattr(ner_extractor, "backend", None) == "stanza" and getattr(ner_extractor, "_stanza_use_bulk", False)):
        for raw_case in raw_cases:
            try:
                yield ner_extractor.extract_entities(raw_case["case_text"]) if raw_case.get("case_text") else None
            except Exception:
                yield None
        return

    from caselinker.processing.ml.stanza_cache import StanzaCache, cache_path

    path = cache_path()
    cache = StanzaCache(path, ner_extractor.stanza_pipeline.model) if path else None
    texts = [(raw_case.get("case_text") or "").strip() for raw_case in raw_cases]
    size = ner_extractor._stanza_batch_size
    try:
        with tqdm(total=sum(map(bool, texts)), desc="Stanza NER", unit="case") as bar:
            for start in range(0, len(texts), size):
                chunk = texts[start : start + size]
                clock = time.perf_counter()
                found = iter(ner_extractor.extract_entities_bulk(
                    [text for text in chunk if text], on_progress=bar.update, cache=cache
                ))
                seconds["stanza"] += time.perf_counter() - clock
                yield from [next(found) if text else None for text in chunk]
    finally:
        if cache is not None:
            cache.close()


def _set_up_worker() -> None:
    """Load spaCy before the first task."""
    assertions_module.spacy_patterns.load_spacy()


def _extract_cases(task, llm=None):
    """Turn a few cases into stored-case dicts: everything after Stanza and MiniLM.

    ``task`` is a list of ``(raw_case, ner_entities, semantic_severity)``. Runs in the
    main process or in a worker. Returns the cases and the seconds each stage took.
    """
    from caselinker.contracts import require_stored_case

    seconds = dict.fromkeys(("pattern", "spacy", "assertions", "resolve", "merge"), 0.0)
    clock = time.perf_counter()

    def lap(stage: str) -> None:
        nonlocal clock
        now = time.perf_counter()
        seconds[stage] += now - clock
        clock = now

    features = []
    for raw_case, _, semantic_severity in task:
        pattern_features = extract_features(raw_case)
        if semantic_severity is not None:
            pattern_features.setdefault("ml_features", {})["semantic_severity"] = semantic_severity
        features.append(pattern_features)
    lap("pattern")

    nlp = assertions_module.spacy_patterns.load_spacy()
    parsed = [None] * len(task)
    if nlp is not None:
        parsed = list(nlp.pipe((raw.get("case_text") or "" for raw, _, _ in task), batch_size=_CASES_PER_TASK))
    lap("spacy")

    merger = MergeProcessing()
    cases = []
    for (raw_case, ner_entities, _), pattern_features, spacy_doc in zip(task, features, parsed):
        case_text = raw_case.get('case_text') or ''
        year = raw_case.get('year')
        assertions = assertions_module.collect_assertions(
            case_text,
            case_id=raw_case.get('case_id') or '',
            ner_entities=ner_entities,
            batch_year=int(year) if str(year or '').isdigit() else None,
            doc_kind=raw_case.get('document_kind') or 'press_release',
            spacy_doc=spacy_doc,
        )
        lap("assertions")
        batch_date = (pattern_features.get('date_range') or {}).get('start')
        resolutions = assertions_module.resolve(assertions, batch_date=batch_date, text=case_text)
        lap("resolve")
        if llm:
            llm_assertions, _meta = llm_module.run_llm(
                case_text, resolutions, assertions, assertions_module.gate_assertion, **llm
            )
            if llm_assertions:
                assertions = assertions + llm_assertions
                resolutions = assertions_module.resolve(assertions, batch_date=batch_date, text=case_text)
            clock = time.perf_counter()

        merged_features = merger.merge_features(
            pattern_features, ner_entities, assertions=assertions, resolutions=resolutions
        )
        case_with_values = assign_comparison_values(merged_features)
        timestamp = datetime.now().isoformat()
        case_with_values['created_at'] = timestamp
        case_with_values['updated_at'] = timestamp
        cases.append(require_stored_case(case_with_values))
        lap("merge")
    return cases, seconds


def process_cases(df, fingerprint_index=None, workers: int = 1):
    """
    Process cases: batch → pattern extract → NER extract → merge → comparison values.
    
    Expects ingestion DataFrame rows with ``extracted_text`` (or the column name your
    ingestion step uses), ``source`` (e.g. NCMEC, AZICAC, ALEA, VT AG), ``source_file``,
    and optional ``source_url``.
    
    Pipeline:
    1. Batch cases using batching.py
    2. Extract NER features using ml (if available)
    3. Extract pattern features using pattern
    4. Merge: ages, sentences, and CyberTip origin from resolve_v3.0; organizations and locations from pattern plus NER
    5. Assign comparison values
    6. Return cases ready for storage

    Stanza and MiniLM run in this process, one copy of each. With ``workers`` above 1,
    that many processes do the rest. The cases come back the same, in the same order.
    
    Args:
        df: DataFrame from ingestion layer (parsed PDF data with 'extracted_text')
        workers: Processes for the steps after the models. The LLM layer always uses one.
        
    Returns:
        List of structured case dictionaries ready for storage
    """
    from caselinker.contracts import require_ingestion_frame

    if workers < 1:
        raise ValueError("workers must be 1 or more")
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
    if ner_backend != "none":
        tqdm.write(f"NER backend: {ner_backend}", file=sys.stderr)

    # Initialize semantic concepts detector (optional; ML deps may be missing)
    semantic_detector = None
    try:
        semantic_detector = SemanticConcepts()
        if not semantic_detector.is_available():
            semantic_detector = None
    except Exception:
        semantic_detector = None

    # LLM layer is additive: only when CASELINKER_LLM=1 and the provider answers.
    llm = llm_cfg = llm_digest = None
    if llm_module.llm_enabled():
        llm_cfg = llm_module.llm_config()
        llm_digest = llm_module.model_digest(llm_cfg)
        if llm_digest.startswith(("unreachable", "model_not_pulled")):
            print(f"⚠️  LLM layer disabled for this run ({llm_digest}); deterministic-only", file=sys.stderr)
            llm_cfg = None
        else:
            llm = {"cfg": llm_cfg, "cache": llm_module.LLMCache(llm_cfg["cache_path"]), "digest": llm_digest}
    global last_extraction_versions
    last_extraction_versions = _extraction_versions(ner_backend, llm_cfg, llm_digest)

    seconds = {"batching": 0.0, "stanza": 0.0, "minilm": 0.0, "pattern": 0.0, "spacy": 0.0,
               "assertions": 0.0, "resolve": 0.0, "merge": 0.0}

    clock = time.perf_counter()
    raw_cases: List[Dict[str, Any]] = []
    for idx, row in df.iterrows():
        source = row.get('source', 'unknown')
        source_file = row.get('source_file', 'unknown')

        # Batch cases (batching.py handles its own logic)
        org_name = source.lower() if source and source != 'unknown' else 'case'
        if org_name == 'case' and source_file:
            org_match = re.search(r'([A-Z]+)', source_file)
            if org_match:
                org_name = org_match.group(1).lower()

        case_batches = case_batching(
            row.get('extracted_text', ''),
            org_name=org_name,
            source=source,
            source_file=source_file,
            fingerprint_index=fingerprint_index,
        )
        for case_batch in case_batches:
            raw_cases.append(_raw_case(case_batch, source, source_file, row.get('source_url')))
    seconds["batching"] = time.perf_counter() - clock
    if not raw_cases:
        return []

    semantic: List[Any] = [None] * len(raw_cases)
    if semantic_detector:
        tqdm.write(f"Semantic concepts: batch-encoding {len(raw_cases)} cases…", file=sys.stderr)
        clock = time.perf_counter()
        try:
            found = semantic_detector.enhance_cases_with_concepts(
                [{"case_text": raw_case.get("case_text")} for raw_case in raw_cases]
            )
            semantic = [case["ml_features"]["semantic_severity"] for case in found]
        except Exception:
            pass
        seconds["minilm"] = time.perf_counter() - clock

    def tasks():
        """Read the next cases with Stanza, then hand them out a few at a time."""
        ready = zip(raw_cases, _entities(raw_cases, ner_extractor, seconds), semantic)
        while task := list(islice(ready, _CASES_PER_TASK)):
            yield task

    if llm or len(raw_cases) <= _CASES_PER_TASK:
        workers = 1
    if workers > 1:
        from caselinker.parallel import map_in_order

        done = map_in_order(_extract_cases, tasks(), workers, setup=_set_up_worker, keep=True)
    else:
        done = (_extract_cases(task, llm) for task in tasks())

    processed_cases = []
    with closing(done), tqdm(total=len(raw_cases), desc="Processing cases", unit="case") as bar:
        for cases, took in done:
            processed_cases.extend(cases)
            for stage, spent in took.items():
                seconds[stage] += spent
            bar.update(len(cases))

    if os.environ.get("CASELINKER_PROFILE", "").strip().lower() in ("1", "true", "yes", "on"):
        n = len(processed_cases)
        print(f"PROFILE cases={n} workers={workers}", file=sys.stderr)
        for name, spent in seconds.items():
            print(f"PROFILE {name:12} {spent:8.2f}s  {spent / n:6.3f}s/case", file=sys.stderr)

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
