"""
processing

Purpose: Extract features, assign comparison values, fill in basic schema, and prepare cases for clustering and analysis.

Design Ideas from Architecture:
- Select data to keep
- Assign cases values (for compare)
- Fill in case schema for each case according to Case Entity Schema:
  - id, source, date_range
  - Case Context (anonymized): victim_count, case_demographics
  - Perpetrator Context (anonymized): perpetrator_count, perpetrator_demographics, relationship_to_victim, previous_conviction
  - Technology & Methods: platforms_used (alphabetical set, not a pathway); platform_events
    and platform_transitions (first mention, and moves the text states);
    investigation_technology,
    anonymization_network, p2p_clients (in extracted_features JSON)
  - Content Classification: case_topics includes ``ai_csam`` (AI-generated / synthetic CSAM product),
    ``sextortion`` (regex: sextort*, sexual extortion, related blackmail/threat phrasing),
    ``project_safe_childhood`` (Project Safe Childhood initiative mention)
  - Law Enforcement: prosecution_outcome (agencies/orgs in extracted_features)
  - Content Classification: severity_indicators, case_topics
  - Raw/Original Data: raw_data, extracted_features
  - Metadata: created_at, updated_at
"""

import pandas as pd
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

# Import batching functions from shared batching module
import sys
from pathlib import Path
_batching_path = Path(__file__).parent.parent / "batching.py"
import importlib.util
import caselinker.processing.batching as batching
try_append_source_url_continuation = batching.try_append_source_url_continuation
consume_same_line_slug_after_url = batching.consume_same_line_slug_after_url

# Import batching functions
case_batching = batching.case_batching
clean_artifacts_from_text = batching.clean_artifacts_from_text
clean_urls_from_text = batching.clean_artifacts_from_text  # Backward compatibility alias

_perp_adm_path = Path(__file__).parent / "perpetrator_admissions.py"
import caselinker.processing.pattern.perpetrator_admissions as _perp_adm_mod
from caselinker.processing.field_assertions.span_gate import sentence_at as _sentence_at
extract_perpetrator_admissions = _perp_adm_mod.extract_perpetrator_admissions
perpetrator_admission_themes = _perp_adm_mod.perpetrator_admission_themes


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


# case_batching and all batching functions are now imported from batching module
# Removed: case_batching, _batch_azicac_cases, _batch_ncmec_cases, _batch_ncmec_2024_cases, _batch_ncmec_media_cases
# These are now in ../batching.py

# Production topic: CSAM / explicit media-creation phrasing only. Bare "created" or "produced"
# are excluded (e.g. "created new program", "produced evidence"). Optional words allowed
# between verb and object (e.g. "created bad videos").
_PRODUCTION_TOPIC_RE = re.compile(
    r"""
    \bproduction\s+of\b
    | \bminor\s+production\b
    | \bproduced\s+(?:\S+\s+){0,5}(?:movies?|videos?|images?|photos?|child|csam|material|child\s+porn(?:ography)?|child\s+sexual\s+abuse\s+material)\b
    | \bcreated\s+(?:\S+\s+){0,5}(?:movies?|videos?|images?|photos?|child|csam|child\s+porn(?:ography)?|child\s+sexual\s+abuse\s+material)\b
    | \bmade\s+(?:\S+\s+){0,5}(?:movies?|videos?|images?|photos?)\b
    | \btook\s+(?:\S+\s+){0,5}photos?\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# CSAM/media object tail (aligned with _PRODUCTION_TOPIC_RE); used for context-gated distribution cues.
_CSAM_MEDIA_OBJECT = (
    r"movies?|videos?|images?|photos?|child|csam|material|"
    r"child\s+porn(?:ography)?|child\s+sexual\s+abuse\s+material|pornograph\w*"
)

# Distribution topic: safe stems fire freely; trad* only with CSAM/exchange context (see _TRAFFICKING_TOPIC_RE).
_DISTRIBUTION_TOPIC_RE = re.compile(
    rf"""
    \bdistribut\w*\b
    | \bdisseminat\w*\b
    | \bexchang\w*\b
    | \b(?:trad(?:e|ed|ing)|traded)\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b
    | (?:{_CSAM_MEDIA_OBJECT})\b(?:\s+\S+){{0,5}}\s+(?:trad(?:e|ed|ing)|traded)\b
    | \b(?:trad(?:e|ed|ing)|traded)\b[^\n]{{0,50}}\bexchang\w*\b
    | \bexchang\w*\b[^\n]{{0,50}}\b(?:trad(?:e|ed|ing)|traded)\b
    | \btransmission\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b
    | \bshar(?:e|ed|ing)\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b
    | \bupload(?:ed|ing)\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Possession topic: CSAM-proximity required; dissemination owned by _DISTRIBUTION_TOPIC_RE.
_POSSESSION_TRIGGER_RE = re.compile(
    r"\b(trading|downloading|possessing|collecting|possessed|traded|possession)\b",
    re.IGNORECASE,
)

# Expanded CSAM anchor for possession proximity (literal + indirect phrasing).
_CSAM_POSSESSION_ANCHOR_RE = re.compile(
    r"""
    \bcsam\b
    | \bchild\s+porn(?:ography)?\b
    | \bchild\s+sexual\s+abuse\s+materials?\b
    | \bchild\s+(?:sexually\s+)?abusive\s+material\b
    | \bchild\s+exploitation\s+material\b
    | \bsexual\s+exploitation\s+of\s+(?:a\s+)?(?:child|minor)\b
    | \bsexually\s+exploitative\s+material\s+(?:of\s+)?(?:a\s+)?(?:child|minor)\b
    | \bmatter\s+portraying\b
    | \bobscene\s+(?:material|matter|sexual\s+performance)\b
    | \bsexual\s+performance\s+by\s+(?:a\s+)?(?:child|minor)\b
    | \b(?:possession|possessing|possessed)\s+(?:of\s+)?(?:a\s+)?(?:sexual\s+performance|obscene)\b
    | \bsexual\s+performance\b
    | \blascivious\b
    | \bsexually\s+explicit\s+(?:material|conduct|matter|images?|videos?)\b
    | \b(?:illicit|explicit|illegal|inappropriate)\s+(?:images?|photos?|videos?|files?|material|content)\b
    | \b(?:images?|photos?|pictures?|videos?|files?|materials?|depictions?|movies?|
         media|recordings?)\s+(?:of|depicting|involving|showing)\s+
         (?:[\w\-]+\s+){0,6}(?:child|children|minor|minors|juvenile|juveniles|underage|
         under\s+age|prepubescent|infant|young\s+(?:boy|girl)|little\s+(?:boy|girl))\b
    | \b(?:child|children|minor|minors|juvenile|underage)\s+(?:[\w\-]+\s+){0,4}
         (?:images?|photos?|videos?|pictures?|pornography|porn|exploitation|abuse\s+material)\b
    | \bdepictions?\s+of\s+minors?\s+engaged\s+in\s+sexually\s+explicit\b
    | \bminors?\s+engaged\s+in\s+sexually\s+explicit\b
    | \bvisual\s+recordings?\s+(?:of\s+sexually\s+explicit\s+conduct\s+)?involving\s+(?:children|minors)\b
    | \bpornograph\w*\s+involving\s+(?:juvenile|minor|child|children)\b
    | \bporn(?:ography)?\s+(?:allegedly\s+)?found\s+in\s+(?:[\w\-']+\s+){0,2}possession\b
    | \bfiles?\s+depicting\s+(?:[\w\-]+\s+){0,3}(?:minor|minors|child|children)\b
    | \bcollection\s+of\s+(?:[\w\-]+\s+){0,4}(?:videos?|images?|photos?|files?)\b
    | \bmaterials?\s+(?:prohibited|depicting)\b
    | \bpossessing\s+matter\s+portraying\b
    | \bchild\s+pornograph\w*\b
    | \b(?:aggravated\s+)?possession\s+of\s+(?:[\w\-]+\s+){0,4}(?:child|minor|sexually|obscene|abusive)\b
    | \bpossessing\s+(?:[\w\-]+\s+){0,5}(?:child|minor|illicit|obscene|sexual|pictures?|photos?|videos?|material)\b
    | \bpossessed\s+(?:[\w\-]+\s+){0,5}(?:child|minor|illicit|dozens|over|similar|pictures?|photos?|videos?)\b
    | \b(?:downloaded\s+and\s+)?possessed\s+over\s+\d+\s+(?:[\w\-]+\s+){0,3}(?:child|illicit|sexual)\b
    | \bpossessing\s+(?:pictures?|photos?|videos?|material)\s+(?:that\s+)?(?:appeared\s+to\s+show|involving|depicting)\b
    | \bnudity[- ]oriented\s+material\b
    | \bsexually\s+oriented\s+matter\s+involving\s+(?:a\s+)?minor\b
    | \bobscene\s+matter\s+containing\s+visual\s+(?:depiction|deception)\b
    | \bgraphic\s+images?\s+of\s+(?:[\w\-]+\s+){0,3}(?:child|girl|boy|minor)\b
    | \bvisual\s+medium\s+of\s+sexual\s+exploitation\s+of\s+(?:children|minors)\b
    | \bpossession\s+of\s+visual\s+medium\s+of\s+sexual\s+exploitation\b
    | \bpossessing\s+childlike\s+sex\s+dolls?\b
    | \bchildlike\s+sex\s+dolls?\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Explicit CSAM possession charge phrasing (required when trigger is drug/firearm possession).
_POSSESSION_CSAM_CHARGE_RE = re.compile(
    r"""
    \b(?:possess\w*|collect\w*)\s+(?:of\s+)?(?:[\w\-]+\s+){0,8}
    (?:child\s+(?:porn|sexual|exploitation|sexually\s+abusive)|sexual\s+performance|obscene|
       illicit|visual\s+medium\s+of\s+sexual\s+exploitation|sexually\s+(?:explicit|exploitative)|
       (?:images?|photos?|videos?|files?|material|depictions?|matter)\s+(?:of|depicting|involving|
       portraying)\s+(?:[\w\-]+\s+){0,4}(?:child|minor|underage|juvenile))
    | \b(?:aggravated\s+)?possession\s+of\s+(?:[\w\-]+\s+){0,4}
    (?:child|sexually|obscene|abusive|illicit|visual\s+medium|depiction|matter\s+portraying)
    | \bporn(?:ography)?\s+(?:allegedly\s+)?found\s+in\s+(?:[\w\-']+\s+){0,2}possession\b
    | \bpossessed\s+(?:[\w\-]+\s+){0,5}(?:child|illicit|dozens|similar|pictures?|photos?|videos?|
       childlike\s+sex\s+dolls?)\b
    | \bpossessing\s+childlike\s+sex\s+dolls?\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Drug/weapon/firearm possession — suppress topic when trigger is non-CSAM possession.
_POSSESSION_DRUG_POSSESSION_RE = re.compile(
    r"\bpossession\s+of\s+(?:"
    r"meth(?:amphetamine)?|marijuana|cannabis|heroin|cocaine|controlled\s+substance|"
    r"narcotics?|drugs?|drug\s+paraphernalia|drug\s+abuse\s+instruments?|firearm|firearms|"
    r"weapon|weapons|burglary|stolen|paraphernalia|schedule\s+[iv]+|fentanyl|opioid|amphetamine|"
    r"criminal\s+tools|visual\s+medium\s+depicting\s+stolen"
    r")\b"
    r"|\bfelon\s+in\s+possession\s+of\s+(?:a\s+)?(?:firearm|firearms)\b"
    r"|\bprohibited\s+from\s+possessing\s+a\s+firearm\b"
    r"|\baggravated\s+possession\s+of\s+drugs\b"
    r"|\bpossession\s+with\s+intent\s+to\s+(?:deliver|distribute)\s+(?:a\s+)?(?:controlled\s+substance|"
    r"narcotic|heroin|meth|marijuana|cocaine)\b",
    re.IGNORECASE,
)

_POSSESSION_PROXIMITY_CHARS = 150
_POSSESSION_SENTENCE_ANCHOR_RE = re.compile(
    r"[.!?;\n]|(?:\band\b\s+(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+count)",
    re.IGNORECASE,
)


def _possession_trigger_window(case_text: str, match: re.Match) -> str:
    """±150 chars around trigger, expanded to sentence/clause boundary when short."""
    start = max(0, match.start() - _POSSESSION_PROXIMITY_CHARS)
    end = min(len(case_text), match.end() + _POSSESSION_PROXIMITY_CHARS)
    # Extend to nearest sentence boundary within another 150 chars each side.
    left = case_text.rfind(".", max(0, start - 150), start)
    if left == -1:
        left = case_text.rfind("\n", max(0, start - 150), start)
    if left != -1:
        start = left + 1
    right_match = _POSSESSION_SENTENCE_ANCHOR_RE.search(case_text, end, min(len(case_text), end + 150))
    if right_match:
        end = right_match.start()
    return case_text[start:end]


def _trigger_is_drug_possession(case_text: str, match: re.Match) -> bool:
    """True when the matched stem heads a drug/weapon/firearm possession charge."""
    span = case_text[max(0, match.start() - 20): min(len(case_text), match.end() + 80)]
    if _POSSESSION_DRUG_POSSESSION_RE.search(span):
        return True
    # "felon in possession" — possession is object of preposition, not charge head
    pre = case_text[max(0, match.start() - 30): match.start()]
    if re.search(r"\bfelon\s+in\s+$", pre, re.IGNORECASE):
        return True
    if re.search(r"\bprohibited\s+from\s+$", pre, re.IGNORECASE):
        return True
    return False


def _possession_topic_matches(case_text: str) -> bool:
    """
    True when a possession/trading trigger sits near a CSAM anchor (±150 chars / sentence).

    Implements _POSSESSION_TOPIC_RE semantics with expanded anchor vocabulary.
    Drug/weapon possession triggers are excluded unless a possession-scoped CSAM anchor
    co-occurs (avoids multi-count charge lists where meth possession sits beside
    manufacturing/rape counts).
    """
    if not case_text:
        return False
    for match in _POSSESSION_TRIGGER_RE.finditer(case_text):
        window = _possession_trigger_window(case_text, match)
        drug_at_trigger = _trigger_is_drug_possession(case_text, match)
        if drug_at_trigger:
            if _POSSESSION_CSAM_CHARGE_RE.search(window):
                return True
            continue
        if (
            _POSSESSION_DRUG_POSSESSION_RE.search(window)
            and not _CSAM_POSSESSION_ANCHOR_RE.search(window)
        ):
            continue
        if _CSAM_POSSESSION_ANCHOR_RE.search(window):
            return True
    return False


# Audit alias: call _possession_topic_matches() instead of .search() on this stub.
_POSSESSION_TOPIC_RE = _POSSESSION_TRIGGER_RE

# Sex/child trafficking only (maps to SexTrafficking) — not drug/weapon trafficking or unit-name boilerplate.
_DRUG_WEAPON_TRAFFICK_RE = re.compile(
    r"\b(?:drug|narcotic|meth(?:amphetamine)?|heroin|fentanyl|marijuana|cannabis|cocaine|"
    r"firearms?|weapons?|guns?)\s+traffick\w*\b"
    r"|\btraffick\w*\s+(?:in\s+)?(?:meth(?:amphetamine)?|heroin|fentanyl|marijuana|cannabis|"
    r"cocaine|narcotics?)\b",
    re.IGNORECASE,
)

# Organizational spans: traffick* here is investigating unit credit, not the charged offense.
_ORG_TRAFFICKING_UNIT_RE = re.compile(
    r"(?:"
    r"(?:human\s+)?traffick(?:ing)?\s+(?:task\s+force|taskforce|unit|units|division|section|"
    r"initiative|program|squad)|"
    r"anti[- ]?traffick(?:ing)?\s+(?:unit|task\s+force|initiative)|"
    r"combating\s+human\s+traffick(?:ing)?|"
    r"(?:child\s+exploitation\s+(?:and\s+)?)?human\s+traffick(?:ing)?\s+(?:task\s+force|division)|"
    r"fbi(?:['\u2019]s)?\s+(?:child\s+exploitation\s+(?:and\s+)?)?human\s+traffick(?:ing)?|"
    r"successes\s+of\s+traffick(?:ing)?\s+task\s+force|"
    r"traffick(?:ing)?\s+task\s+force"
    r")",
    re.IGNORECASE,
)

# Charged-offense / victim phrasing (sex, child, human w/ person victim — not unit names).
_TRAFFICKING_OFFENSE_RE = re.compile(
    r"""
    \b(?:sex|child(?:\s+sex)?)\s+traffick\w*\b
    | \bhuman\s+traffick\w*(?!\s+(?:task\s+force|taskforce|unit|units|division|section|program|initiative|squad))\b
    | \btraffick\w*\s+of\s+(?:a\s+)?(?:minor|minors?|child|children|person|persons|victim|victims)\b
    | \btraffick\w*\s+in\s+(?:persons?|minors?|children|victims?)\b
    | \b(?:minor|minors?|child|children|person|persons|victim|victims)\s+(?:of\s+)?(?:human\s+)?traffick\w*\b
    | \btraffick\w*\s+victims?\b
    | \btrad(?:e|ed|ing)\s+(?:\S+\s+){0,5}(?:persons?|minors?|children|victims?|women|girls|boys|humans?|slaves?)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

_TRAFFICK_STEM_RE = re.compile(r"\btraffick\w*\b", re.IGNORECASE)

# Legacy broad regex (audit / diff only).
_TRAFFICKING_TOPIC_RE_LEGACY = re.compile(
    r"""
    \btraffick\w*\b
    | \b(?:human|sex|child|minor)\s+trad\w*\b
    | \btrad\w*\s+(?:in|of)\s+(?:persons?|minors?|children|victims?|women|girls|boys|humans?|slaves?)\b
    | \billegal\s+trad\w*\b
    | \btrad(?:e|ed|ing)\s+(?:\S+\s+){0,5}(?:persons?|minors?|children|victims?|women|girls|boys|humans?|slaves?)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _drug_weapon_before_traffick(case_text: str, traffick_start: int) -> bool:
    before = case_text[max(0, traffick_start - 35):traffick_start].lower()
    return bool(
        re.search(
            r"\b(?:drug|narcotic|meth(?:amphetamine)?|heroin|fentanyl|marijuana|cannabis|cocaine|"
            r"firearms?|weapons?|guns?)\s+$",
            before,
        )
    )


def _traffick_span_in_org_unit(case_text: str, start: int, end: int) -> bool:
    """True when this traffick* occurrence sits inside a task-force / unit-name phrase."""
    win_start = max(0, start - 90)
    win_end = min(len(case_text), end + 90)
    window = case_text[win_start:win_end]
    for om in _ORG_TRAFFICKING_UNIT_RE.finditer(window):
        abs_start = win_start + om.start()
        abs_end = win_start + om.end()
        if start >= abs_start and end <= abs_end:
            return True
    return False


def should_tag_trafficking(case_text: str) -> bool:
    """
    Sex/child trafficking topic gate for SexTrafficking ontology mapping.

    - Excludes drug/weapon + traffick* (e.g. drug trafficking, firearms trafficking).
    - Excludes traffick* hits that appear only inside organizational unit names unless
      separate offense language (sex/child/human trafficking of persons) appears elsewhere.
    """
    if not case_text:
        return False

    drug_weapon_spans = [
        (dm.start(), dm.end()) for dm in _DRUG_WEAPON_TRAFFICK_RE.finditer(case_text)
    ]

    def _inside_drug_weapon_span(start: int, end: int) -> bool:
        return any(ds <= start and end <= de for ds, de in drug_weapon_spans)

    # Offense phrasing anywhere (not org-name human trafficking task force).
    for m in _TRAFFICKING_OFFENSE_RE.finditer(case_text):
        if _inside_drug_weapon_span(m.start(), m.end()):
            continue
        chunk = m.group(0)
        stem = _TRAFFICK_STEM_RE.search(chunk)
        if stem and _drug_weapon_before_traffick(case_text, m.start() + stem.start()):
            continue
        if _traffick_span_in_org_unit(case_text, m.start(), m.end()):
            continue
        return True

    # Residual traffick* stems: allow only if not drug/weapon phrase and not org-unit-only.
    saw_org_only = False
    saw_qualifying_stem = False
    for m in _TRAFFICK_STEM_RE.finditer(case_text):
        if _inside_drug_weapon_span(m.start(), m.end()):
            continue
        if _drug_weapon_before_traffick(case_text, m.start()):
            continue
        if _traffick_span_in_org_unit(case_text, m.start(), m.end()):
            saw_org_only = True
            continue
        saw_qualifying_stem = True
        break

    if saw_qualifying_stem:
        return True
    if saw_org_only:
        return False
    return False

# Audit helpers: which risky stems fired (for FP review).
_DISTRIBUTION_SHARING_RE = re.compile(
    rf"""\bshar(?:e|ed|ing)\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b""",
    re.IGNORECASE | re.VERBOSE,
)
_DISTRIBUTION_UPLOADED_RE = re.compile(
    rf"""\bupload(?:ed|ing)\s+(?:\S+\s+){{0,5}}(?:{_CSAM_MEDIA_OBJECT})\b""",
    re.IGNORECASE | re.VERBOSE,
)

# CSAM material (topic key: ``csam``). Matches common legal/report phrasing only—not bare "porn"/"pornography".
_CSAM_TOPIC_RE = re.compile(
    r"""
    \bcsam\b
    | \bchild\s+sexual\s+abuse\s+material\b
    | \bchild\s+pornography\b
    | \bchild\s+pornographic\b
    | \bchild\s+porn\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

from caselinker.processing.pattern.ai_extraction_patterns import ( AI_CSAM_IMPLIES_TOOL_RE, AI_CSAM_TOPIC_RE, GEN_AI_TOOL_RE, PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE, PRIOR_CONVICTION_RE, DATED_CONVICTION_RE, PRIOR_CONVICTION_NOT_BEFORE_RE, prior_match_excluded, PROJECT_SAFE_CHILDHOOD_TOPIC_RE, REGISTERED_SEX_OFFENDER_RE, SEXTORTION_TOPIC_RE, )

_AI_CSAM_TOPIC_RE = AI_CSAM_TOPIC_RE
_GEN_AI_TOOL_RE = GEN_AI_TOOL_RE
_AI_CSAM_IMPLIES_TOOL_RE = AI_CSAM_IMPLIES_TOOL_RE
_PROJECT_SAFE_CHILDHOOD_TOPIC_RE = PROJECT_SAFE_CHILDHOOD_TOPIC_RE
_REGISTERED_SEX_OFFENDER_RE = REGISTERED_SEX_OFFENDER_RE
_PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE = PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE
_PRIOR_CONVICTION_RE = PRIOR_CONVICTION_RE
_DATED_CONVICTION_RE = DATED_CONVICTION_RE
_PRIOR_CONVICTION_NOT_BEFORE_RE = PRIOR_CONVICTION_NOT_BEFORE_RE


def process_cases(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """
    Process cases: split text into cases, extract features and assign comparison values.
    Converts DataFrame rows into structured case dictionaries.
    Fills in case schema for each case as specified in architecture.
    
    Args:
        df: DataFrame from ingestion layer (parsed PDF data with 'extracted_text')
        
    Returns:
        List of structured case dictionaries with extracted features and comparison values
    """
    processed_cases = []
    
    for idx, row in df.iterrows():
        extracted_text = row.get('extracted_text', '')
        source = row.get('source', 'unknown')
        source_file = row.get('source_file', 'unknown')
        source_url = row.get('source_url')
        
        # Extract org name from source (e.g., "AZICAC" -> "azicac")
        # If source is not available, try to extract from source_file name
        org_name = source.lower() if source and source != 'unknown' else 'case'
        if org_name == 'case' and source_file:
            # Try to extract org name from filename (e.g., "2014 Cases and Arrests – AZICAC.ORG.pdf")
            org_match = re.search(r'([A-Z]+)', source_file)
            if org_match:
                org_name = org_match.group(1).lower()
        
        case_batches = case_batching(extracted_text, org_name=org_name, source=source, source_file=source_file)
        
        for case_batch in case_batches:
            raw_case = {
                'case_text': case_batch.get('case_text'),
                'month_year': case_batch.get('month_year'),
                'month': case_batch.get('month'),
                'year': case_batch.get('year'),
                'case_id': case_batch.get('case_id'),
                'source': source,
                'source_file': source_file,
            }
            if isinstance(source_url, str) and source_url.strip():
                raw_case['source_url'] = source_url.strip()
            # Copy any additional fields from batch (e.g., 'state' for NCMEC, 'source_url' for SVICAC)
            if 'state' in case_batch:
                raw_case['state'] = case_batch['state']
            if 'source_url' in case_batch:
                raw_case['source_url'] = case_batch['source_url']
            if not raw_case.get('source_url'):
                inferred_url = _extract_source_url(raw_case.get('case_text', ''))
                if inferred_url:
                    raw_case['source_url'] = inferred_url
            
            case_features = extract_features(raw_case)
            
            case_with_values = assign_comparison_values(case_features)
            
            from datetime import datetime
            # Use same timestamp for both created_at and updated_at for new cases
            timestamp = datetime.now().isoformat()
            case_with_values['created_at'] = timestamp
            case_with_values['updated_at'] = timestamp
            
            processed_cases.append(case_with_values)
    
    return processed_cases


def extract_features(raw_case: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract structured features from raw case data.
    Based on analysis of actual AZICAC case data (2013-2014).
    
    Args:
        raw_case: Raw case dictionary (from case_batching or DataFrame row)
        
    Returns:
        Structured case dictionary with all extracted features
    """
    case_text = raw_case.get('case_text', '')
    month = raw_case.get('month')
    year = raw_case.get('year')
    
    # Month+year (e.g. AZICAC) or year-only (e.g. SVICAC article year from URL/body)
    date_range = extract_date_range(raw_case)
    
    # Extract all features
    case_demo = extract_case_demographics(raw_case)
    perp_demo = extract_perpetrator_demographics(raw_case)
    evidence_vol = extract_evidence_volume(raw_case)
    prosecution = extract_prosecution_outcome(raw_case)
    investigation = extract_investigation_info(raw_case)
    
    features = {
        'id': raw_case.get('case_id') or raw_case.get('id'),
        'source': raw_case.get('source', 'unknown'),
        'date_range': date_range,
        # Case context
        'victim_count': extract_victim_count(raw_case),
        'case_demographics': case_demo,
        # Perpetrator context
        'perpetrator_age': (
            _perp_ages := (
                perp_demo.get('ages')
                if isinstance(perp_demo, dict) and perp_demo.get('ages')
                else (
                    [perp_demo['age']]
                    if isinstance(perp_demo, dict) and perp_demo.get('age') is not None
                    else None
                )
            )
        ),
        **(
            dict(
                zip(
                    ("press_digest_pollution", "multi_defendant_operation"),
                    classify_perpetrator_age_context(
                        case_text, _perp_ages, raw_case.get("source", "")
                    ),
                )
            )
            if _perp_ages
            else {
                "press_digest_pollution": False,
                "multi_defendant_operation": False,
            }
        ),
        'perpetrator_registered_sex_offender': perp_demo.get('is_registered') if isinstance(perp_demo, dict) else False,
        'relationship_to_victim': extract_relationship(raw_case),
        'previous_conviction': extract_previous_conviction(raw_case),
        # Technology & platforms
        'platforms_used': extract_platforms(raw_case),
        # Law enforcement
        'investigation_types': investigation.get('types', []) if isinstance(investigation, dict) else [],
        'investigation_type': investigation.get('type') if isinstance(investigation, dict) else None,
        'agencies_involved': investigation.get('agencies', []) if isinstance(investigation, dict) else [],
        'prosecution_outcome': prosecution,
        # Evidence & content
        'evidence_volume': evidence_vol,
        # Content classification
        'severity_indicators': extract_severity(raw_case),
        'case_topics': extract_topics(raw_case),
        'severity_phrases': extract_severity_phrases(raw_case),  # Key severity phrases
        # Raw data
        'raw_data': raw_case,
        'case_text': case_text,
    }
    # P2P / Tor / detection tech — persisted in extracted_features (not duplicated on cases row)
    features.update(extract_technology_signals(raw_case))

    topics = list(features.get("case_topics") or [])
    _admissions = extract_perpetrator_admissions(raw_case, case_topics=topics)
    features["perpetrator_admissions"] = _admissions
    features["perpetrator_admission_themes"] = perpetrator_admission_themes(_admissions)

    # If offense product is tagged, infer Gen AI tool when press release names AI as instrument.
    platforms = list(features.get("platforms_used") or [])
    case_text = raw_case.get("case_text") or ""
    if "ai_csam" in topics and "Gen AI" not in platforms:
        if _AI_CSAM_IMPLIES_TOOL_RE.search(case_text) or _GEN_AI_TOOL_RE.search(case_text):
            platforms.append("Gen AI")
    features["platforms_used"] = sorted(set(platforms))
    # Mention order and stated moves. The set above stays alphabetical for filters.
    _pathway = extract_platform_pathway(case_text)
    features["platform_events"] = _pathway["platform_events"]
    features["platform_transitions"] = _pathway["transitions"]
    features["case_topics"] = topics

    return features

def assign_comparison_values(case_features: Dict[str, Any]) -> Dict[str, Any]:
    """
    Assign normalized values for case comparison.
    Creates feature vectors for similarity calculation.
    These values are used by the analysis for comparing cases.
    
    Args:
        case_features: Extracted features dictionary
        
    Returns:
        Dictionary with comparison values/weights added to case_features
    """
    case_demo = case_features.get('case_demographics') or {}
    date_range = case_features.get('date_range') or {}
    evidence_vol = case_features.get('evidence_volume') or {}
    
    case_age_range = victim_age_span(case_demo)
    
    # Handle perpetrator_age (can be single int or list)
    perpetrator_age = case_features.get('perpetrator_age')
    multiple_perpetrators = False
    if isinstance(perpetrator_age, list):
        multiple_perpetrators = len(perpetrator_age) > 1
    elif perpetrator_age is not None:
        # Convert single int to list for consistency
        perpetrator_age = [perpetrator_age]
    
    # Add multiple_perpetrators to severity if applicable (gives more weight)
    severity_vector = case_features.get('severity_indicators', [])
    if not isinstance(severity_vector, list):
        severity_vector = []
    if multiple_perpetrators and 'multiple_perpetrators' not in severity_vector:
        severity_vector = severity_vector.copy()
        severity_vector.append('multiple_perpetrators')
        # Update the case_features severity_indicators field
        case_features['severity_indicators'] = severity_vector
    
    comparison_values = {
        'platform_vector': case_features.get('platforms_used', []),
        'demographic_vector': {
            'case_age_range': case_age_range,
            'victim_count': case_features.get('victim_count'),
            'perpetrator_age': perpetrator_age,  # Now always a list (or None)
            'multiple_perpetrators': multiple_perpetrators,  # Flag for clustering
            'perpetrator_registered': case_features.get('perpetrator_registered_sex_offender', False),
        },
        'relationship_vector': [case_features.get('relationship_to_victim')] if case_features.get('relationship_to_victim') else [],
        'investigation_vector': {
            'types': case_features.get('investigation_types') or [],
            'type': case_features.get('investigation_type'),
            'agencies': case_features.get('agencies_involved', []),
            'pathway_agencies_federal': case_features.get('pathway_agencies_federal') or [],
            'pathway_agencies_state_local': case_features.get(
                'pathway_agencies_state_local'
            )
            or [],
        },
        'technology_signal_vector': {
            'investigation_technology': case_features.get('investigation_technology') or [],
            'anonymization_network': case_features.get('anonymization_network') or [],
            'p2p_clients': case_features.get('p2p_clients') or [],
        },
        'evidence_vector': {
            'images': evidence_vol.get('images') if isinstance(evidence_vol, dict) else None,
            'videos': evidence_vol.get('videos') if isinstance(evidence_vol, dict) else None,
            'storage_size': evidence_vol.get('storage_size') if isinstance(evidence_vol, dict) else None,
        },
        'temporal_value': date_range.get('start') if isinstance(date_range, dict) else None,
        'topic_vector': case_features.get('case_topics', []),
        'severity_vector': severity_vector,  # Includes multiple_perpetrators flag
    }
    
    case_features['comparison_values'] = comparison_values
    return case_features


def extract_date_range(case: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """
    Publication-oriented dates from batching only: ``month`` / ``year`` on the raw case
    (PDF split, URL, or lead line). Does not scan full narrative for years (avoids
    historical mentions skewing timelines).
    """
    from datetime import datetime

    month = case.get("month")
    year = case.get("year")
    if not year:
        return None

    if month and year:
        try:
            month_num = datetime.strptime(month, "%B").month
            ys = str(year).strip()
            date_str = f"{ys}-{month_num:02d}-01"
            return {"start": date_str, "end": None}
        except (ValueError, AttributeError):
            pass

    # Year-only (e.g. SVICAC: publication year from article URL or lead text).
    # Never invent Dec 31 — that makes MAX(date_end) look like a future corpus cutoff.
    if not month:
        ys = str(year).strip()
        if re.match(r"^\d{4}$", ys):
            return {"start": f"{ys}-01-01", "end": None}

    return None


_VICTIM_COUNT_INT = r'(\d{1,3}(?:,\d{3})+|\d+)'

# Bare ``N victims`` requires child/minor context in a wide window (initiative footers do not).
_VICTIM_COUNT_BARE_VICTIMS_RE = re.compile(
    rf'{_VICTIM_COUNT_INT}\s+victims?\b', re.I
)

_VICTIM_COUNT_POSITIVE_RES: Tuple[re.Pattern, ...] = (
    re.compile(rf'{_VICTIM_COUNT_INT}\s+(?:minor\s+|child\s+)victims?\b', re.I),
    re.compile(rf'{_VICTIM_COUNT_INT}\s+child\s+victims?\b', re.I),
    re.compile(
        rf'rescued\s+{_VICTIM_COUNT_INT}\s+(?:child|children|minor|minors)\b',
        re.I,
    ),
    re.compile(
        rf'{_VICTIM_COUNT_INT}\s+(?:child|children|minor|minors)\s+were\s+rescued\b',
        re.I,
    ),
    re.compile(
        rf'identified\s+{_VICTIM_COUNT_INT}\s+children\s+'
        r'(?:living|residing|that were|as new victims)\b',
        re.I,
    ),
    re.compile(
        rf'(?:abused|exploited|harmed|molested|victimized)\s+{_VICTIM_COUNT_INT}\s+'
        r'(?:child|children|minor|minors)\b',
        re.I,
    ),
    re.compile(rf'involved\s+{_VICTIM_COUNT_INT}\s+child\s+victims?\b', re.I),
    re.compile(
        rf'{_VICTIM_COUNT_INT}\s+(?:child|children|minor|minors)\s+'
        r'(?:were\s+)?(?:abused|exploited|harmed)\b',
        re.I,
    ),
    re.compile(
        rf'involving\s+{_VICTIM_COUNT_INT}\s+'
        r'(?:child|children|minor|minors|juveniles)\b',
        re.I,
    ),
    re.compile(
        rf'at\s+least\s+{_VICTIM_COUNT_INT}\s+(?:child|children)\b'
        r'(?!\s+(?:predators?|porn|charges)\b)',
        re.I,
    ),
)

_VICTIM_COUNT_EXCLUSION_RES: Tuple[re.Pattern, ...] = (
    re.compile(
        rf'{_VICTIM_COUNT_INT}\s+child\s+'
        r'(?:predators?|offenders?|individuals|defendants|pornographers?|pedophiles?)\b',
        re.I,
    ),
    re.compile(rf'{_VICTIM_COUNT_INT}\s+child\s+porn\b', re.I),
    re.compile(rf'{_VICTIM_COUNT_INT}\s+child\s+porn-?related\s+charges\b', re.I),
    re.compile(rf'{_VICTIM_COUNT_INT}\s+child\s+exploitation\s+charges\b', re.I),
    re.compile(rf'\bcharged\s+{_VICTIM_COUNT_INT}\b', re.I),
    re.compile(rf'\barrested\s+{_VICTIM_COUNT_INT}\b', re.I),
    re.compile(rf'{_VICTIM_COUNT_INT}\s+offenders?\s+were\s+arrested\b', re.I),
)

# Operation/initiative/aggregate rollups — checked in a wide window around each match.
_VICTIM_COUNT_INITIATIVE_PHRASES: Tuple[str, ...] = (
    "under this initiative",
    "nationwide crackdown",
    "operation resulted in",
    "identified or rescued",
    "reports involving",
    "cybertipline",
    "across the country",
    "nationwide",
)

_VICTIM_COUNT_MAX = 200

# Sentence-level guard against agency/annual rollups (#269): skip a victim count
# when its own sentence talks about a year, a task force, or an office rather than
# this specific case or defendant.
_VICTIM_COUNT_CASE_ANCHOR_RE = re.compile(
    r"\b(?:in\s+this\s+(?:case|matter|investigation|prosecution|proceeding)"
    r"|this\s+(?:case|investigation|prosecution)"
    r"|defendant(?:'s|’s)?|suspect(?:'s|’s)?|perpetrator(?:'s|’s)?|accused"
    r"|pleaded\s+guilty|pled\s+guilty"
    r"|was\s+(?:sentenced|convicted|charged|arrested|indicted)"
    r"|sentenced\s+to|charged\s+with|convicted\s+of|indicted\s+(?:on|for)"
    r"|(?:he|she)\s+(?:\w+\s+){0,2}(?:abused|exploited|harmed|molested|victimized)"
    r"|(?:from|at|in)\s+(?:his|her|their)\s+(?:home|residence|house|apartment|computer|phone|device))\b",
    re.IGNORECASE,
)

_VICTIM_COUNT_AGENCY_OR_YEAR_RE = re.compile(
    r"\b(?:task\s+forces?"
    r"|(?:[\w'’\-]+(?:'s|’s)\s+|the\s+(?:[\w'’\-]+\s+){0,3})office"
    r"|icac"
    r"|(?:in|during|for|throughout)\s+(?:fiscal\s+year\s+|fy\s*|calendar\s+year\s+)?(?:19|20)\d{2}"
    r"|since\s+(?:(?:19|20)\d{2}|(?:its\s+)?(?:inception|creation|launch|establishment|founding))"
    r"|(?:this|last|past|each|every|per)\s+year"
    r"|over\s+the\s+(?:past|last)\s+(?:\w+\s+)?years?"
    r"|annually|year-to-date)\b",
    re.IGNORECASE,
)


def _parse_victim_count_digits(raw: str) -> Optional[int]:
    try:
        return int(raw.replace(',', ''))
    except ValueError:
        return None


def _victim_count_child_context(case_text: str, start: int, end: int) -> bool:
    """True when a wide window around the match references child/minor victims."""
    wide_start = max(0, start - 400)
    wide_end = min(len(case_text), end + 400)
    wide = case_text[wide_start:wide_end].lower()
    return bool(re.search(
        r'\b(?:child|children|minor|minors|juvenile|juveniles|under the age|students?)\b'
        r'| \bages\s+\d+\s*(?:thru|through|to|-)\s*\d+\b'
        r'| \brange in age from\b',
        wide,
    ))


def _victim_count_sentence_is_agency_total(case_text: str, start: int, end: int) -> bool:
    """True when the match's own sentence is a yearly/task-force/office rollup, not this case."""
    sent_start, sent_end = _sentence_at(case_text, start, end)
    sentence = case_text[sent_start:sent_end]
    if _VICTIM_COUNT_CASE_ANCHOR_RE.search(sentence):
        return False
    return bool(_VICTIM_COUNT_AGENCY_OR_YEAR_RE.search(sentence))


def _victim_count_match_excluded(case_text: str, start: int, end: int) -> bool:
    """True when the match sits in offender/charge/arrest or initiative rollup context."""
    narrow_start = max(0, start - 30)
    narrow_end = min(len(case_text), end + 90)
    narrow = case_text[narrow_start:narrow_end]
    if any(pat.search(narrow) for pat in _VICTIM_COUNT_EXCLUSION_RES):
        return True
    if _victim_count_sentence_is_agency_total(case_text, start, end):
        return True
    wide_start = max(0, start - 200)
    wide_end = min(len(case_text), end + 200)
    wide = case_text[wide_start:wide_end].lower()
    return any(phrase in wide for phrase in _VICTIM_COUNT_INITIATIVE_PHRASES)


# Extraction retained for per-case reference only. The aggregate sum of
# victim_count is not a reliable victim census — 98.5% of cases have null
# values and the non-null values contain significant false positives
# (task-force boilerplate, operation totals, evidence counts). Do not surface
# the aggregate sum in any public-facing stat.
def extract_victim_count(case: Dict[str, Any]) -> Optional[int]:
    """
    Extract victim count only from explicit victim-clause phrasing.

    Comma-aware integers (e.g. ``1,140``) are parsed whole; offender/charge
    headlines and arrest counts are excluded. Returns ``None`` when no clause matches.
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return None

    counts: List[int] = []
    for pattern in _VICTIM_COUNT_POSITIVE_RES:
        for match in pattern.finditer(case_text):
            if _victim_count_match_excluded(case_text, match.start(), match.end()):
                continue
            value = _parse_victim_count_digits(match.group(1))
            if value is not None:
                counts.append(value)

    for match in _VICTIM_COUNT_BARE_VICTIMS_RE.finditer(case_text):
        if _victim_count_match_excluded(case_text, match.start(), match.end()):
            continue
        if not _victim_count_child_context(case_text, match.start(), match.end()):
            continue
        value = _parse_victim_count_digits(match.group(1))
        if value is not None:
            counts.append(value)

    if not counts:
        return None
    result = max(counts)
    if result > _VICTIM_COUNT_MAX:
        return None
    return result


# ── Comma-separated name/age (ICAC press-release bulletins) ─────────────────
_NAME_PART = r"[\w'\u2019\u00b4\-]"
_CAP_NAME_BEFORE_COMMA = re.compile(
    rf"((?:[A-Z]{_NAME_PART}*(?:\s+[A-Z]{_NAME_PART}*){{0,4}})),\s*(\d{{1,2}})\s*,",
    re.UNICODE,
)

# ReportLab NYSP (and similar) often pack "Lastname,37, of" without spaces after commas.
_COMMA_TIGHT_AGE_RE = re.compile(
    r",(\d{1,3}),(?=\s*(?:of\b|headed\b|was\b|were\b|pleaded\b|is\b|are\b|has\b|had\b))",
    re.IGNORECASE,
)
_COMMA_AGE_WORD_TIGHT_RE = re.compile(
    r",\s*age\s*(\d{1,2})\s*,\s*(?=of\b)",
    re.IGNORECASE,
)
_COMMA_DIGIT_TIGHT_BEFORE_OF_RE = re.compile(
    r"(\d{1,3}),(\s*)(?=of\b)",
    re.IGNORECASE,
)


def _normalize_comma_age_datelines(text: str) -> str:
    """
    Pre-normalize PDF-compressed datelines before comma-age regexes run.

    Wrobel,37, of Tr -> Wrobel, 37, of Tr
    Westcott,age 23,of -> Westcott, age 23, of
    """
    if not text:
        return text
    text = _COMMA_AGE_WORD_TIGHT_RE.sub(r", age \1, ", text)
    text = _COMMA_TIGHT_AGE_RE.sub(r", \1,", text)
    text = _COMMA_DIGIT_TIGHT_BEFORE_OF_RE.sub(r"\1, \2", text)
    return text
# NYSP / troopers PDFs often compress datelines: "Name,37, of", "Name, 28 of", ", age 23, of".
_PERP_COMMA_OF_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r",\s*(\d{1,3})\s*,?\s+of\s+", re.IGNORECASE),
    re.compile(r",\s*age\s+(\d{1,2})\s*,?\s+of\s+", re.IGNORECASE),
    re.compile(r",\s*(\d{1,3}),?\s+headed\s+", re.IGNORECASE),
)
_PERP_COMMA_VERB_RE = (
    r"arrested|indicted|charged|convicted|sentenced|pleaded|pled|found\s+guilty"
)
_PERP_COMMA_VERB_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(
        rf",\s*(\d{{1,3}}),?\s+(?:was|were)\s+(?:{_PERP_COMMA_VERB_RE})\b",
        re.IGNORECASE,
    ),
    re.compile(r",\s*(\d{1,3}),?\s+pleaded\s+guilty\b", re.IGNORECASE),
    re.compile(r",\s*(\d{1,3}),?\s+(?:was|were)\s+found\s+guilty\b", re.IGNORECASE),
)
# Backward-compatible alias for audits referencing the original trio
_PERP_COMMA_AGE_PATTERNS: Tuple[re.Pattern, ...] = (
    *_PERP_COMMA_OF_PATTERNS,
    re.compile(r",\s*(\d{1,3}),?\s+was\s+arrested\b", re.IGNORECASE),
)

# Weak headline verbs: Name, 25, is charged — gated (see _collect_weak_comma_perp_ages).
_PERP_COMMA_WEAK_VERB_RE = re.compile(
    r",\s*(\d{1,2}),?\s+(?:is|are|has|had)\b", re.IGNORECASE
)

_WEAK_COMMA_PERP_PERSON_TAIL_RE = re.compile(
    r"^\s*(?:"
    r"(?:a|an)\s+(?:\d{1,2}\s+year\s+old\s+)?(?:man|woman|male|female|resident|offender|suspect|defendant)|"
    r"being\s+held|being\s+detained|"
    r"been\s+(?:charged|accused|suspected|arrested|indicted|convicted|sentenced|placed)|"
    r"now\s+been\s+charged|"
    r"had\s+(?:downloaded|accessed)\b|"
    r"(?:charged|accused|suspected|arrested|indicted|convicted|sentenced|pleaded|pled|facing)\b|"
    r"expected\s+to\s+(?:appear|be)|"
    r"scheduled\s+to\s+(?:appear|be)|"
    r"currently\s+(?:in|at|being)|"
    r"also\s+(?:charged|accused|suspected|arrested)|"
    r"now\s+(?:charged|accused|in)"
    r")",
    re.IGNORECASE,
)

_WEAK_COMMA_PERP_REJECT_TAIL_RE = re.compile(
    r"^\s*(?:"
    r"a\s+(?:felony|misdemeanor|charge|count|violation|crime)|"
    r"an?\s+(?:offense|investigation|operation|initiative|program)|"
    r"the\s+|"
    r"located|serving\s+a\s+sentence|"
    r"not\s+|"
    r"believed\s+to\s+be\s+(?:an?|the)\s+(?:\d|felony|charge)|"
    r"in\s+(?:violation|custody\s+for)|"
    r"at\s+least|"
    r"approximately|about|around|"
    r"no\s+longer|still\s+|"
    r"vice\s+president|president\s+of|director\s+of|chief\s+of|"
    r"executive\s+director|general\s+manager|chairman|ceo\b|cfo\b"
    r")",
    re.IGNORECASE,
)

_YEARS_IN_PRISON_PERP_RE = re.compile(
    r"\b(\d{1,2})\s+years?\s+in\s+prison\b", re.IGNORECASE
)

# Multi-perp age context (>3 ages): split digest pollution vs real operations.
PERP_AGE_MULTI_THRESHOLD = 3

# --- press_digest_pollution (reliable digest signals only) --------------------

_HEADLINE_NAME_AGE_CHARGED_RE = re.compile(
    r"[A-Z][\w'\u2019\-]+(?:\s+[A-Z][\.'\u2019\-]?[\w'\u2019\-]+){0,3}"
    r",\s*(?:1[8-9]|[2-6]\d),?\s+"
    r"(?:was|were|is|are|has|had)\s+"
    r"(?:arrested|charged|indicted|convicted|accused|booked)\b",
    re.IGNORECASE | re.MULTILINE,
)
_BULLET_YEAR_OLD_RE = re.compile(
    r"•\s*(?:\d{1,2}-year-old|\d{1,2}\s+years?\s+old)\b",
    re.IGNORECASE,
)
_DAY_LOG_RE = re.compile(
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+\d{1,2}\s*:",
    re.IGNORECASE,
)
_PUB_DATE_BLOCK_RE = re.compile(
    r"(?:Publication\s+date\s*:|Date\s+Posted\s*:)",
    re.IGNORECASE,
)
_DIGEST_MARKER_RE = re.compile(
    r"\b(?:"
    r"blotter|"
    r"weekly\s+highlights?|"
    r"people\s+charged\s+criminally\s+in\s+(?:january|february|march|april|may|june|"
    r"july|august|september|october|november|december)|"
    r"criminal\s+charges\s+were\s+filed\s+in\s+(?:january|february|march|april|may|june|"
    r"july|august|september|october|november|december)|"
    r"the\s+following\s+\d{1,3}\s+people\s+were\s+the\s+subject\s+of\s+an\s+indictment"
    r")\b",
    re.IGNORECASE,
)
_OHIO_AG_STING_ROSTER_RE = re.compile(
    r"\b(?:"
    r"resulted\s+in\s+the\s+arrest\s+of\s+\d{2,3}\s+people|"
    r"ended\s+in\s+the\s+arrest\s+of\s+\d{2,3}\s+people\s+who\s+sought\s+to\s+buy\s+sex|"
    r"arrest\s+of\s+\d{2,3}\s+people\s+who\s+sought\s+to\s+buy\s+sex|"
    r"\d{2,3}\s+total\s+arrests|"
    r"those\s+arrested\s+range\s+in\s+age\s+from|"
    r"arrested\s+more\s+than\s+a\s+dozen\s+men\s+seeking\s+to\s+buy\s+sex"
    r")\b",
    re.IGNORECASE,
)
_MULTI_INVESTIGATION_DIGEST_RE = re.compile(
    r"\b(?:two|three|multiple)\s+separate\s+(?:federal\s+)?investigations\b",
    re.IGNORECASE,
)
_BULLET_INDICTMENT_DEFENDANT_RE = re.compile(
    r"•\s+[A-Z][^•\n]{10,120},\s*(?:1[8-9]|[2-6]\d),",
    re.MULTILINE,
)
_GRAND_JURY_ROSTER_RE = re.compile(
    r"Grand\s+Jury\s+returned\s+\d{1,2}\s+indictments",
    re.IGNORECASE,
)

_COMMA_AGE_SENTENCING_KEYWORDS = (
    "sentenced",
    "sentence",
    "sentencing",
    "prison",
    "imprisonment",
    "probation",
    "parole",
    "supervised release",
    "incarceration",
    "jail",
    "fine",
    "fined",
    "mandatory minimum",
    "counts of",
    "count of",
    "indictment",
    "indicted",
    "years in",
    "months in",
    "term of",
)
_COMMA_AGE_COUNT_PREFIX_RE = re.compile(
    r"\b(?:count|counts|charge|charges|indictment|indictments|no\.?|number)\s*$",
    re.IGNORECASE,
)
_COMMA_AGE_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")
_ROMAN_NUMERAL_TOKEN_RE = re.compile(r"^[IVXLC]+$", re.IGNORECASE)
_COMMA_AGE_BLOCKLIST_FIRST_TOKEN = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "mon",
        "tue",
        "wed",
        "thu",
        "fri",
        "sat",
        "sun",
        "count",
        "case",
        "county",
        "state",
        "district",
        "publication",
        "source",
    }
)


def _is_comma_age_false_positive(
    text: str, num_start: int, num_end: int, *, verb_anchored: bool = False
) -> bool:
    """
    Reject comma-number candidates in sentencing, calendar, or counter context.

    When ``verb_anchored`` is True the match is already ``Name, NN, was indicted``
    (etc.) — skip sentencing-vocabulary rejection so we do not discard the anchor
  verb; still reject duration/year/counter shapes like ``204 months``.
    """
    if num_start < 0 or num_end > len(text) or num_start >= num_end:
        return False
    left_raw = text[max(0, num_start - 240) : num_start]
    right_raw = text[num_end : min(len(text), num_end + 40)]
    if not verb_anchored:
        left_words = _COMMA_AGE_WORD_RE.findall(left_raw)[-12:]
        right_words = _COMMA_AGE_WORD_RE.findall(right_raw)[:8]
        window = (" ".join(left_words) + " " + " ".join(right_words)).lower()
        for kw in _COMMA_AGE_SENTENCING_KEYWORDS:
            if kw in window:
                return True
    if _COMMA_AGE_COUNT_PREFIX_RE.search(left_raw):
        return True
    if re.search(r"\b(19|20)\d{2}\b", right_raw):
        return True
    if re.search(r"\b(?:months?|years?|days?|weeks?)\b", right_raw, re.I):
        return True
    if re.search(r"[$]\s*\d", left_raw[-30:] + right_raw[:30]):
        return True
    return False


def _cap_name_before_comma_perp_age(text: str, num_start: int) -> bool:
    """True when a capitalized name run immediately precedes `, NN,`."""
    chunk = text[max(0, num_start - 120) : num_start]
    return bool(
        re.search(
            r"[A-Z][\w'\u2019\-]+(?:\s+[A-Z][\w'\u2019\-]+){0,4}\s*,\s*$",
            chunk,
        )
    )


def _is_weak_comma_perp_age_fp(text: str, match: re.Match[str]) -> bool:
    """Reject `, NN, is` when tail is non-person (e.g. is a felony, vice president)."""
    num_start = match.start(1)
    right = text[match.end() : match.end() + 80]
    if not _cap_name_before_comma_perp_age(text, num_start):
        return True
    if _WEAK_COMMA_PERP_REJECT_TAIL_RE.match(right):
        return True
    if _WEAK_COMMA_PERP_PERSON_TAIL_RE.match(right):
        return False
    if re.match(r"^\s*charged\b", right, re.IGNORECASE):
        return False
    return True


def filter_sentence_year_perp_ages(
    case_text: str, ages: Iterable[int]
) -> List[int]:
    """Drop age N when text contains ``N years in prison`` (sentence length, not person age)."""
    text = case_text or ""
    if not text or not ages:
        return sorted(set(int(a) for a in ages if 1 <= int(a) <= 99))
    kept: List[int] = []
    for age in set(int(a) for a in ages if 1 <= int(a) <= 99):
        leak = False
        for m in _YEARS_IN_PRISON_PERP_RE.finditer(text):
            if int(m.group(1)) == age:
                leak = True
                break
        if not leak:
            kept.append(age)
    return sorted(kept)


def _press_digest_pollution_signals(case_text: str, source: str = "") -> Tuple[bool, List[str]]:
    """Reliable multi-story digest markers (Type 2 — exclude ages from analytics)."""
    text = case_text or ""
    triggered: List[str] = []
    headline_count = len(_HEADLINE_NAME_AGE_CHARGED_RE.findall(text))
    bullet_yo_count = len(_BULLET_YEAR_OLD_RE.findall(text))
    day_log_count = len(_DAY_LOG_RE.findall(text))
    pub_block_count = len(_PUB_DATE_BLOCK_RE.findall(text))
    bullet_indict = len(_BULLET_INDICTMENT_DEFENDANT_RE.findall(text))

    if headline_count >= 4:
        triggered.append(f"headlines>={headline_count}")
    if bullet_yo_count >= 4:
        triggered.append(f"bullet_yo>={bullet_yo_count}")
    if day_log_count >= 2:
        triggered.append(f"day_log>={day_log_count}")
    if pub_block_count >= 2:
        triggered.append(f"pub_blocks>={pub_block_count}")
    if _DIGEST_MARKER_RE.search(text):
        m = _DIGEST_MARKER_RE.search(text)
        triggered.append(f"marker:{m.group(0)[:40]}" if m else "marker")
    if source == "OHIO AG" and _OHIO_AG_STING_ROSTER_RE.search(text):
        triggered.append("ohio_ag_sting_roster")
    if _MULTI_INVESTIGATION_DIGEST_RE.search(text):
        triggered.append("multi_separate_investigations")
    if _GRAND_JURY_ROSTER_RE.search(text) and bullet_indict >= 3:
        triggered.append(f"grand_jury_roster>={bullet_indict}")

    return bool(triggered), triggered


def classify_perpetrator_age_context(
    case_text: str,
    ages: Any,
    source: str = "",
) -> Tuple[bool, bool]:
    """
    Classify >3 perpetrator ages as press digest pollution vs multi-defendant operation.

    Returns (press_digest_pollution, multi_defendant_operation).
    Digest is checked first; if not digest and len>3, multi_defendant is set.
    """
    if not isinstance(ages, list) or len(ages) <= PERP_AGE_MULTI_THRESHOLD:
        return False, False
    is_digest, _ = _press_digest_pollution_signals(case_text, source=source)
    if is_digest:
        return True, False
    return False, True


def _collect_weak_comma_perp_ages(
    text: str, claimed: Set[Tuple[int, int]]
) -> List[int]:
    found: List[int] = []
    for match in _PERP_COMMA_WEAK_VERB_RE.finditer(text):
        try:
            age = int(match.group(1))
        except (ValueError, IndexError):
            continue
        if not 18 <= age <= 99:
            continue
        num_start, num_end = match.start(1), match.end(1)
        span = (num_start, num_end)
        if span in claimed:
            continue
        if _is_weak_comma_perp_age_fp(text, match):
            continue
        if _is_comma_age_false_positive(text, num_start, num_end, verb_anchored=True):
            continue
        found.append(age)
        claimed.add(span)
    return found


def _collect_comma_ages(
    text: str,
    patterns: Tuple[re.Pattern, ...],
    *,
    min_age: int,
    max_age: int,
    verb_anchored: bool = False,
    claimed_spans: Optional[Set[Tuple[int, int]]] = None,
) -> List[int]:
    found: List[int] = []
    for pattern in patterns:
        for match in pattern.finditer(text):
            try:
                age = int(match.group(1))
            except (ValueError, IndexError):
                continue
            if not min_age <= age <= max_age:
                continue
            num_start, num_end = match.start(1), match.end(1)
            span = (num_start, num_end)
            if claimed_spans is not None and span in claimed_spans:
                continue
            if _is_comma_age_false_positive(
                text, num_start, num_end, verb_anchored=verb_anchored
            ):
                continue
            found.append(age)
            if claimed_spans is not None:
                claimed_spans.add(span)
    return found


def _collect_perp_comma_ages(text: str) -> Tuple[List[int], Set[Tuple[int, int]]]:
    """Perp comma ages; returns ages and digit spans claimed for victim de-dupe."""
    text = _normalize_comma_age_datelines(text)
    claimed: Set[Tuple[int, int]] = set()
    ages: List[int] = []
    ages.extend(
        _collect_comma_ages(
            text,
            _PERP_COMMA_OF_PATTERNS,
            min_age=18,
            max_age=99,
            # of-anchored datelines are person ages; later "was sentenced" must not wipe them
            verb_anchored=True,
            claimed_spans=claimed,
        )
    )
    ages.extend(
        _collect_comma_ages(
            text,
            _PERP_COMMA_VERB_PATTERNS,
            min_age=10,
            max_age=99,
            verb_anchored=True,
            claimed_spans=claimed,
        )
    )
    ages.extend(_collect_weak_comma_perp_ages(text, claimed))
    return sorted(set(ages)), claimed


def _collect_victim_name_comma_ages(
    text: str, *, exclude_spans: Optional[Set[Tuple[int, int]]] = None
) -> List[int]:
    ages: List[int] = []
    for match in _CAP_NAME_BEFORE_COMMA.finditer(text):
        try:
            age = int(match.group(2))
        except (ValueError, IndexError):
            continue
        if not 1 <= age <= 17:
            continue
        num_start, num_end = match.start(2), match.end(2)
        span = (num_start, num_end)
        if exclude_spans and span in exclude_spans:
            continue
        if _is_comma_age_false_positive(text, num_start, num_end):
            continue
        name_run = (match.group(1) or "").strip()
        name_tokens = [t.strip(".,;:\"'()[]") for t in name_run.split() if t.strip()]
        if not name_tokens:
            continue
        first = name_tokens[0].lower().rstrip(".")
        if first in _COMMA_AGE_BLOCKLIST_FIRST_TOKEN:
            continue
        if len(name_tokens) == 1 and len(first) <= 3:
            continue
        if _ROMAN_NUMERAL_TOKEN_RE.match(name_tokens[-1]):
            continue
        if age <= 2 and not any(len(t) >= 4 for t in name_tokens):
            continue
        ages.append(age)
    return ages


def extract_case_demographics(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract case demographics: victim ages and age ranges (candidates for victim_age_gate).

    Role-aware victim_gender is set in merge_processing after the gate.
    Patterns: "7 years old", "ages 4 thru 10", "13 year old female", "4 year old boy"
    """
    case_text = _normalize_comma_age_datelines(case.get('case_text', '') or '')
    if not case_text:
        return None
    
    demographics = {
        'ages': [],
        'age_range': None,
    }
    
    # Extract individual ages: "7 years old", "13 year old"
    age_pattern = r'(\d+)\s+year\s+old'
    age_matches = re.finditer(age_pattern, case_text, re.IGNORECASE)
    for match in age_matches:
        try:
            age = int(match.group(1))
            # Victims must be <= 17 (18+ are perpetrators)
            if age >= 18:
                continue
            # Check if it's a victim age (not perpetrator - perpetrators usually have "X year old man/woman")
            context = case_text[max(0, match.start()-30):match.end()+10].lower()
            if 'victim' in context or 'child' in context or ('year old' in context and 'man' not in context and 'woman' not in context):
                demographics['ages'].append(age)
        except (ValueError, IndexError):
            continue
    
    # Extract age ranges: "ages 4 thru 10"
    range_pattern = r'ages?\s+(\d+)\s+thru\s+(\d+)'
    range_match = re.search(range_pattern, case_text, re.IGNORECASE)
    if range_match:
        try:
            min_age = int(range_match.group(1))
            max_age = int(range_match.group(2))
            # Cap max age at 17 for victims (18+ are perpetrators)
            if max_age >= 18:
                max_age = 17
            if min_age <= max_age:
                demographics['age_range'] = {'min': min_age, 'max': max_age}
        except (ValueError, IndexError):
            pass
    
    # Name-run comma ages (1–17); skip spans already claimed by perp comma patterns
    _, perp_claimed = _collect_perp_comma_ages(case_text)
    demographics['ages'].extend(
        _collect_victim_name_comma_ages(case_text, exclude_spans=perp_claimed)
    )

    # Remove duplicates and sort ages
    demographics['ages'] = sorted(list(set(demographics['ages'])))
    
    return demographics if demographics['ages'] or demographics['age_range'] else None


def extract_perpetrator_demographics(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract perpetrator demographics: age, registration status.
    Patterns: 
    - "25 year old Scottsdale man" (allows location between "old" and "man")
    - "21 year old Goodyear, AZ resident" (supports "resident" as well as man/woman/male/female)
    - "30 year old man" (simple case)
    - ", 60, of Ardmore" / ", 35, headed" / ", 39, was arrested" (ICAC bulletin lists)
    - "registered sex offender" / "previously convicted sex offender" (not bare "sex offender")
    """
    case_text = _normalize_comma_age_datelines(case.get('case_text', '') or '')
    if not case_text:
        return None
    
    demographics: Dict[str, Any] = {
        'ages': [],
        'is_registered': False,
    }
    
    # Offender age: man/woman/male/resident only — not "female" (victim/decoy phrasing).
    perp_age_re = re.compile(
        r'(\d+)\s+year\s+old\s+(?:\w+(?:\s*,\s*\w+)*\s+)?(man|woman|male|resident)\b',
        re.IGNORECASE,
    )
    victim_ctx_re = re.compile(
        r'\b(?:'
        r'victim|victims|undercover|decoy|'
        r'profile\s+of|believed\s+(?:he|she|they)\s+was|'
        r'communicating\s+with\s+a|pretending\s+to\s+be|'
        r'year\s+old\s+(?:female|girl|boy)|'
        r'(?:female|girl|boy)\s+victim'
        r')\b',
        re.IGNORECASE,
    )

    for age_match in perp_age_re.finditer(case_text):
        try:
            age = int(age_match.group(1))
        except (ValueError, IndexError):
            continue
        if age < 18:
            continue
        window_start = max(0, age_match.start() - 90)
        window_end = min(len(case_text), age_match.end() + 90)
        window = case_text[window_start:window_end]
        if victim_ctx_re.search(window):
            continue
        demographics['ages'].append(age)

    perp_comma, _ = _collect_perp_comma_ages(case_text)
    demographics['ages'].extend(perp_comma)
    demographics['ages'] = filter_sentence_year_perp_ages(
        case_text, demographics['ages']
    )

    # Registry / prior-offender status (strict — no bare "sex offender")
    if (
        _REGISTERED_SEX_OFFENDER_RE.search(case_text)
        or _PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE.search(case_text)
    ):
        demographics['is_registered'] = True
    
    return demographics if demographics['ages'] or demographics['is_registered'] else None


_REL_SENTENCE_SPLIT_RE = re.compile(
    r'(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\bDr)(?<!\bJr)(?<!\bSr)(?<!\bSt)'
    r'(?<!\bSgt)(?<!\bDet)(?<!\bLt)(?<!\bNo)(?<!\bU\.S)(?<!\bv)'
    r'(?:[.!?]+|\n+)\s+'
)

_REL_UNDERCOVER_RE = re.compile(
    r'\b(?:undercover|posed\s+as|posing\s+as|pretend(?:ed|ing)?\s+to\s+be|'
    r'impersonat(?:ed|ing)|acting\s+as\s+(?:a|an|the))\b',
    re.IGNORECASE,
)

_REL_REPORTER_ACTION_RE = re.compile(
    r'^\s*(?:who\s+)?(?:called|contacted|notified|alerted|reported|told|informed|'
    r'went\s+to|discovered|found|saw|noticed|caught|walked\s+in|brought|'
    r'turned\s+over|gave|handed|testified|spoke|filed|made\s+a\s+report)\b',
    re.IGNORECASE,
)

# Case-sensitive optional short appositive between subject and accused verb,
# e.g. ", 42," or ", John Doe, 38," or " from Austin, Texas,".
_REL_OPTIONAL_SUBJECT_APPOSITIVE_RE = re.compile(
    r'^(?:'
    r',\s*(?:age\s+)?\d{1,3}\s*,'
    r'|,\s*(?:of|from)\s+[A-Z][A-Za-z.\'-]+(?:\s+[A-Z][A-Za-z.\'-]+){0,2}(?:,\s*[A-Z][A-Za-z.]+)?\s*,'
    r'|\s+(?:of|from)\s+[A-Z][A-Za-z.\'-]+(?:\s+[A-Z][A-Za-z.\'-]+){0,2}(?:,\s*[A-Z][A-Za-z.]+)?\s*,?'
    r'|,\s*[A-Z][A-Za-z.\'-]+(?:\s+[A-Z][A-Za-z.\'-]+){0,3}(?:,\s*(?:age\s+)?\d{1,3})?\s*,'
    r')'
)

_REL_START_ACCUSED_VERB_RE = re.compile(
    r'^\s*(?:who\s+)?'
    r'(?:(?:also|allegedly|repeatedly|sexually|previously|subsequently|later|eventually|'
    r'recently|today|yesterday|has\s+been|had\s+been|was|were|is|has|had)\s+){0,3}'
    r'(?:arrested|charged|indicted|sentenced|convicted|plead(?:ed|s)?\s+guilty|'
    r'pled\s+guilty|admitted|accused|prosecuted|jailed|imprisoned|found\s+guilty|'
    r'detained|apprehended|booked|arraigned|faces\s+(?:up\s+to|charges|a\s+maximum|life|mandatory)|'
    r'abused|molested|assaulted|exploited|raped|filmed|photographed|recorded|'
    r'produced|victimized|trafficked|enticed|groomed|coerced|solicited)\b',
    re.IGNORECASE,
)

_REL_OFFENSE_CONTEXT_RE = re.compile(
    r'\b(?:abus(?:ed|ing)|molest(?:ed|ing)|assault(?:ed|ing)|exploit(?:ed|ing)|'
    r'rap(?:ed|ing)|film(?:ed|ing)|photograph(?:ed|ing)|record(?:ed|ing)|'
    r'videotap(?:ed|ing)|produc(?:ed|ing)|victimiz(?:ed|ing)|traffick(?:ed|ing)|'
    r'entic(?:ed|ing)|groom(?:ed|ing)|coerc(?:ed|ing)|solicit(?:ed|ing)|sexually|'
    r'pornography|csam|indecent|lewd|inappropriate|explicit|nude|naked|touch(?:ed|ing)|'
    r'fondl(?:ed|ing)|penetrat(?:ed|ing)|sodomy|incest|abuse\s+of|'
    r'exploitation\s+of|assault\s+of|molestation\s+of)\b',
    re.IGNORECASE,
)

# Direct offense verb or offense-noun + preposition immediately before possessive
# "his/her/their <kin>", e.g. "abusing his stepdaughter", "explicit images of her son".
_REL_DIRECT_OFFENSE_PREFIX_RE = re.compile(
    r'(?:'
    r'(?:(?:sexually|repeatedly|secretly|illegally|unlawfully|forcibly)\s+)*'
    r'(?:abus(?:ed|ing)|molest(?:ed|ing)|assault(?:ed|ing)|exploit(?:ed|ing)|'
    r'rap(?:ed|ing)|film(?:ed|ing)|photograph(?:ed|ing)|record(?:ed|ing)|'
    r'videotap(?:ed|ing)|captur(?:ed|ing)|produc(?:ed|ing)|victimiz(?:ed|ing)|'
    r'traffick(?:ed|ing)|entic(?:ed|ing)|groom(?:ed|ing)|coerc(?:ed|ing)|'
    r'solicit(?:ed|ing)|touch(?:ed|ing)|fondl(?:ed|ing)|penetrat(?:ed|ing)|'
    r'sodomi[sz](?:ed|ing)|violat(?:ed|ing)|harass(?:ed|ing)|'
    r'forc(?:ed|ing)|us(?:ed|ing)|direct(?:ed|ing)|instruct(?:ed|ing)|'
    r'induc(?:ed|ing)|persuad(?:ed|ing)|lur(?:ed|ing)|drugg(?:ed|ing)|'
    r'expos(?:ed|ing)\s+(?:himself|herself|themselves)\s+to)'
    r'|'
    r'(?:(?:sexual|sex|oral\s+sex|inappropriate(?:\s+sexual)?|lewd|indecent|child)\s+)?'
    r'(?:abuse|molestation|assault|exploitation|rape|incest|trafficking|victimization|'
    r'pornography|csam|liberties)\s+(?:of|involving|depicting|showing|with|against|on|upon|to)'
    r'|'
    r'(?:sex(?:ual)?|oral\s+sex|inappropriate(?:\s+sexual)?|lewd|indecent)\s+'
    r'(?:acts?|conduct|contact|intercourse|offenses?|crimes?)\s+'
    r'(?:with|against|on|upon|to|involving)'
    r'|'
    r'(?:sexually\s+explicit|explicit|nude|naked|lewd|indecent|inappropriate|'
    r'pornographic|illicit|sexual|sex|covert|hidden[- ]camera|lascivious)\s+'
    r'(?:[a-z-]+\s+){0,1}'
    r'(?:images?|photos?|photographs?|pictures?|videos?|recordings?|files?|'
    r'material|content|messages?|chats?)\s+'
    r'(?:of|involving|depicting|showing|with|to)'
    r')\s+(?:both\s+|one\s+of\s+|two\s+of\s+)?$',
    re.IGNORECASE,
)

# Public appeals / advisory sentences where "their child" refers to the public's children.
_REL_ADVISORY_RE = re.compile(
    r'\b(?:anyone\s+who|if\s+you\s+(?:believe|suspect|think|know|have)|reason\s+to\s+believe|'
    r'we\s+(?:urge|encourage|ask|remind)|'
    r'(?:urged?|encourag(?:ed?|ing)|remind(?:ed|ing)?)\s+(?:all\s+|every\s+)?'
    r'(?:parents?|families|guardians?|teachers?|the\s+public)|'
    r'should\s+(?:call|contact|notify|report|speak|talk)|'
    r'talk\s+(?:with|to)\s+(?:their|your)\s+children)\b',
    re.IGNORECASE,
)

_REL_EARLIER_PERSON_RE = re.compile(
    r'\b(?:mothers?|fathers?|parents?|wom[ae]n|girls?|girlfriend|paramour|reporting\s+party|s?he\s+reported)\b',
    re.IGNORECASE,
)

_REL_LEGAL_ACCUSED_AFTER_RE = re.compile(
    r'^(?:,\s*(?:age\s+)?\d{1,3}\s*,|\s+of\s+(?:two|three|four|five|\d+|(?:a|an|the)\s+[\w\s-]{1,20}))?\s*'
    r'(?:was\s+|were\s+|has\s+been\s+|had\s+been\s+|is\s+)?'
    r'(?:arrested|charged|indicted|sentenced|convicted|plead(?:ed|s)?\s+guilty|'
    r'pled\s+guilty|admitted|accused|prosecuted|jailed|imprisoned|found\s+guilty|'
    r'detained|apprehended|booked|arraigned|faces\s+charges)\b',
    re.IGNORECASE,
)

_REL_NON_SUBJECT_PREFIX_RE = re.compile(
    r'\b(?:paid|coerced|forced|convinced|persuaded|asked|told|induced|directed|'
    r'instructed|enticed|lured|to|of|from|with|by|against)\s+(?:(?:a|an|the)\s+)?$',
    re.IGNORECASE,
)

_VICTIM_NOUN_RE = (
    r'(?:minor\s+|young\s+|child\s+|juvenile\s+|teenage\s+|\d+-year-old\s+)?'
    r'(?:victim|child|girl|boy|minor|teen|teenager|juvenile|student|player|athlete)'
)

_KIN_TERMS = (
    'father', 'mother', 'parent',
    'brother', 'sister', 'sibling',
    'uncle', 'aunt', 'cousin',
    'teacher', 'coach',
)
_KIN_ALT = '|'.join(_KIN_TERMS)

_ROLE_MODIFIERS = (
    r'(?:(?:former|local|retired|ex-|volunteer|part-time|full-time|longtime|veteran|'
    r'youth|school|high\s+school|middle\s+school|elementary(?:\s+school)?|junior\s+high|'
    r'grade\s+school|public\s+school|private\s+school|christian\s+school|catholic\s+school|'
    r'charter\s+school|preschool|kindergarten|daycare|substitute|special\s+education|'
    r'\d+(?:st|nd|rd|th)[- ]grade|(?:first|second|third|fourth|fifth|sixth|seventh|eighth)[- ]grade|'
    r'music|band|choir|piano|guitar|voice|vocal|drama|theater|theatre|art|math|science|'
    r'english|history|gym|pe|physical\s+education|sunday\s+school|bible|church|sports|athletic|'
    r'soccer|football|basketball|baseball|softball|swim(?:ming)?|track|volleyball|'
    r'tennis|wrestling|hockey|ice\s+hockey|field\s+hockey|lacrosse|gymnastics|'
    r'cheer(?:leading)?|dance|karate|martial\s+arts|taekwondo|boxing|golf|rugby|'
    r'diving|skating|ski|cross[- ]country|water\s+polo|little\s+league|pee\s+wee|aau|'
    r'travel|club|varsity|assistant|head|private|'
    r'biological|adoptive|foster|step|older|younger|elder|half)\s+){0,4}'
)

# 1. Explicit victim-relative phrase tied to accused as subject, copula, or appositive:
#    "the victim's father was arrested", "the biological father of the victim was indicted",
#    "John Doe, the victim's uncle, pleaded guilty", "defendant was the child's mother".
_REL_VICTIM_POSSESSIVE_RE = re.compile(
    rf'\bthe\s+{_VICTIM_NOUN_RE}(?:\'s|’s)\s+(?:biological\s+|adoptive\s+|foster\s+|older\s+|younger\s+)?'
    rf'(?P<rel>{_KIN_ALT})\b',
    re.IGNORECASE,
)

_REL_OF_VICTIM_RE = re.compile(
    rf'\b(?:the\s+)?(?:biological\s+|adoptive\s+|foster\s+|older\s+|younger\s+)?'
    rf'(?P<rel>{_KIN_ALT})\s+of\s+the\s+{_VICTIM_NOUN_RE}\b',
    re.IGNORECASE,
)

_REL_COPULA_VERB_RE = (
    r'(?:(?:also|formerly|previously)\s+)?'
    r'(?:(?:is|was)(?:\s+(?:also|formerly|previously))?'
    r'(?:\s+(?:working|serving|employed)\s+as)?'
    r'|(?:has|had)\s+been(?:\s+(?:working|serving|employed)\s+as)?'
    r'|had\s+(?:worked|served|acted)\s+as'
    r'|(?:served|worked|acted)\s+as)'
)

_REL_COPULA_RE = re.compile(
    rf'\b(?:the\s+)?(?:defendant|accused|suspect|perpetrator|offender|man|woman|he|she)\s+'
    rf'{_REL_COPULA_VERB_RE}\s+(?:the\s+|a\s+|an\s+)?'
    rf'(?:{_VICTIM_NOUN_RE}(?:\'s|’s)\s+)?{_ROLE_MODIFIERS}(?P<rel>{_KIN_ALT})\b',
    re.IGNORECASE,
)

# Proper-name copula for teacher/coach:
# "John Doe was working as an elementary school teacher when he was arrested."
# "John Doe is a tennis coach for children."
_REL_PROPER_NAME_ROLE_COPULA_RE = re.compile(
    rf'(?<![\'’]s\s)\b(?P<subj>[A-Z][a-z]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][A-Za-z\'-]+){{0,2}})'
    rf'(?:,\s*(?:age\s+)?\d{{1,3}}\s*,)?\s+'
    rf'(?i:{_REL_COPULA_VERB_RE})\s+(?i:the\s+|a\s+|an\s+)'
    rf'(?i:{_ROLE_MODIFIERS})(?P<rel>(?i:teacher|coach))\b'
)

_REL_NON_NAME_SUBJECTS = frozenset({
    'the', 'a', 'an', 'this', 'that', 'these', 'those', 'who', 'whom', 'which', 'what',
    'someone', 'anyone', 'everyone', 'nobody', 'police', 'authorities', 'investigators',
    'prosecutors', 'officials', 'victim', 'victims', 'witness', 'witnesses', 'mother',
    'father', 'parent', 'parents', 'wife', 'husband', 'sister', 'brother', 'daughter',
    'son', 'child', 'children', 'girl', 'boy', 'minor', 'student', 'teacher', 'coach',
    'officer', 'detective', 'agent', 'deputy', 'trooper', 'sergeant', 'captain',
    'lieutenant', 'judge', 'attorney', 'chief', 'sheriff', 'inspector', 'special',
    'undercover', 'federal', 'state', 'local', 'former', 'when', 'while', 'after',
    'before', 'because', 'although', 'however', 'during', 'according', 'there', 'here',
})

_REL_NON_ACCUSED_TITLE_PREFIX_RE = re.compile(
    r'(?:\b(?:officer|detective|det\.|sgt\.|lt\.|capt\.|agent|deputy|trooper|judge|'
    r'prosecutor|attorney|victim|witness|mother|father|parent|wife|husband|sister|'
    r'brother|aunt|uncle|grandmother|grandfather),?\s*|[\'’]s\s+)$',
    re.IGNORECASE,
)

# 2. Noun-role phrasing for teacher/coach (avoids verb "would coach her"):
#    "Middle school teacher sentenced to 30 years in federal prison."
#    "a youth soccer coach was arrested", "John Doe, a high school teacher, was sentenced",
#    "his position as a teacher/coach".
_REL_ROLE_SUBJECT_RE = re.compile(
    rf'(?:^|\b(?:a|an|the|former|local)\s+){_ROLE_MODIFIERS}(?P<rel>teacher|coach)\b',
    re.IGNORECASE,
)

_REL_HEADLINE_LOC_ROLE_RE = re.compile(
    rf'^(?P<loc>[A-Z][A-Za-z.-]+(?:\s+[A-Z][A-Za-z.-]+)?)\s+'
    rf'(?i:{_ROLE_MODIFIERS})(?P<rel>(?i:teacher|coach))\b'
)

_REL_POSITION_AS_RE = re.compile(
    rf'\b(?:position|role|authority|trust|job|work|employment)\s+as\s+(?:a|an|the)\s+'
    rf'{_ROLE_MODIFIERS}(?P<rel>{_KIN_ALT})\b',
    re.IGNORECASE,
)

# 3. Possessive victim kinship tied to accused in an offense context:
#    "abused his 10-year-old daughter" -> father, "exploited her son" -> mother,
#    "abused their child" -> parent, "molested his younger sister" -> brother,
#    "abused his niece" -> uncle, "abused her nephew" -> aunt, "abused his cousin" -> cousin.
_REL_POSSESSIVE_VICTIM_RE = re.compile(
    r'\b(?P<pron>his|her|their)\s+'
    r'(?:own\s+|biological\s+|adoptive\s+|foster\s+|young(?:er)?\s+|minor\s+|'
    r'juvenile\s+|teenage\s+|infant\s+|toddler\s+|\d+-year-old\s+){0,3}'
    r'(?P<target>daughters?|sons?|child(?:ren)?|stepdaughters?|stepsons?|stepchild(?:ren)?|'
    r'sisters?|brothers?|siblings?|nieces?|nephews?|cousins?)\b'
    r'(?![\s-]+(?:porn|sex|abuse|exploit|victim|erotica))'
    r'(?![\'’]s\b)',
    re.IGNORECASE,
)

_REL_STRANGER_RE = re.compile(
    r'\b(?:(?:defendant|accused|suspect|perpetrator|offender|he|she)\s+(?:was|is)\s+'
    r'(?:a\s+)?(?:complete\s+|total\s+)?stranger\b|'
    r'\b(?:complete\s+|total\s+)?stranger\s+to\s+the\s+(?:victim|child|girl|boy|minor|family)\b)',
    re.IGNORECASE,
)


def _map_possessive_target(pronoun: str, target: str) -> str:
    p = pronoun.lower()
    t = target.lower()
    if t in (
        'daughter', 'daughters', 'son', 'sons', 'child', 'children',
        'stepdaughter', 'stepdaughters', 'stepson', 'stepsons', 'stepchild', 'stepchildren',
    ):
        if p == 'his':
            return 'father'
        if p == 'her':
            return 'mother'
        return 'parent'
    if t in ('sister', 'sisters', 'brother', 'brothers', 'sibling', 'siblings'):
        if p == 'his':
            return 'brother'
        if p == 'her':
            return 'sister'
        return 'sibling'
    if t in ('niece', 'nieces', 'nephew', 'nephews'):
        if p == 'his':
            return 'uncle'
        if p == 'her':
            return 'aunt'
        return 'unknown'
    if t in ('cousin', 'cousins'):
        return 'cousin'
    return 'unknown'


def _clause_around(sentence: str, start: int, end: int) -> tuple[str, str]:
    """Return (before, after) within the local clause around a match."""
    before_full = sentence[:start]
    after_full = sentence[end:]
    boundary = r'(?:;|,\s*(?:and|but|while|after|when|because|who|leading)\b|\b(?:after|when|because|before|while)\b)'
    clause_break = re.search(rf'{boundary}(?!.*{boundary})', before_full, re.IGNORECASE)
    before = before_full[clause_break.end():] if clause_break else before_full
    after_break = re.search(boundary, after_full, re.IGNORECASE)
    after = after_full[:after_break.start()] if after_break else after_full
    return before, after


def _after_has_immediate_accused_verb(after: str) -> bool:
    """True when an accused/offense verb immediately follows a subject/appositive."""
    rest = _REL_OPTIONAL_SUBJECT_APPOSITIVE_RE.sub('', after, count=1)
    return bool(_REL_START_ACCUSED_VERB_RE.match(rest))


def _has_unaccused_earlier_person(before: str) -> bool:
    """True when an earlier mother, girlfriend or reporter is not the person arrested/charged."""
    for pm in _REL_EARLIER_PERSON_RE.finditer(before):
        prefix = before[:pm.start()]
        suffix = before[pm.end():]
        if _REL_NON_SUBJECT_PREFIX_RE.search(prefix):
            return True
        if not _REL_LEGAL_ACCUSED_AFTER_RE.match(suffix):
            return True
    return False


def _match_grounded_in_sentence(sentence: str) -> Optional[str]:
    # Check copula patterns: "the defendant was the victim's father / a youth coach"
    for m in _REL_COPULA_RE.finditer(sentence):
        before = sentence[:m.start()]
        after = sentence[m.end():]
        if _REL_UNDERCOVER_RE.search(before) or _REL_REPORTER_ACTION_RE.match(after):
            continue
        return m.group('rel').lower()

    # Check proper-name copula for teacher/coach:
    # "John Doe was working as an elementary school teacher..." / "John Doe is a tennis coach..."
    if not _REL_ADVISORY_RE.search(sentence):
        for m in _REL_PROPER_NAME_ROLE_COPULA_RE.finditer(sentence):
            subj_first = m.group('subj').split()[0].lower()
            if subj_first in _REL_NON_NAME_SUBJECTS:
                continue
            before = sentence[:m.start()]
            after = sentence[m.end():]
            if _REL_UNDERCOVER_RE.search(before) or _REL_REPORTER_ACTION_RE.match(after):
                continue
            if _REL_NON_ACCUSED_TITLE_PREFIX_RE.search(before):
                continue
            return m.group('rel').lower()

    # Check "position/role/trust as a teacher/coach/..."
    for m in _REL_POSITION_AS_RE.finditer(sentence):
        before = sentence[:m.start()]
        if _REL_UNDERCOVER_RE.search(before):
            continue
        return m.group('rel').lower()

    # Check "the victim's <rel>" and "<rel> of the victim" with immediate accused verb
    for pattern in (_REL_VICTIM_POSSESSIVE_RE, _REL_OF_VICTIM_RE):
        for m in pattern.finditer(sentence):
            before, after = _clause_around(sentence, m.start(), m.end())
            if _REL_UNDERCOVER_RE.search(sentence[:m.start()]):
                continue
            if _REL_REPORTER_ACTION_RE.match(after):
                continue
            is_appositive = bool(re.search(r',\s*$', before)) and bool(re.match(r'\s*,', after))
            after_for_verb = after.lstrip(' ,') if is_appositive else after
            if _after_has_immediate_accused_verb(after_for_verb):
                return m.group('rel').lower()

    # Check noun-role teacher/coach directly tied to an immediate accused verb
    for m in _REL_ROLE_SUBJECT_RE.finditer(sentence):
        before, after = _clause_around(sentence, m.start(), m.end())
        if _REL_UNDERCOVER_RE.search(sentence[:m.start()]):
            continue
        if _REL_REPORTER_ACTION_RE.match(after):
            continue
        is_appositive = bool(re.search(r',\s*$', before)) and bool(re.match(r'\s*,', after))
        after_for_verb = after.lstrip(' ,') if is_appositive else after
        if _after_has_immediate_accused_verb(after_for_verb):
            return m.group('rel').lower()

    # Check location-prefixed headline teacher/coach: "Texas middle school teacher sentenced..."
    m = _REL_HEADLINE_LOC_ROLE_RE.match(sentence)
    if m:
        loc_first = m.group('loc').split()[0].lower()
        after = sentence[m.end():]
        if (
            loc_first not in _REL_NON_NAME_SUBJECTS
            and not _REL_UNDERCOVER_RE.search(sentence[:m.start()])
            and not _REL_REPORTER_ACTION_RE.match(after)
            and _after_has_immediate_accused_verb(after)
        ):
            return m.group('rel').lower()

    # Check possessive victim kinship directly preceded by an offense phrase:
    # "abused his 10-year-old daughter", "explicit images of her daughter"
    if (
        _REL_OFFENSE_CONTEXT_RE.search(sentence)
        and not _REL_UNDERCOVER_RE.search(sentence)
        and not _REL_ADVISORY_RE.search(sentence)
    ):
        for m in _REL_POSSESSIVE_VICTIM_RE.finditer(sentence):
            before = sentence[:m.start()]
            if not _REL_DIRECT_OFFENSE_PREFIX_RE.search(before):
                continue
            if _has_unaccused_earlier_person(before):
                continue
            mapped = _map_possessive_target(m.group('pron'), m.group('target'))
            if mapped != 'unknown':
                return mapped

    # Check explicit stranger relationship to the victim
    if _REL_STRANGER_RE.search(sentence) and not _REL_UNDERCOVER_RE.search(sentence):
        return 'stranger'

    return None


def extract_relationship(case: Dict[str, Any]) -> Optional[str]:
    """
    Extract the accused's relationship to the victim when grounded in a sentence
    tying the relationship to the accused (not a reporting relative, undercover
    officer persona, or verb use such as "would coach her").
    Defaults to "unknown" when no accused-to-victim relationship is established.
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return 'unknown'

    for sentence in _REL_SENTENCE_SPLIT_RE.split(case_text.strip()):
        sentence = sentence.strip()
        if not sentence:
            continue
        rel = _match_grounded_in_sentence(sentence)
        if rel:
            return rel

    return 'unknown'


def _states_prior_conviction(text: str, year: Any = None) -> bool:
    """True when the text states this defendant's earlier conviction (#64).

    A match is dropped when the words just before it negate it ("no prior convictions"),
    make it hypothetical ("if he has a prior conviction", "defendants with prior
    convictions"), or make it this case's own ("sentenced … following his previous
    conviction"). A dated conviction counts only when its year is two or more years before
    the release's year, or before the latest year the text names when the release has no year.
    """
    for m in _PRIOR_CONVICTION_RE.finditer(text):
        if not prior_match_excluded(text, m.start()):
            return True
    try:
        release_year = int(str(year)[:4]) if year else None
    except ValueError:
        release_year = None
    if not release_year:
        from caselinker.processing.pattern.temporal_tags import latest_year_named

        release_year = latest_year_named(text)
    if release_year:
        for m in _DATED_CONVICTION_RE.finditer(text):
            if int(m.group(1)) <= release_year - 2:
                return True
    return False


def extract_previous_conviction(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract previous conviction information.

    Patterns:
    - "registered sex offender" / "previously convicted sex offender"
    - "prior conviction" / "previously convicted" / "repeat … offense"
    - "arrested when he was 16 years old"
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return None
    
    prev_conviction = {
        'is_registered': False,
        'has_prior_conviction': False,
        'age_at_first_offense': None,
    }
    
    if _REGISTERED_SEX_OFFENDER_RE.search(case_text):
        prev_conviction['is_registered'] = True
    if _PREVIOUSLY_CONVICTED_SEX_OFFENDER_RE.search(case_text):
        prev_conviction['is_registered'] = True
        prev_conviction['has_prior_conviction'] = True
    if _states_prior_conviction(case_text, case.get('year')):
        prev_conviction['has_prior_conviction'] = True
    
    # Extract age at first offense: "arrested when he was 16 years old"
    age_pattern = r'arrested\s+when\s+(he|she|they)\s+was\s+(\d+)\s+years?\s+old'
    age_match = re.search(age_pattern, case_text, re.IGNORECASE)
    if age_match:
        try:
            prev_conviction['age_at_first_offense'] = int(age_match.group(2))
        except (ValueError, IndexError):
            pass
    
    if (
        prev_conviction['is_registered']
        or prev_conviction['has_prior_conviction']
        or prev_conviction['age_at_first_offense'] is not None
    ):
        return prev_conviction
    return None


# Ordered (most specific first): canonical label shown in viz / facets, regex against case_text.
# Social / messaging, gaming, file hosting, early-era surfaces, livestreaming — offender or
# contact-side environments (stored on cases.platforms_used JSON column).
_PLATFORM_SPECS: List[Tuple[str, str]] = [
    ("Facebook Messenger", r"Facebook\s+Messenger|\bFB\s+Messenger\b"),
    ("Facebook", r"\bFacebook\b"),
    ("Instagram", r"\bInstagram\b"),
    ("Snapchat", r"\bSnap[\s-]?chat\b"),
    ("TikTok", r"\bTik[\s-]?Tok\b"),
    ("Twitter / X", r"\bTwitter\b|\bX\s*\(\s*formerly\s+Twitter\s*\)|\btwitter\.com\b|\bx\.com\b"),
    ("WhatsApp", r"\bWhatsApp\b"),
    ("Telegram", r"\bTelegram\b"),
    ("Skype", r"\bSkype\b"),
    ("FaceTime", r"\bFace\s?Time\b"),
    ("Kik", r"\bKik\b"),
    ("Discord", r"\bDiscord\b"),
    # Dating / hookup surfaces
    ("Grindr", r"\bGrindr\b"),
    ("Skout", r"\bSkout\b"),
    # Social / content platforms
    ("Reddit", r"\bReddit\b"),
    ("Tumblr", r"\bTumblr\b"),
    ("Yubo", r"\bYubo\b"),
    # Encrypted / anonymous messaging
    ("Wickr", r"\bWickr\b"),
    ("Chat Avenue", r"\bChat\s+Avenue\b"),
    ("Omegle", r"\bOmegle\b"),
    ("Whisper", r"(?<![A-Za-z])Whisper(?![A-Za-z])"),
    ("MeWe", r"\bMeWe\b"),
    ("Roblox", r"\bRoblox\b"),
    ("Minecraft", r"\bMinecraft\b"),
    ("Wizard 101", r"\bWizard\s*101\b"),
    ("Call of Duty", r"\bCall\s+of\s+Duty\b"),
    ("CS:GO", r"\bCS:GO\b|\bCSGO\b|Counter[- ]Strike(?:\s*:\s*Global\s+Offensive|\s+Global\s+Offensive)?"),
    ("Steam", r"\bSteam\b"),
    ("Xbox Live", r"\bX[\s-]?box\s+Live\b|\bX[\s-]?box\b"),
    # Not "PSN": in press releases that is Project Safe Neighborhoods. "PSP" is the Pennsylvania State Police.
    # As two words it needs its capitals: "a play station" is also a toy.
    ("PlayStation Network", r"\bPlayStations?(?![A-Za-z])|(?-i:\bPlay[ -]Station(?![A-Za-z]))"),
    ("Fortnite", r"\bFortnite\b"),
    ("Oculus", r"\bOculus\b|\bMeta\s+Quest\b"),
    ("VRChat", r"\bVRChat\b"),
    ("Monkey", r"\bapp called Monkey\b|\bMonkey\b(?=[^\n]{0,80}video chat with strangers)"),
    ("Chatroulette", r"\bChatroulette\b|\bChat\s+Roulette\b"),
    ("YouNow", r"\bYouNow\b"),
    ("Dropbox", r"\bDropbox\b|(?-i:\bDrop[\s-]Box\b)"),
    ("Google Drive", r"Google\s+Drive|\bGDrive\b"),
    # Mixed-case "Mega" needs storage context (see _mega_mentioned); handled in extract_platforms.
    ("Mega.nz", r"\bmega\.nz\b|\bMEGA\b"),
    ("MediaFire", r"\bMediaFire\b"),
    ("OneDrive", r"\bOneDrive\b|(?-i:\bOne[\s-]Drive\b)"),
    ("iCloud", r"\biCloud\b"),
    # Financial transfer
    ("Cash App", r"\bCash\s*App\b|\bCashApp\b"),
    # P2P distribution (also in extract_technology_signals; platforms_used for Q1 table)
    ("BitTorrent", r"\bBit[\s-]?Torrent\b"),
    ("LimeWire", r"\bLimeWire\b|\bLime\s*Wire\b"),
    ("Kazaa", r"\bKazaa\b"),
    ("Gigatribe", r"\bGigaTribe\b"),
    # Anonymization — context-required; no bare \bTor\b (avoids senator/director/factor substrings)
    (
        "Tor",
        r"\bTor\s+[Bb]rowser\b|\bTor\s+[Nn]etwork\b|\bthe\s+Tor\s+network\b"
        r"|\bvia\s+Tor\b|\busing\s+Tor\b|\bthrough\s+Tor\b|\bTor\s+to\s+access\b",
    ),
    ("IMVU", r"\bIMVU\b"),
    # AIM must match uppercase only (IGNORECASE would hit prose "aim" = goal). Handled in extract_platforms.
    ("AOL Instant Messenger", r"AOL\s+Instant\s+Messenger"),
    ("IRC", r"\bIRC\b|Internet\s+Relay\s+Chat"),
    ("Yahoo Chat", r"Yahoo\s+Chat|\bYahoo!\s+Messenger\b"),
    ("MySpace", r"\bMySpace\b"),
    ("Craigslist", r"\bCraig(?:'|\u2019)?s[\s-]?list\b"),
    ("YouTube Live", r"YouTube\s+Live"),
    ("YouTube", r"\bYouTube\b"),
    ("Twitch", r"\bTwitch\b"),
    ("Webcam platform", r"\bMyFreeCams\b|\bMFC\b(?!\s+Pennsylvania)|\bwebcam\s+platform\b|\bwebcam\b"),
    # Named generative products (tool → also adds Gen AI umbrella when matched)
    ("ChatGPT", r"\bChat\s*GPT\b|\bChatGPT\b"),
    ("Stable Diffusion", r"\bStable\s+Diffusion\b"),
    ("Midjourney", r"\bMidjourney\b"),
    ("DALL-E", r"\bDALL[\s-]?E\b"),
    ("Google Photos", r"\bGoogle\s+Photos?\b"),
    ("MeetMe", r"\bMeetMe\b"),
    ("Backpage", r"\bBackpage\b"),
    ("Chatstep", r"\bChatstep\b"),
    ("Musical.ly", r"\bMusical\.ly\b"),
    ("Freenet", r"\bFreenet\b"),
    ("LiveMe", r"\bLive\.?Me\b"),
    ("Viber", r"\bViber\b"),
    ("Google Hangouts", r"\bGoogle\s+Hangouts?\b"),
    # Generics (after named brands)
    ("online", r"\bonline\b"),
    # "internet" is how an offense was done, not a platform: see extract_technology_signals (#383).
    # Avoid tagging "Internet Relay Chat" / "...Relay Chat" as generic chat (IRC row handles IRC).
    ("chat", r"(?<![Rr]elay\s)\bchat(ting|ted|s)?\b"),
    ("social media", r"\bsocial\s+media\b"),
]


# Issuing-agency "follow us" footers name platforms the agency posts on, not offense
# instruments (#21). Masked before platform matching only.
# Within one sentence: a period ends it only when followed by whitespace and not part of a
# dotted initialism ("U.S. Attorney's Office", "U.S. Customs" stay inside the sentence).
_SENT = r"(?:\b(?:[A-Z]\.){2,}|[^.]|\.(?=\S))"
_SENT_LINE = r"(?:\b(?:[A-Z]\.){2,}|[^.\n]|\.(?=\S))"
_FOOTER_BRANDS = r"(?:Twitter|X|Facebook|Instagram|YouTube|TikTok)"
_AGENCY_SOCIAL_FOOTER_RES: List[re.Pattern] = [
    # NJ AG: "Follow the New Jersey Attorney General's Office online at Twitter, Facebook,
    # Instagram & YouTube . The social media links provided are for reference only."
    # Some extractions lose the "Follow the ..." lead-in and start at "Office online at".
    re.compile(rf"\b(?:Follow\s+the\s+[^\n]{{0,120}}?\s+)?Office\s+online\s+at\b{_SENT}{{0,200}}"),
    re.compile(
        r"\b(?:The\s+)?social\s+media\s+links?\s+provided\s+are\s+for\s+reference\s+only\b",
        re.IGNORECASE,
    ),
    # Agency voice: "Follow us on Twitter @DCoNews", "follow us on X, formerly known as
    # Twitter, @ERONewOrleans", "Follow us on social: Facebook | Twitter | ...".
    re.compile(rf"\bfollow\s+us\s+on\b{_SENT}{{0,250}}", re.IGNORECASE),
    # Named account + handle: "Follow the U.S. Marshals on Twitter @USMSCleveland",
    # "Follow the Director of CBP's ... Field Office on Twitter at @DFOLaredo , on Instagram ...".
    # Capital F + capitalized object + @handle keeps offender quotes ("Follow me on Snapchat").
    re.compile(
        rf"\bFollow\s+(?:the\s+)?(?=[A-Z]){_SENT_LINE}{{0,120}}?\bon\s+{_FOOTER_BRANDS}\b"
        rf"{_SENT}{{0,250}}?@\w+{_SENT}{{0,200}}"
    ),
    # USMS: "You can also follow the latest news and updates about the U.S. Marshals Service
    # on Facebook and X (formerly Twitter); @USMarshalsHQ".
    re.compile(rf"\bfollow\s+the\s+latest\s+news\b{_SENT}{{0,250}}?@\w+", re.IGNORECASE),
    # "... is available online at Twitter: @OFFICE" (doj_safe_childhood_2022_619, _2021_135).
    re.compile(
        rf"\b(?:is|are)\s+available\s+online\s+at\s+{_FOOTER_BRANDS}\b\s*:?\s*@\w+{_SENT}{{0,200}}",
        re.IGNORECASE,
    ),
    # "available on the Attorney General's Twitter page" (ohio_ag_2020_003).
    # Keep the office phrase capitalized so "available on the defendant's Twitter page" survives.
    re.compile(
        rf"\b(?i:available\s+on\s+the)\s+(?:(?:(?:U\.S\.\s+)?[A-Z][A-Za-z.'\u2019-]*\s+){{1,6}}|(?i:attorney\s+general['\u2019]s)\s+)"
        rf"(?i:{_FOOTER_BRANDS})\s+(?i:page|account|feed|channel|profile)\b"
    ),
    # "1. Download video 2. Watch on YouTube" (qps_2024_001).
    re.compile(
        r"\b\d+\.\s*Download\s+video[\s.,;:|/-]+\d+\.\s*Watch\s+on\s+YouTube\b",
        re.IGNORECASE,
    ),
    # "Follow the Director ... on Twitter at OFFICE" with no "@" (cbp_2026_052).
    # Requires capitalized lead-in and capitalized handle token so offender requests survive.
    re.compile(
        rf"\bFollow\s+(?:the\s+)?(?=[A-Z]){_SENT_LINE}{{0,120}}?\bon\s+{_FOOTER_BRANDS}\s+at\s+"
        rf"(?=[A-Z0-9_@])[A-Za-z0-9_@.]+"
        rf"(?:[ \t]*,[ \t]*(?:and\s+)?on\s+{_FOOTER_BRANDS}\s+at\s+[A-Za-z0-9_@.]+)*"
    ),
]

# Standard Project Safe Childhood boilerplate (#383): "...individuals who exploit children via the
# Internet". That sentence describes the program, not this offense. It is masked only for
# technology signals (offense_technology), not for platform matching. Both the program name and
# the boilerplate phrase must sit in the same sentence, so a case sentence is not masked.
_SAFE_CHILDHOOD_INTERNET_RE = re.compile(
    rf"\bProject\s+Safe\s+Childhood\b{_SENT}{{0,400}}?\bwho\s+exploit\s+children\s+"
    rf"(?:over|via|through|on)\s+(?:the\s+)?Internet\b{_SENT}{{0,200}}",
    re.IGNORECASE,
)


# "Mega" is also a dog's name, a surname and an adjective ("mega church") (#58). The bare
# capitalized word counts only beside file-hosting language; mega.nz and MEGA always count.
_MEGA_STRICT_RE = re.compile(r"\bmega\.nz\b|\bMEGA\b|\b[Mm]ega\s+(?:folder|link|account|app|drive)s?\b")
_MEGA_NAME_RE = re.compile(r"\bMega\b")
_MEGA_CONTEXT_RE = re.compile(
    r"\bcloud\b|\bstorage\b|\bfile[- ]?(?:shar|host)\w*|\bservers?\b|\baccounts?\b|\bapps?\b"
    r"|\bapplications?\b|\bservices?\b|\blinks?\b|\bupload\w*|\bdownload\w*|\bencrypt\w*"
    r"|\bfolders?\b|\bplatforms?\b|\bLtd\b|\bLimited\b",
    re.IGNORECASE,
)


def _mega_mentioned(text: str) -> bool:
    if _MEGA_STRICT_RE.search(text):
        return True
    for m in _MEGA_NAME_RE.finditer(text):
        window = text[max(0, m.start() - 80) : m.start()] + " " + text[m.end() : m.end() + 80]
        if _MEGA_CONTEXT_RE.search(window):
            return True
    return False


def mask_agency_social_footers(text: str) -> str:
    """Blank out agency social-media footer sentences so their brand names are not matched."""
    for rx in _AGENCY_SOCIAL_FOOTER_RES:
        text = rx.sub(" ", text)
    return text


def _pathway_lexicon() -> Dict[str, Any]:
    return {
        "specs": _PLATFORM_SPECS,
        "footer_patterns": _AGENCY_SOCIAL_FOOTER_RES,
        "mega_strict": _MEGA_STRICT_RE,
        "mega_name": _MEGA_NAME_RE,
        "mega_context": _MEGA_CONTEXT_RE,
    }


def extract_platform_pathway(case_text: str) -> Dict[str, Any]:
    """First mentions and stated moves. Does not change ``platforms_used``."""
    from caselinker.processing.pattern.platform_pathways import analyze_platform_pathway

    return analyze_platform_pathway(case_text or "", **_pathway_lexicon())


def public_platform_transitions(
    case_id: str,
    case_text: str,
    platforms_used: Any,
    spans: Iterable,
) -> Dict[str, Any]:
    """Read-time view for one case. Excerpts are masked. The stored set is not reordered."""
    from caselinker.processing.pattern.platform_pathways import case_transition_view

    return case_transition_view(
        case_id, case_text or "", platforms_used, spans, **_pathway_lexicon(),
    )


def public_platform_transition_cohort(cases: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Stated edges for a case list. Co-occurrence adds no edge."""
    from caselinker.processing.pattern.platform_pathways import cohort_transition_view

    return cohort_transition_view(cases, **_pathway_lexicon())


def extract_platforms(case: Dict[str, Any]) -> List[str]:
    """
    Extract platforms and online methods used (contact / distribution surfaces).

    Named brands and early-era chat surfaces map to stable labels for ``platforms_used``.
    The return value is a sorted set: it is not narrative order and it is not a pathway.
    Stated moves live in ``platform_transitions``; first-mention order lives in
    ``platform_events``. Generic ``online`` / ``chat`` / ``social media`` stay in this list.
    They are tags, not named apps: rankings, event channels, and app
    queries leave them out. They are last so a specific hit wins visually in the same
    list. Agency "follow us" footers are masked first (#21). ``internet`` is an offense
    technology and lives in ``offense_technology`` (#383).
    """
    case_text = case.get("case_text", "")
    if not case_text:
        return []
    case_text = mask_agency_social_footers(case_text)

    found: List[str] = []
    seen = set()
    if _GEN_AI_TOOL_RE.search(case_text):
        found.append("Gen AI")
        seen.add("Gen AI")
    for label, pattern in _PLATFORM_SPECS:
        if label in seen:
            continue
        if label == "AOL Instant Messenger":
            if re.search(r"\bAIM\b", case_text) or re.search(
                pattern, case_text, re.IGNORECASE
            ):
                found.append(label)
                seen.add(label)
            continue
        # Valve Steam (case-sensitive — avoids STEAM education-program acronyms).
        if label == "Steam":
            if re.search(pattern, case_text):
                found.append(label)
                seen.add(label)
            continue
        # Whisper app (case-sensitive — avoids prose "whisper").
        if label == "Whisper":
            if re.search(pattern, case_text):
                found.append(label)
                seen.add(label)
            continue
        if label == "Mega.nz":
            if _mega_mentioned(case_text):
                found.append(label)
                seen.add(label)
            continue
        # Tor — case-sensitive pattern only (no bare "tor" substring matches).
        if label == "Tor":
            if re.search(pattern, case_text):
                found.append(label)
                seen.add(label)
            continue
        if re.search(pattern, case_text, re.IGNORECASE):
            found.append(label)
            seen.add(label)
            if label in ("ChatGPT", "Stable Diffusion", "Midjourney", "DALL-E"):
                if "Gen AI" not in seen:
                    found.append("Gen AI")
                    seen.add("Gen AI")

    return sorted(found)


def extract_technology_signals(case: Dict[str, Any]) -> Dict[str, List[str]]:
    """
    Non-platform technology cues stored in ``extracted_features`` (slim blob, merged on read).

    Buckets:
    - ``investigation_technology``: LE / platform detection tooling (PhotoDNA, hashing, etc.)
    - ``anonymization_network``: Tor, I2P, dark web phrasing, cryptocurrency as financial layer
    - ``p2p_clients``: historical P2P / file-trading clients (distinct from cloud file *hosting*
      labels in ``platforms_used`` where applicable)
    - ``offense_technology``: how the offense was carried out, not where (e.g. "over the
      internet"). Kept out of ``platforms_used`` (#383).
    """
    case_text = case.get("case_text", "")
    if not case_text:
        return {}
    case_text = _SAFE_CHILDHOOD_INTERNET_RE.sub(" ", case_text)

    inv: List[str] = []
    anon: List[str] = []
    p2p: List[str] = []
    offense: List[str] = []

    _inv_specs = [
        ("PhotoDNA", r"PhotoDNA"),
        ("CSAI Match", r"CSAI\s*Match|Content\s+Safety\s+API"),
        ("hash matching", r"hash\s+match(?:ing|es)?|matched\s+against\s+known\s+hashes|perceptual\s+hash"),
        ("CyberTipline", r"Cyber\s*Tipline|CyberTip|Cybertipline|Cyber\s*Tip\s*Line"),
    ]
    _anon_specs = [
        ("Tor", r"\bTor\s+Browser\b|\bTor\s+network\b|\bvia\s+Tor\b|\bon\s+Tor\b|\bTor\s+Project\b"),
        ("I2P", r"\bI2P\b"),
        ("dark web", r"dark\s*web|darkweb"),
        ("cryptocurrency", r"\bBitcoin\b|\bEthereum\b|\bcryptocurrency\b|\bcrypto\s+wallet\b"),
    ]
    _p2p_specs = [
        ("LimeWire", r"\bLimeWire\b"),
        ("BitTorrent", r"\bBitTorrent\b|\btorrent\s+file\b|\btorrenting\b"),
        ("Kazaa", r"\bKazaa\b"),
        ("Gigatribe", r"\bGigatribe\b"),
        (
            "peer-to-peer",
            r"\b(?:peer[-\s]+(?:to|2)[-\s]+peer|P2P)\b"
            r"(?!\s+(?:payments?|transactions?|transfers?|lending|banking|money|wallets?|presentations?)\b)",
        ),
    ]
    def _collect(specs: List[Tuple[str, str]], bucket: List[str]) -> None:
        sset = set()
        for label, pat in specs:
            if label in sset:
                continue
            if re.search(pat, case_text, re.IGNORECASE):
                bucket.append(label)
                sset.add(label)

    _offense_specs = [
        ("internet", r"\b(?:over|via|through|on)\s+(?:the\s+)?internet\b"),
    ]

    _collect(_inv_specs, inv)
    _collect(_anon_specs, anon)
    _collect(_p2p_specs, p2p)
    _collect(_offense_specs, offense)

    out: Dict[str, List[str]] = {}
    if inv:
        out["investigation_technology"] = sorted(inv)
    if anon:
        out["anonymization_network"] = sorted(anon)
    if p2p:
        out["p2p_clients"] = sorted(p2p)
    if offense:
        out["offense_technology"] = sorted(offense)
    return out


def extract_evidence_volume(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract evidence volume: images, videos, storage size, messages.
    Patterns: "over 600 images", "1.5TB", "200,000 images", "10,000 chat messages"
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return None
    
    evidence = {
        'images': None,
        'videos': None,
        'storage_size': None,
        'messages': None
    }
    
    # Extract image counts: "over 600 images", "200,000 images", "over 1,000 images"
    image_patterns = [
        r'(over|more\s+than|approximately)?\s*(\d{1,3}(?:[,\.]\d{3})*)\s+images?',
        r'(\d{1,3}(?:[,\.]\d{3})*)\s+pictures?',
    ]
    for pattern in image_patterns:
        match = re.search(pattern, case_text, re.IGNORECASE)
        if match:
            try:
                num_str = match.group(2) if match.lastindex >= 2 else match.group(1)
                num_str = num_str.replace(',', '').replace('.', '')
                evidence['images'] = int(num_str)
                break
            except (ValueError, IndexError, AttributeError):
                continue
    
    # Extract video counts: "videos", "movies"
    video_patterns = [
        r'(\d{1,3}(?:[,\.]\d{3})*)\s+videos?',
        r'(\d{1,3}(?:[,\.]\d{3})*)\s+movies?',
    ]
    for pattern in video_patterns:
        match = re.search(pattern, case_text, re.IGNORECASE)
        if match:
            try:
                num_str = match.group(1).replace(',', '').replace('.', '')
                evidence['videos'] = int(num_str)
                break
            except (ValueError, IndexError):
                continue
    
    # Extract storage size: "1.5TB", "10GB", "500MB"
    storage_pattern = r'(\d+\.?\d*)\s*(TB|GB|MB)'
    storage_match = re.search(storage_pattern, case_text, re.IGNORECASE)
    if storage_match:
        try:
            size = storage_match.group(1)
            unit = storage_match.group(2).upper()
            evidence['storage_size'] = f"{size}{unit}"
        except (ValueError, IndexError):
            pass
    
    # Extract message counts: "10,000 chat messages"
    message_pattern = r'(\d{1,3}(?:[,\.]\d{3})*)\s+(chat\s+)?messages?'
    message_match = re.search(message_pattern, case_text, re.IGNORECASE)
    if message_match:
        try:
            num_str = message_match.group(1).replace(',', '').replace('.', '')
            evidence['messages'] = int(num_str)
        except (ValueError, IndexError):
            pass
    
    return evidence if any(evidence.values()) else None


_INVESTIGATION_TYPE_PRIORITY = (
    "undercover", "proactive", "reactive", "online", "cybertip", "unknown",
)
# "online" may sit a few words before "investigation" ("online child exploitation
# investigation"). An unbounded gap also matches a later, unrelated "investigation",
# which stored "online" on cases that never said the investigation was online.
_INV_NEAR = r"(?:\s+\S+){0,3}\s+"
_CYBERTIP_PATTERN = (
    r"Cyber\s*Tipline|CyberTip(?:line)?|Cybertipline|Cyber\s*Tip\s*Line"
    r"|missingkids\.org/cybertipline|NCMEC\s+(?:Cyber\s*)?Tipline"
)
_METHOD_TYPE_KEYS = frozenset({"undercover", "proactive", "reactive", "online"})


def _primary_investigation_type(types: List[str]) -> Optional[str]:
    for label in _INVESTIGATION_TYPE_PRIORITY:
        if label in types:
            return label
    return types[0] if types else None


def extract_investigation_info(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract investigation type(s) and agencies involved.

    Types (non-exclusive): "proactive", "reactive", "online", "undercover", "cybertip"
    A case may be both undercover and cybertip (e.g. CyberTipline report leading to UC work).

    Agencies: "AZICAC", "FBI", "Phoenix Police", "ICAC", "HSI", "MCSO", "DPS"
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return None

    types: List[str] = []

    if re.search(_CYBERTIP_PATTERN, case_text, re.IGNORECASE):
        types.append("cybertip")

    # Gate for method subtypes: need "investigation(s)" or "operation(s)" in narrative.
    has_inv_signal = (
        re.search(r'\binvestigations?\b', case_text, re.IGNORECASE)
        or re.search(r'\boperations?\b', case_text, re.IGNORECASE)
    )
    if has_inv_signal:
        # Check "undercover" before "proactive" (e.g. "proactive undercover investigation").
        type_patterns = {
            "undercover": r'\bunder\s*cover\b|\bundercover\b(?:\s+(?:\S+\s+)*(?:operation|operations|investigation|detective[s]?))?',
            "proactive": rf'\bproactive\b{_INV_NEAR}(?:investigation|operation[s]?)',
            "reactive": rf'\breactive\b{_INV_NEAR}(?:investigation|operation[s]?)',
            "online": rf'\bonline\b{_INV_NEAR}(?:investigation|operation[s]?)',
        }
        for inv_type, pattern in type_patterns.items():
            if re.search(pattern, case_text, re.IGNORECASE) and inv_type not in types:
                types.append(inv_type)
        # A CyberTip is a way the case started. Do not also store "unknown"
        # just because the release uses the word "investigation" later.
        if "cybertip" not in types and not any(t in _METHOD_TYPE_KEYS for t in types):
            types.append("unknown")

    if not types:
        return None

    investigation = {
        'types': types,
        'type': _primary_investigation_type(types),
        'agencies': [],
    }

    # Extract agencies (state names alone are not agencies — use NER/full names)
    agencies = [
        'AZICAC', 'FBI', 'Phoenix Police', 'ICAC', 'HSI', 'MCSO', 'DPS',
        'NCMEC', 'CEOS', 'USMS', 'USSS', 'ICE', 'DOJ',
        "U.S. Attorney's Office",
    ]

    for agency in agencies:
        for alias_pat, alias_flags in _agency_aliases(agency):
            if re.search(alias_pat, case_text, alias_flags):
                investigation['agencies'].append(agency)
                break

    return investigation


# Spelled-out / alternate forms → canonical regex agency label
_AGENCY_EXTRA_PATTERNS: Dict[str, List[Tuple[str, int]]] = {
    "NCMEC": [(r"National Center for Missing", re.I)],
    "CEOS": [(r"Child Exploitation and Obscenity Section", re.I)],
    "USMS": [(r"U\.?\s*S\.?\s*Marshals(?:\s+Service)?", re.I),
              (r"United States Marshals(?:\s+Service)?", re.I)],
    "USSS": [(r"U\.?\s*S\.?\s*Secret Service", re.I),
             (r"United States Secret Service", re.I)],
    "DOJ": [(r"Department of Justice", re.I)],
    "ICE": [(r"Immigration and Customs Enforcement", re.I)],
    "U.S. Attorney's Office": [
        # Case-action forms — not plural "U.S. Attorneys' Offices" PSC boilerplate
        (r"Assistant\s+U\.?\s*S\.?\s+Attorneys?\b", re.I),
        (r"Assistant\s+United\s+States\s+Attorneys?\b", re.I),
        (r"U\.?\s*S\.?\s+Attorney['\u2019]s\s+Office\b", re.I),
        (r"United\s+States\s+Attorney['\u2019]s\s+Office\b", re.I),
        (r"U\.?\s*S\.?\s+Attorney\s+for\s+the\b", re.I),
        (r"United\s+States\s+Attorney\s+for\s+the\b", re.I),
        (r"U\.?\s*S\.?\s+Attorney\s+[A-Z]", re.I),
        (r"United\s+States\s+Attorney\s+[A-Z]", re.I),
        (r"\bUSAO\b", re.I),
        (r"Office\s+of\s+the\s+United\s+States\s+Attorney\b", re.I),
    ],
}


def _agency_aliases(agency: str) -> List[Tuple[str, int]]:
    """
    Build the list of regex patterns that should count as a mention of
    ``agency`` in case narrative text.

    For all-uppercase abbreviations (e.g. ``FBI``, ``HSI``, ``ICAC``,
    ``DPS``, ``MCSO``), source documents frequently spell them with
    interleaved dots — ``F.B.I.``, ``H.S.I.``, ``I.C.A.C.``. The default
    ``\\b<word>\\b`` regex misses those forms because ``.`` is a word
    boundary, so we also generate a dotted-letter variant. The canonical
    label (``FBI``) is always what gets stored.

    Returns ``(pattern, flags)`` tuples. Short acronyms that double as
    common English words (``ICE``) use case-sensitive matching only.
    """
    # ICE lowercase is a common English word; DOJ acronym in URLs — case-sensitive.
    case_sensitive = frozenset({"ICE", "DOJ"})
    flags = 0 if agency in case_sensitive else re.I
    patterns: List[Tuple[str, int]] = [
        (r'(?<![A-Za-z])' + re.escape(agency) + r'(?![A-Za-z])', flags)
    ]
    if (
        len(agency) >= 2
        and ' ' not in agency
        and agency.isupper()
        and agency.isalpha()
        and agency not in case_sensitive
    ):
        dotted = r'(?<![A-Za-z])' + r'\.?'.join(re.escape(c) for c in agency) + r'\.?(?![A-Za-z])'
        patterns.append((dotted, re.I))
    patterns.extend(_AGENCY_EXTRA_PATTERNS.get(agency, []))
    return patterns


def _normalize_prosecution_charge_text(charge: str) -> str:
    """Collapse whitespace/newlines in a captured charge phrase."""
    return re.sub(r'\s+', ' ', charge).strip()


# Headline/byline pollution often glued to regex captures (e.g. "…pornography BY SHELLI POOLE").
_PROSECUTION_CHARGE_BYLINE_RE = re.compile(
    r'\bBY\s+[A-Z][A-Z\s\'\.-]{2,}(?:\s+'
    r'(?:JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|'
    r'SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)\b)?',
    re.IGNORECASE,
)


def _is_junk_prosecution_charge(charge: str) -> bool:
    """Reject digit-only, too-short, or byline-contaminated charge captures."""
    if not charge:
        return True
    if len(charge) < 4:
        return True
    if re.fullmatch(r'\d+', charge):
        return True
    alnum = re.sub(r'[^\w\s]', '', charge).strip()
    if len(alnum) < 4:
        return True
    if re.match(r'^(?:By|Source|Posted|Updated)\b', charge, re.IGNORECASE):
        return True
    if _PROSECUTION_CHARGE_BYLINE_RE.search(charge):
        return True
    return False


# Where a charge ends when no comma or period does it: the judge, the date, the court, the next clause.
_CHARGE_TAIL_RE = re.compile(
    r"\s+(?:"
    r"(?:before|after|following|announced|today|yesterday|stemming|arising|according\s+to|filed|pending"
    r"|as\s+well\s+as|as\s+part\s+of|in\s+con(?:nection|junction)\s+with|related\s+to\s+(?:his|her|their)"
    r"|for\s+(?:his|her|their)|(?:to|of|for|on|in)\s+which\s+(?:he|she|they)|which\s+(?:he|she|they|was|were|are))\b"
    r"|against(?=\s*$|\s+(?:him|her|them)\b|\s+(?!Child|Minor|Nature|Person)(?-i:[A-Z][a-z]))"
    r"|(?:by|in\s+front\s+of)\s+(?:[\w.]+\s+){0,4}(?:judge|jury|court|attorney)\b"
    r"|(?:and\s+)?(?:(?:he|she|they)\s+)?(?<!who )(?<!which )(?<!that )(?:was|were|is|are|has|had|will|faces)\b"
    r"|and\s+(?:his|her|their|he|she|they|sentenced|remanded|ordered|admitted|then|also)\b"
    r"|(?:(?:from|on|in|between|since)\s+)+(?:or\s+about\s+)?(?:(?:19|20)\d\d|(?:mon|tues|wednes|thurs|fri|satur|sun)day"
    r"|(?:jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)(?:uary|ruary|ch|il|e|y|ust|tember|ober|ember)?|may\s+\d)\b"
    r"|in\s+(?:[\w.]+\s+){0,4}(?:court|county|jury\s+trial)\b"
    r").*$",
    re.IGNORECASE,
)
# "two counts before Judge ...", "both counts on Tuesday": what follows the number is not a charge.
_NOT_A_CHARGE_RE = re.compile(
    r"(?:before|after|against|in|on|at|by|with|from|to|and|or|was|were|is|are|he|she|they|which|who|said|sentenced"
    r"|stemming|arising|that|alleg(?:ed|ing)\s+that|information\s+which|charging\s+documents"
    r"|each|(?:the\s+)?(?:\w+\s+)?(?:indictment|complaint))\b",
    re.IGNORECASE,
)
# Without "of" ("5 counts sexual abuse"), the next words are a charge only when they name an offense.
_OFFENSE_WORD_RE = re.compile(
    r"child|minor|juvenile|sex|porn|abus|exploit|possess|distribut|produc|receiv|receipt|traffick|assault|rape|sodomy|molest|indecen"
    r"|obscen|lewd|solicit|entic|luring|groom|coerc|transport|transmi|disseminat|pander|promot|conspir|kidnap|murder|weapon|firearm"
    r"|drug|batter|burglar|theft|fraud|stalk|harass|extort|voyeur|endanger|neglect|cruelty|incest|felony|misdemeanor|class\s|degree"
    r"|offen[cs]|violat|attempt|unlawful|illegal|criminal|computer|register|brib|obstruct|tamper|robbery|larceny|corrupt|furnish",
    re.IGNORECASE,
)


def _trim_charge_tail(charge: str) -> str:
    """'possession of X before Judge Y' -> 'possession of X'."""
    charge = re.sub(r"^for\s+", "", charge, flags=re.IGNORECASE)
    return re.sub(r"(?:\s+(?:and|or)|[\s(\u2013\u2014-])+$", "", _CHARGE_TAIL_RE.sub("", charge))


# Terminal-stage-wins precedence (low → high). If text mentions both
# "arrested" and "convicted", booking_status becomes "convicted".
#
# "acquitted" is intentionally omitted: ICAC press releases are success stories;
# "acquitted" usually refers to a prior case or partial acquittal, not the outcome
# of the featured prosecution.
_PROSECUTION_STATUS_PRECEDENCE: Tuple[Tuple[int, str, str], ...] = (
    (1, r'\barrested\b', 'arrested'),
    (2, r'\bbooked\b', 'booked'),
    (3, r'\bcharged\b', 'charged'),
    (4, r'\bindicted\b', 'indicted'),
    (
        5,
        r'\b(?:pleaded|pled|pleads|pleading)\s+(?:guilty|no\s+contest)\b',
        'pleaded_guilty',
    ),
    (6, r'\bconvicted\b', 'convicted'),
    # NZ and UK releases report the term as "jailed for 18 months" / "imprisoned for four
    # years". The duration is required: "jailed for possessing …" is a headline, not a term.
    (
        7,
        r'\bsentenced\b|\b(?:jailed|imprisoned)(?:\s+(?:today|yesterday))?\s+for\s+(?:life\b|(?:\d+|a|one|two|three|four|five|six|seven'
        r'|eight|nine|ten|eleven|twelve|fifteen|eighteen|twenty)(?:[\s-]+and[\s-]+(?:a[\s-]+)?half)?'
        r'[\s-]+(?:years?|months?|weeks?)\b)',
        'sentenced',
    ),
)

# Counts written as words ("five counts") read like digits, up to twenty.
_COUNT_NUMBER_WORDS = {
    word: n
    for n, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(),
        start=1,
    )
}

# "N count(s) [of] CHARGE" — stop at newline (not comma-only) to avoid swallowing bylines.
# "Lying to an officer, one count" ends a line: a next line with a capital is another entry of the list.
# A charge also ends where the next count starts ("... and two counts of ...").
# A hyphen before the number blocks "ninety-nine counts" from matching "nine counts".
_COUNT_NUMBER = r'(?:\d+|' + '|'.join(_COUNT_NUMBER_WORDS) + r')'
_CHARGE_COUNT_RE = re.compile(
    r'(?<![\w-])(' + _COUNT_NUMBER + r')(?:\s*\(\d+\))?\s+counts?(?:\s+(?P<of>(?:each\s+)?of\s+)|[ \t]+|[ \t]*\n[ \t]*(?=(?-i:[a-z])))(?P<charge>[^\n,;]+?)'
    r'(?=\s*(?:,|\.|;|\n|$)|\s+and\s+' + _COUNT_NUMBER + r'(?:\s*\(\d+\))?\s+counts?\b)',
    re.IGNORECASE,
)

# Program footers name the problem, not the charge. "child sexual exploitation and
# abuse" and the CEOS name were matching the bare charge list.
_CHARGE_BOILERPLATE = (
    re.compile(r"child sexual exploitation and abuse", re.IGNORECASE),
    re.compile(r"child exploitation and obscenity section", re.IGNORECASE),
    re.compile(r"project safe childhood", re.IGNORECASE),
)


def _text_without_program_boilerplate(case_text: str) -> str:
    text = case_text
    for pattern in _CHARGE_BOILERPLATE:
        text = pattern.sub(" ", text)
    return text


# Bare charge phrases when no "N counts" prefix is present (longest / specific first).
_BARE_CHARGE_PHRASES: Tuple[Tuple[re.Pattern, str], ...] = tuple(
    (re.compile(pat, re.IGNORECASE), label)
    for pat, label in [
        (r'\bsexual exploitation of a minor\b', 'sexual exploitation of a minor'),
        (r'\bsexual exploitation of\s+a\s+child\b', 'sexual exploitation of a child'),
        (r'\bsexual exploitation of children\b', 'sexual exploitation of children'),
        (r'\bchild sexual abuse material\b', 'child sexual abuse material'),
        (r'\bchild pornography\b', 'child pornography'),
        (r'\bchild porn\b', 'child porn'),
        (r'\bpossession of child pornography\b', 'possession of child pornography'),
        (r'\bdistribution of child pornography\b', 'distribution of child pornography'),
        (r'\bproduction of child pornography\b', 'production of child pornography'),
        (r'\btransmission of child pornography\b', 'transmission of child pornography'),
        (r'\bonline enticement\b', 'online enticement'),
        (r'\bsex trafficking\b', 'sex trafficking'),
        (r'\bsextortion\b', 'sextortion'),
        (r'\bpandering obscenity involving a minor\b', 'pandering obscenity involving a minor'),
        (r'\bpandering\b', 'pandering'),
        (r'\bobscenity involving a minor\b', 'obscenity involving a minor'),
        (r'\bobscene material\b', 'obscene material'),
        (r'\bsexual exploitation\b', 'sexual exploitation'),
        (r'\bchild molestation\b', 'child molestation'),
        (r'\bchild exploitation\b', 'child exploitation'),
    ]
)

# Sentence *duration* outcomes (distinct from pretrial jail location in ``jail``).
# Compound patterns run first (span-aware) so bare year/supervised fragments are not
# re-emitted from the same phrase (Fix B).
_SENTENCE_COMPOUND_RES: Tuple[re.Pattern, ...] = (
    re.compile(
        r'\b\d{1,3}\s*(?:years?|yrs?)\s+of\s+supervised\s+release\b',
        re.I,
    ),
    re.compile(r'\b\d{1,3}\s*(?:years?|yrs?)\s+probation\b', re.I),
)

_SENTENCE_DURATION_RES: Tuple[re.Pattern, ...] = (
    re.compile(r'\bsentenced\s+to\s+[^.\n]{0,80}?\blife\b', re.I),
    re.compile(r'\blife\s+(?:in\s+)?prison(?:ment)?\b', re.I),
    re.compile(r'\bmandatory\s+minimum(?:\s+sentence)?\b', re.I),
    re.compile(r'\b\d{1,3}(?:\.5|\s*\u00bd|\s+1/2)?\s+(?:years?|yrs?)\b', re.I),
    re.compile(r'\b\d{1,3}(?:\.5|\s*\u00bd|\s+1/2)?\s+months?\b', re.I),
    re.compile(
        r'\$\s*\d(?:[\d,]*\d)?(?:\.\d{1,2})?(?:\s*(?:billion|million|thousand)\b)?',
        re.I,
    ),
    re.compile(r'\bprobation\b', re.I),
    re.compile(r'\bsupervised\s+release\b', re.I),
)

_SENTENCING_CLAUSE_RE = re.compile(
    r'\bsentenced\s+to\b|'
    r'\bsentenced\b|'
    r'\bjailed\s+for\b|'
    r'\bimprisoned\s+for\b|'
    r'\bin\s+prison\b|'
    r'\bfederal\s+prison\b|'
    r'\bimprisonment\b|'
    r'\bsupervised\s+release\b|'
    r'\bprobation\b|'
    r'\bordered\s+today\s+to\s+serve\b|'
    r'\bto\s+be\s+followed\s+by\b|'
    r'\bmandatory\s+minimum\b|'
    r'\bmonths?\s+in\s+(?:federal\s+)?prison\b',
    re.I,
)

# Statutory exposure / charged-with language — not an imposed term (#24).
_SENTENCE_EXPOSURE_RE = re.compile(
    r'\bfaces\s+up\s+to\b|'
    r'\bcould\s+face\b|'
    r'\bpunishable\s+by\b|'
    r'\bmaximum\s+(?:of|sentence)\b|'
    r'\bcarries?\s+a\s+sentence\s+of\b|'
    r'\bcarry\s+a\s+sentence\s+of\b|'
    r'\bwill\s+face\s+a\s+(?:state\s+)?prison\s+term\b|'
    r'\bif\s+convicted\b',
    re.I,
)

_SENTENCE_IMPOSED_ANCHOR_RE = re.compile(
    r'\bsentenced\s+to\b|'
    r'\bwas\s+sentenced\b|'
    r'\bordered\s+(?:today\s+)?to\s+serve\b|'
    r'\breceived\s+a\s+(?:prison\s+)?sentence\s+of\b',
    re.I,
)

_SENTENCE_URL_JUNK_RE = re.compile(r'[#%]|%20|://|crime#', re.I)
_SENTENCE_AGE_AFTER_RE = re.compile(r'^\s*old\b', re.I)
_SENTENCE_ALL_BUT_BEFORE_RE = re.compile(r'\ball\s+but\s+$', re.I)
_SENTENCE_SUSPENDED_AFTER_RE = re.compile(
    r'^\W{0,3}(?:of\s+(?:the\s+|that\s+)?(?:sentence|term)\s+)?(?:is\s+|was\s+|were\s+)?suspended\b'
    r'(?!\s+(?:upon|after|to)\s+(?:(?:he|she|they)\s+)?(?:serv\w+|[\w-]+\s+years?\s+(?:in\s+prison|active)))',
    re.I,
)
_SENTENCE_SUSPENDED_BEFORE_RE = re.compile(
    r'\bsuspended\s+(?:sentence|jail\s+term|prison\s+term|term)\s+of\s+$',
    re.I,
)
_SENTENCE_LICENSE_SUSPENDED_BEFORE_RE = re.compile(
    r"\b(?:driver['\u2019]?s\s+)?licen[cs]e\b[^.\n]{0,30}\bsuspended\s+for\s+(?:a\s+(?:term|period)\s+of\s+)?$",
    re.I,
)


def _sentence_match_is_suspended_or_license(case_text: str, start: int, end: int) -> bool:
    """True when a duration is a suspended term (not 'all but X suspended') or license suspension."""
    before = case_text[max(0, start - 60) : start]
    after = case_text[end : min(len(case_text), end + 50)]
    if _SENTENCE_LICENSE_SUSPENDED_BEFORE_RE.search(before):
        return True
    if _SENTENCE_ALL_BUT_BEFORE_RE.search(before):
        return False
    if _SENTENCE_SUSPENDED_AFTER_RE.match(after):
        return True
    if _SENTENCE_SUSPENDED_BEFORE_RE.search(before):
        return True
    return False


def victim_age_span(case_demo: Any) -> Optional[Dict[str, int]]:
    """Lowest and highest victim age a case states: its span of ages widened by any single ages.

    The one rule for every reader of ``case_demographics`` (#19); content_sanitization applies
    the same rule to its key facts.
    """
    if not isinstance(case_demo, dict):
        return None
    span = case_demo.get('age_range') if isinstance(case_demo.get('age_range'), dict) else {}
    values = [a for a in (case_demo.get('ages') or []) if isinstance(a, int)]
    values += [span[k] for k in ('min', 'max') if isinstance(span.get(k), int)]
    return {'min': min(values), 'max': max(values)} if values else None


def _sentence_match_is_statutory_exposure(
    case_text: str, start: int, end: int, *, window: int = 140
) -> bool:
    """True when the duration sits in exposure language without an imposed-term anchor."""
    window_start = max(0, start - window)
    window_end = min(len(case_text), end + window)
    chunk = case_text[window_start:window_end]
    if not _SENTENCE_EXPOSURE_RE.search(chunk):
        return False
    if _SENTENCE_IMPOSED_ANCHOR_RE.search(chunk):
        return False
    return True


# A stage word only counts when it states what happened in this case (#58). These do not:
# a condition ("if convicted", "will be sentenced"), a class of people ("anyone convicted of"),
# a label ("convicted sex offender"), or an earlier case ("previously convicted").
_STATUS_NOT_YET_BEFORE = re.compile(
    r"\b(?i:if|unless|until|should|could|can|may|might|must|would|will|shall|to|scheduled|expected|due|not|never)"
    r"\s+(?:(?:(?i:he|she|they|it|is|are|was|were|be|been|being|ever|later|eventually|then|also)|[A-Z][\w'’\-]+)\s+){0,3}$"
)
_STATUS_CLASS_BEFORE = re.compile(
    r"\b(?:anyone|someone|persons?|people|those|individuals|offenders)\s+(?:who\s+(?:is|are|has\s+been|have\s+been)\s+)?$",
    re.IGNORECASE,
)
_STATUS_PRIOR_BEFORE = re.compile(
    r"\b(?:previously|formerly|once|twice|had\s+(?:also\s+)?been|had)\s+(?:been\s+)?$",
    re.IGNORECASE,
)
_STATUS_LABEL_AFTER = re.compile(
    r"^\s+(?:sex(?:ual)?\s+offenders?|felons?|child\s+(?:molesters?|sex\s+offenders?|predators?|rapists?)"
    r"|pedophiles?|paedophiles?|rapists?|murderers?|killers?|offenders?|criminals?|predators?)\b",
    re.IGNORECASE,
)
# "a registered sex offender who was convicted in 2016" is the earlier case; a verdict in
# this case ("convicted by a jury today") stays.
_STATUS_PRIOR_SENTENCE = re.compile(
    r"\bprior\s+(?:conviction|offen[cs]e|sentence|record)s?\b|\bprevious(?:ly)?\b|\bcriminal\s+(?:history|record)\b",
    re.IGNORECASE,
)
_STATUS_PRIOR_RELATIVE_BEFORE = re.compile(
    r"\b(?:who\s+(?:was|has\s+been|had\s+been)|having\s+been)\s+(?:also\s+)?$"
)
# A year beside the verb ("In 2009, he was convicted", "was convicted in 2016") is the earlier
# case when it is at least two years before the release.
_STATUS_YEAR_BEFORE = re.compile(r"\b((?:19|20)\d\d),[^.]{0,60}?\bwas\s+(?:also\s+|then\s+)?$")
_STATUS_YEAR_AFTER = re.compile(r"^\s+in\s+((?:19|20)\d\d)\b")
_PUBLICATION_YEAR_RE = re.compile(r"\bPublication date:\s*((?:19|20)\d\d)\b")
_STATUS_VERDICT_SENTENCE = re.compile(
    r"\bjur(?:y|ors)\b|\btrial\b|\bverdict\b|\bfound\s+guilty\b|\btoday\b|\byesterday\b|\bthis\s+week\b",
    re.IGNORECASE,
)
# Text after the presumption-of-innocence paragraph is the next release's headline in a
# multi-release PDF ("… proven guilty in a court of law.\n\n[Name] Pleads Guilty to …").
_STATUS_AFTER_PRESUMPTION = re.compile(r"\bpresumed\s+innocent\b[^\n]*(?:\n[^\n]+)?\n\s*\n[^\n]*(?:\n[^\n]+)?$", re.IGNORECASE)
# "when he returned to be sentenced on Tuesday" reports the hearing.
_STATUS_HEARING_BEFORE = re.compile(r"\b(?:returned|appeared(?:\s+\w+){0,4})\s+to\s+be\s+$", re.IGNORECASE)


def _status_mention_is_outcome(case_text: str, start: int, end: int, status: str) -> bool:
    """True when a pleaded / convicted / sentenced mention reports this case's own outcome."""
    line_start = max(case_text.rfind(".", 0, start), case_text.rfind("\n\n", 0, start), start - 160) + 1
    before = re.sub(r"\s+", " ", case_text[line_start:start])
    if _STATUS_CLASS_BEFORE.search(before):
        return False
    if _STATUS_NOT_YET_BEFORE.search(before) and not _STATUS_HEARING_BEFORE.search(before):
        return False
    after = case_text[end : end + 40]
    published = _PUBLICATION_YEAR_RE.search(case_text)
    if status == "pleaded_guilty":
        # "had previously pleaded guilty" in a sentencing release is this case's plea. A plea
        # dated two or more years before the release ("pleaded no contest in 2022") is not.
        year = _STATUS_YEAR_AFTER.match(after)
        if published and year and int(year.group(1)) <= int(published.group(1)) - 2:
            return False
        return not _STATUS_AFTER_PRESUMPTION.search(case_text[max(0, start - 400) : start])
    if _STATUS_PRIOR_BEFORE.search(before):
        return False
    if status != "convicted":
        return True
    if _STATUS_LABEL_AFTER.match(after):
        return False
    stop = case_text.find(".", end)
    sentence = before + case_text[start : stop if 0 <= stop - end < 240 else end + 240]
    if _STATUS_VERDICT_SENTENCE.search(sentence):
        return True
    if _STATUS_PRIOR_SENTENCE.search(sentence) or _STATUS_PRIOR_RELATIVE_BEFORE.search(before):
        return False
    year = _STATUS_YEAR_BEFORE.search(before) or _STATUS_YEAR_AFTER.match(after)
    if published and year and int(year.group(1)) <= int(published.group(1)) - 2:
        return False
    return True


def _extract_prosecution_status(case_text: str) -> Optional[str]:
    """Return the highest-precedence prosecution stage the text reports as having happened."""
    best_rank = 0
    best_status: Optional[str] = None
    for rank, pattern, status in _PROSECUTION_STATUS_PRECEDENCE:
        if rank <= best_rank:
            continue
        for match in re.finditer(pattern, case_text, re.IGNORECASE):
            if rank >= 5 and not _status_mention_is_outcome(case_text, match.start(), match.end(), status):
                continue
            best_rank = rank
            best_status = status
            break
    return best_status


def cut_charges_at_people(charges: List[Dict[str, Any]], person_names: List[str]) -> List[Dict[str, Any]]:
    """A charge ends where a person of the release is named ("possession of X [name] of [town]")."""
    names, surnames = set(), set()
    for name in person_names:
        words = re.sub(r"\s+", " ", name).strip().split(" ")
        if len(words) < 2 or _OFFENSE_WORD_RE.search(name):
            continue
        names.add(" ".join(words))
        if len(words[-1]) > 3:
            surnames.add(words[-1])
    if not names:
        return charges
    any_of = lambda values: "|".join(re.escape(v) for v in sorted(values, key=len, reverse=True)) or r"(?!)"
    at_name = re.compile(
        rf"(?:^|\s+)(?:(?:and|by|against|of|to|that|for)\s+)?(?:{any_of(names)})\b.*$"
        rf"|(?:\s+(?:and|by|against|that|which)\s+|^(?:charge\s+)?)(?:{any_of(surnames)})(?:\s+(?:with|allegedly)\b.*)?$"
    )
    out = [{**c, "charge": _trim_charge_tail(at_name.sub("", c["charge"]))} for c in charges]
    return [c for c in out if not _is_junk_prosecution_charge(c["charge"])]


def _extract_prosecution_charges(case_text: str) -> List[Dict[str, Any]]:
    charges: List[Dict[str, Any]] = []
    seen: set = set()

    def _add(count: int, charge: str) -> None:
        charge = _trim_charge_tail(_normalize_prosecution_charge_text(charge))
        if _is_junk_prosecution_charge(charge) or _NOT_A_CHARGE_RE.match(charge):
            return
        key = (count, charge.lower())
        if key in seen:
            return
        seen.add(key)
        charges.append({'count': count, 'charge': charge})

    for match in _CHARGE_COUNT_RE.finditer(case_text):
        word = match.group(1).lower()
        try:
            number = _COUNT_NUMBER_WORDS.get(word) or int(word)
            if match.group("of") or _OFFENSE_WORD_RE.search(match.group("charge")):
                _add(number, match.group("charge"))
        except (ValueError, IndexError):
            continue

    bare_text = _text_without_program_boilerplate(case_text)
    for pattern, label in _BARE_CHARGE_PHRASES:
        if pattern.search(bare_text):
            # A charge already counted with its number is not a second count of 1.
            if any(c["charge"].lower() == label.lower() for c in charges):
                continue
            _add(1, label)

    # A shorter phrase inside a longer one is the same charge, not a second count.
    return [
        c for c in charges
        if not any(
            (c["charge"].lower() != other["charge"].lower() and c["charge"].lower() in other["charge"].lower())
            or (c["count"] == 1 and c["charge"].lower() == other["charge"].lower() and other["count"] > 1)
            for other in charges
        )
    ]


def _sentence_span_overlaps_covered(
    start: int, end: int, covered: List[Tuple[int, int]]
) -> bool:
    return any(start < ce and end > cs for cs, ce in covered)


def _sentence_match_in_sentencing_clause(
    case_text: str, start: int, end: int, *, window: int = 140
) -> bool:
    """True when the match sits near explicit sentencing / prison language."""
    window_start = max(0, start - window)
    window_end = min(len(case_text), end + window)
    return bool(_SENTENCING_CLAUSE_RE.search(case_text[window_start:window_end]))


def _sentence_duration_requires_anchor(phrase: str) -> bool:
    """Bare year/month/probation/supervised tokens need sentencing context."""
    lower = phrase.lower()
    if '$' in phrase or 'life' in lower or 'mandatory' in lower:
        return False
    if re.search(r'\d\s+years?\s+of\s+supervised\s+release', phrase, re.I):
        return False
    if re.search(r'\d\s+years?\s+probation', phrase, re.I):
        return False
    if re.search(r'\b\d{1,3}\s+(?:years?|yrs?|months?)\b', phrase, re.I):
        return True
    if lower in ('probation', 'supervised release'):
        return True
    return False


def _sentence_match_is_url_junk(case_text: str, start: int, end: int) -> bool:
    window_start = max(0, start - 40)
    window_end = min(len(case_text), end + 40)
    return bool(_SENTENCE_URL_JUNK_RE.search(case_text[window_start:window_end]))


def _parse_sentence_months(phrase: str) -> Optional[int]:
    m = re.search(r'(\d{1,3})\s*months?', phrase, re.I)
    return int(m.group(1)) if m else None


def _parse_sentence_years(phrase: str) -> Optional[int]:
    """Custodial year count only — not supervised-release or probation compounds."""
    lower = phrase.lower()
    if (
        'supervised' in lower
        or 'probation' in lower
        or '$' in phrase
        or 'life' in lower
        or 'mandatory' in lower
    ):
        return None
    m = re.search(r'(\d{1,3})\s*(?:years?|yrs?)', phrase, re.I)
    return int(m.group(1)) if m else None


def _dedupe_sentence_same_duration_units(
    entries: List[Tuple[str, int, int]],
    case_text: str,
) -> List[str]:
    """
    Fix A: drop redundant years when the same duration appears as months (|M − 12·Y| ≤ 1).
    Always keep the months figure (court-precise). When several year matches equate to
    the same months value, drop years that are not in a sentencing clause before others.
    """
    to_drop: set = set()
    months_entries = [
        (i, _parse_sentence_months(p))
        for i, (p, _s, _e) in enumerate(entries)
        if _parse_sentence_months(p) is not None
    ]
    years_entries = [
        (i, _parse_sentence_years(p), s, e)
        for i, (p, s, e) in enumerate(entries)
        if _parse_sentence_years(p) is not None
    ]

    for _mi, m_val in months_entries:
        if m_val is None:
            continue
        matching_year_idxs = [
            (yi, y_val, ys, ye)
            for yi, y_val, ys, ye in years_entries
            if y_val is not None and abs(m_val - y_val * 12) <= 1
        ]
        if not matching_year_idxs:
            continue
        # Prefer dropping headline-only years before years in sentencing clauses.
        matching_year_idxs.sort(
            key=lambda t: (
                0 if _sentence_match_in_sentencing_clause(case_text, t[2], t[3]) else 1,
                t[2],
            )
        )
        for yi, _y_val, _ys, _ye in matching_year_idxs:
            to_drop.add(yi)

    seen: set = set()
    result: List[str] = []
    for i, (phrase, _start, _end) in enumerate(entries):
        if i in to_drop:
            continue
        key = phrase.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(phrase)
    return result


def _extract_sentence_durations(case_text: str) -> List[str]:
    """Extract sentence outcome phrases (years, life, probation, fines) — not jail names."""
    covered: List[Tuple[int, int]] = []
    entries: List[Tuple[str, int, int]] = []

    def _add_match(match: re.Match[str]) -> None:
        start, end = match.start(), match.end()
        if _sentence_span_overlaps_covered(start, end, covered):
            return
        raw = match.group(0)
        if _sentence_match_is_url_junk(case_text, start, end):
            return
        if re.search(r'\d\s+years?', raw, re.I) and _SENTENCE_AGE_AFTER_RE.match(
            case_text[end : end + 12]
        ):
            return
        phrase = _normalize_prosecution_charge_text(raw)
        if _sentence_match_is_statutory_exposure(case_text, start, end):
            return
        if _sentence_match_is_suspended_or_license(case_text, start, end):
            return
        if _sentence_duration_requires_anchor(phrase) and not _sentence_match_in_sentencing_clause(
            case_text, start, end
        ):
            return
        entries.append((phrase, start, end))
        covered.append((start, end))

    for pattern in _SENTENCE_COMPOUND_RES:
        for match in pattern.finditer(case_text):
            _add_match(match)

    for pattern in _SENTENCE_DURATION_RES:
        for match in pattern.finditer(case_text):
            _add_match(match)

    has_compound_supervised = any(
        re.search(r'\d\s+years?\s+of\s+supervised\s+release', phrase, re.I)
        for phrase, _start, _end in entries
    )
    if has_compound_supervised:
        entries = [
            item for item in entries if item[0].lower() != 'supervised release'
        ]

    entries.sort(key=lambda item: item[1])
    return _dedupe_sentence_same_duration_units(entries, case_text)


def extract_prosecution_outcome(case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract prosecution outcome: charges, terminal booking status, pretrial jail, sentences.

    ``jail`` = detention facility (e.g. "Maricopa County Jail", non-bondable).
    ``sentences`` = list of duration/outcome phrases ("15 years", "life", "probation").
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return None

    outcome: Dict[str, Any] = {
        'charges': _extract_prosecution_charges(case_text),
        'booking_status': _extract_prosecution_status(case_text),
        'jail': None,
        'sentences': _extract_sentence_durations(case_text),
    }

    jail_match = re.search(
        r'([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+County\s+Jail)',
        case_text,
    )
    if jail_match:
        outcome['jail'] = _normalize_prosecution_charge_text(jail_match.group(1))

    if re.search(r'non-bondable', case_text, re.IGNORECASE):
        outcome['jail'] = (outcome['jail'] or '') + ' (non-bondable)'

    if outcome['charges'] or outcome['booking_status'] or outcome['jail'] or outcome['sentences']:
        return outcome
    return None


def extract_severity(case: Dict[str, Any]) -> List[str]:
    """
    Extract severity indicators.
    Patterns: "infant", "very young", "under X" (where X < 12 merged to "under_12"), 
    "physical_abuse", "rape"
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return []
    
    severity_indicators = []
    
    # Age-based severity
    if re.search(r'\binfants?\b', case_text, re.IGNORECASE):
        severity_indicators.append('infant')
    if re.search(r'very\s+young', case_text, re.IGNORECASE):
        severity_indicators.append('very_young')
    
    # Extract "under X" patterns - only keep "under_12" (12 and younger only)
    # Remove all other "under_X" indicators (under_13, under_14, under_15, under_16, under_17, under_18, under_40, under_311, etc.)
    under_pattern = r'under\s+(\d+)'
    under_matches = re.finditer(under_pattern, case_text, re.IGNORECASE)
    has_under_12 = False
    for match in under_matches:
        try:
            age = int(match.group(1))
            if age <= 12:
                # Only keep ages 12 and younger as "under_12"
                has_under_12 = True
            # Don't add any other "under_X" indicators - they are removed
        except (ValueError, IndexError):
            continue
    
    # Extract "X year old" / "X-year-old" / "X years old" patterns (digits or words) - check if age < 12
    word_ages = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    }
    age_pattern = r'\b(?<!ty[\s-])(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven)[\s-]+years?[\s-]+old'
    age_matches = re.finditer(age_pattern, case_text, re.IGNORECASE)
    for match in age_matches:
        try:
            raw = match.group(1).lower()
            age = word_ages[raw] if raw in word_ages else int(raw)
            if age < 12:
                has_under_12 = True
        except (ValueError, IndexError):
            continue
    
    # Extract "age X" or "aged X" patterns - check if age < 12
    age_context_pattern = r'\b(age|aged)\s+(\d+)'
    age_context_matches = re.finditer(age_context_pattern, case_text, re.IGNORECASE)
    for match in age_context_matches:
        try:
            age = int(match.group(2))
            if age < 12:
                has_under_12 = True
        except (ValueError, IndexError):
            continue
    
    if has_under_12:
        severity_indicators.append('under_12')
    
    # Sexual abuse indicators - severe sexual violence (includes rape, assault, etc.)
    if re.search(r'\b(rape|raped|raping|sexual\s+assault|sexually\s+assaulted|sexual\s+abuse|sexually\s+abused|molest|molested|molesting)\b', case_text, re.IGNORECASE):
        severity_indicators.append('sexual_abuse')
    
    return sorted(set(severity_indicators))  # no duplicates, same order every run


def extract_topics(case: Dict[str, Any]) -> List[str]:
    """
    Extract case topics/themes using pattern-based matching.
    Topics: production, possession, distribution, trafficking, international, multi_state, hands_on,
    online_only, family, stranger, csam, ai_csam (AI-generated / synthetic CSAM product),
    sextortion (regex only), project_safe_childhood (Project Safe Childhood initiative)

    Production requires phrase-level cues (e.g. "production of", "minor production", "created … videos",
    "produced child …"); bare "created"/"produced" alone do not tag production.

    Note: physical_abuse is extracted as a severity indicator, not a topic, to avoid redundancy with hands_on.
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return []
    
    topics = []
    
    # Production vs possession (see _PRODUCTION_TOPIC_RE)
    if _PRODUCTION_TOPIC_RE.search(case_text):
        topics.append('production')
    if _possession_topic_matches(case_text):
        topics.append('possession')
    if _DISTRIBUTION_TOPIC_RE.search(case_text):
        topics.append('distribution')
    if should_tag_trafficking(case_text):
        topics.append('trafficking')
    
    # International cooperation
    if re.search(r'\b(Australia|Philippines|Japan|India|Thailand|international|overseas)\b', case_text, re.IGNORECASE):
        topics.append('international')
    
    # Multi-state. A city is not a state, and "Washington, D.C." is one place however
    # often it is named. A DOJ dateline "WASHINGTON —" or "WASHINGTON, D.C. —" is the
    # release city, not a second state.
    state_text = re.sub(r'(?m)^\s*WASHINGTON(?:,?\s+D\.?C\.?)?\s*[—–\-]', ' ', case_text)
    dc_hits = 1 if re.search(r'\bWashington,?\s+D\.?C\.?\b', state_text, re.IGNORECASE) else 0
    state_text = re.sub(r'\bWashington,?\s+D\.?C\.?\b', ' ', state_text, flags=re.IGNORECASE)
    states = ['Colorado', 'Texas', 'California', 'Arizona', 'Florida', 'New York', 'Ohio', 'Pennsylvania', 'Virginia', 'Washington', 'Oregon', 'Maryland', 'Massachusetts', 'New Jersey', 'New Mexico', 'New Hampshire', 'Rhode Island', 'Connecticut', 'Delaware', 'Maine', 'Michigan', 'Minnesota', 'Missouri', 'Nebraska', 'Nevada', 'North Carolina', 'North Dakota', 'South Carolina', 'South Dakota', 'Tennessee', 'Utah', 'Vermont', 'Wisconsin', 'Wyoming']
    state_count = dc_hits + sum(1 for state in states if re.search(r'\b' + re.escape(state) + r'\b', state_text, re.IGNORECASE))
    if state_count > 1:
        topics.append('multi_state')
    
    # Hands-on vs online-only
    # Check for sexual abuse first (excludes from online_only)
    has_sexual_abuse = re.search(r'\b(rape|raped|raping|sexual\s+assault|sexually\s+assaulted|sexual\s+abuse|sexually\s+abused|molest|molested|molesting)\b', case_text, re.IGNORECASE)
    
    if re.search(
        r'\b(rape|raped|raping|molest\w*|hands?\s+on|sexually\s+abused|sexually\s+assaulted)\b',
        case_text,
        re.IGNORECASE,
    ):
        topics.append('hands_on')
    elif re.search(r'\b(online|chat|trading\s+images?)\b', case_text, re.IGNORECASE) and 'hands_on' not in topics and not has_sexual_abuse:
        topics.append('online_only')
    
    # Family vs stranger
    if re.search(r'\b(father|mother|parent|brother|sister|uncle|aunt|cousin|biological)\b', case_text, re.IGNORECASE):
        topics.append('family')
    elif re.search(r'\bstranger\b', case_text, re.IGNORECASE):
        topics.append('stranger')
    
    # CSAM material indicators (internal topic key: csam)
    if _CSAM_TOPIC_RE.search(case_text):
        topics.append('csam')

    # AI-CSAM offense product (tool is Gen AI in platforms_used)
    if _AI_CSAM_TOPIC_RE.search(case_text):
        topics.append('ai_csam')

    if SEXTORTION_TOPIC_RE.search(case_text):
        topics.append('sextortion')

    if _PROJECT_SAFE_CHILDHOOD_TOPIC_RE.search(case_text):
        topics.append('project_safe_childhood')

    return sorted(set(topics))  # no duplicates, same order every run


def extract_severity_phrases(case: Dict[str, Any]) -> List[str]:
    """
    Extract key severity phrases from case text that indicate high severity.
    These are non-traditional indicators that show escalation, ongoing abuse, or dangerous behavior.
    
    Phrases: "dangerous", "stated", "told", "continue", "attacked", "out of control", "attracted"
    
    Args:
        case: Case dictionary with 'case_text'
        
    Returns:
        List of severity phrases found in the case text
    """
    case_text = case.get('case_text', '')
    if not case_text:
        return []
    
    severity_phrases = []
    case_text_lower = case_text.lower()
    
    # Key severity phrases with context awareness
    phrase_patterns = {
        'dangerous': r'\bdangerous\b',
        'stated': r'\b(stated|states|stating)\b',  # Victim statements/disclosures
        'told': r'\b(told|tells|telling)\b',  # Victim disclosures
        'continue': r'\b(continued)\b',  # Ongoing abuse
        'attacked': r'\b(attacked|attack|attacking)\b',  # Physical violence
        'out_of_control': r'\bout\s+of\s+control\b',  # Escalation indicator
        'attracted': r'\b(attracted|attracting|attracts)\b',  # e.g. sexual interest / grooming-adjacent language
    }
    
    for phrase_key, pattern in phrase_patterns.items():
        if re.search(pattern, case_text_lower, re.IGNORECASE):
            severity_phrases.append(phrase_key)
    
    return sorted(set(severity_phrases))  # no duplicates, same order every run



