"""
processing
Extracts features, assigns comparison values, and fills case schema

This layer contains:
- pattern: Regex and pattern-based extraction
- ml: ML/NLP enhancements (experimental)
"""

from caselinker.processing.pattern import (
    case_batching,
    process_cases,
    extract_features,
    assign_comparison_values,
    extract_date_range,
    extract_victim_count,
    extract_case_demographics,
    extract_perpetrator_demographics,
    extract_relationship,
    extract_previous_conviction,
    extract_platforms,
    extract_evidence_volume,
    extract_investigation_info,
    extract_prosecution_outcome,
    extract_severity,
    extract_topics,
    extract_severity_phrases,
    extract_perpetrator_admissions,
    perpetrator_admission_themes,
)
from caselinker.processing.merge_processing import MergeProcessing, merge_processing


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
    'extract_perpetrator_admissions',
    'perpetrator_admission_themes',
    'MergeProcessing',
    'merge_processing',
]
