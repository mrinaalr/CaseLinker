# Stored fields

One row per field of a stored case: what it means, which values it has, and what an empty value stands for.

- [Case and source](#case-and-source) · [The accused](#the-accused) · [Victims](#victims) · [The offense](#the-offense) · [Platforms and technology](#platforms-and-technology) · [The investigation](#the-investigation) · [Court outcome](#court-outcome) · [Places](#places)
- [Court cases](#court-cases) · [Internal fields](#internal-fields) · [Pairs that look alike](#pairs-that-look-alike)

**Empty never means no.** A field holds what the report says. When it is missing, `null`, `[]` or `false`, the report did not say it, or CaseLinker did not read it. The column "When empty" gives the form each field uses.

**Where a field is.** Fields marked ▪ are columns of the table `cases`. All others are keys of the JSON column `extracted_features`. Reading a case through [`storage.py`](../src/storage/storage.py), the API or the MCP tools gives both as one record.

## Case and source

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `id` | Permanent id of the case ▪ | text: source, year, number | `nj_ag_2017_001` | never | [`case_fingerprint.py`](../src/processing/case_fingerprint.py) |
| `source` | Who published the report ▪ | text, one of the sources in [`sources.toml`](sources.toml) | `NJ AG` | never | [`batching.py`](../src/processing/batching.py) |
| `source_url` | Address of the report ▪ | text | `https://www.justice.gov/…` | `null` | [`source_url_gate.py`](../src/processing/source_url_gate.py) |
| `date_range` | When the report was published, not when the offense happened | `start` and `end`, as `YYYY-MM-DD` | `{"start": "2024-03-04", "end": "2024-03-04"}` | `null`. With a `start` ending in `-01` and no `end`, only the month or the year is known | `_apply_resolved_dates` in [`merge_processing.py`](../src/processing/merge_processing.py) |
| `date_start` | `start` of `date_range` ▪ | text | `2024-03-04` | `null` | `store_case` in [`case_storage_base.py`](../src/storage/case_storage_base.py) |
| `date_end` | `end` of `date_range` ▪ | text | `2024-03-04` | `null`: the day is not known | `store_case` |

## The accused

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `perpetrator_age` | Ages of the accused, each age once. Two people of the same age give one entry | list of numbers | `[34, 52]` | `null` | `resolve_age` in [`resolution.py`](../src/processing/field_assertions/resolution.py) |
| `perpetrator_gender` | Gender of the accused, only when it stands right beside their age ("34-year-old man") | `male` or `female` | `male` | missing | `extract_perpetrator_gender` in [`gender_extraction.py`](../src/processing/gender_extraction.py) |
| `perpetrator_registered_sex_offender` | The report calls the accused a registered offender | `true` or `false` | `true` | `false` | `extract_perpetrator_demographics` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `previous_conviction` | Short form of an earlier record, for the whole report | `has_prior_conviction`, `is_registered`, `age_at_first_offense` | `{"has_prior_conviction": true, "is_registered": false, "age_at_first_offense": null}` | `null` | `extract_previous_conviction` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `prior_history` | The same subject per person, with the places in the text | `records`, each with `person` (`p1`, `p2` …, `unmatched`, or `null` when the sentence names nobody), `age`, `kinds` (`prior_conviction`, `registered_offender`, `on_supervision`), `count`, `years`, `sex_offense`, `spans`; and the totals `has_prior_conviction`, `registered`, `on_supervision` | one record with `"kinds": ["prior_conviction"], "years": [2011]` | missing | `resolve_prior_history` in [`resolution.py`](../src/processing/field_assertions/resolution.py) |
| `multi_defendant_operation` | One report about more than three accused people | `true` or `false` | `true` | `false` | `classify_perpetrator_age_context` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `perpetrator_admissions` | What the accused admitted, as the report puts it | list: `quote`, `quote_type` (`direct`, `paraphrase`), `frame` (the wording that led to it), `themes`, `confidence` (`high`, `medium`), `context` | `"frame": "admitted_to"` | `[]` | `extract_perpetrator_admissions` in [`perpetrator_admissions.py`](../src/processing/pattern/perpetrator_admissions.py) |
| `perpetrator_admission_themes` | Themes of those admissions, each once | list of labels, such as `harm_conduct`, `tech_use`, `minimization`, `recidivism_escalation` | `["tech_use"]` | `[]` | `perpetrator_admission_themes`, same file |

## Victims

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `victim_count` | Number of victims the report gives ▪ | number | `12` | `null`. Most reports give none, so it is not "one victim" | `extract_victim_count` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `case_demographics` | Age and gender of the victims. Ages of undercover personas and ages from a law are left out | `ages` (list), `age_range` (`min`, `max`), `victim_gender` (`male`, `female`) | `{"ages": [13], "victim_gender": "female"}` | missing. Inside it, `"ages": []` means that only a range or a gender is known | `_apply_resolved_ages` in [`merge_processing.py`](../src/processing/merge_processing.py) |
| `relationship_to_victim` | Who the accused is to the victim ▪ | a role such as `teacher`, `coach`, `father`, `mother`, `parent`, `uncle`, or `stranger` | `coach` | `unknown` | `extract_relationship` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |

## The offense

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `case_topics` | Subjects whose wording is in the report ▪ | list of `possession`, `distribution`, `production`, `csam`, `ai_csam`, `sextortion`, `trafficking`, `hands_on`, `online_only`, `family`, `stranger`, `multi_state`, `international`, `project_safe_childhood` | `["csam", "possession"]` | `[]` | `extract_topics` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) and `_merge_semantic_concepts` in [`merge_processing.py`](../src/processing/merge_processing.py) |
| `severity_indicators` | Signals used to compare and sort cases ▪ | list of labels, such as `infant`, `very_young`, `under_12`, `grooming`, `multiple_perpetrators` | `["under_12"]` | `[]` | `extract_severity`, `assign_comparison_values` and `_merge_semantic_concepts`, same files |
| `severity_phrases` | Which of seven words are in the report. A word, not a rating: `stated` is in nearly half of all reports | list of `attacked`, `attracted`, `continue`, `dangerous`, `out_of_control`, `stated`, `told` | `["stated"]` | `[]` | `extract_severity_phrases` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `evidence_volume` | How much material the report names, the first number of each kind | `images`, `videos`, `messages` (numbers), `storage_size` (text) | `{"images": 600, "videos": 12, "storage_size": null, "messages": null}` | `null`. Inside it, `null` for a kind the report gives no number for | `extract_evidence_volume`, same file |

## Platforms and technology

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `platforms_used` | Apps and services the report names, and the general words `online`, `chat` and `social media` ▪ | list in alphabetical order, so the order says nothing | `["Kik", "Snapchat"]` | `[]` | `extract_platforms` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `platform_events` | The same apps in the order the report first names them. General words, `Gen AI` and `Webcam platform` have no entry | list: `platform`, `order`, `start`, `end` (places in the text), `role` (`contact`, `distribution`, `storage`, `detection` or `null`) | `{"platform": "Dropbox", "order": 1, "start": 43, "end": 50, "role": "detection"}` | `[]` | `analyze_platform_pathway` in [`platform_pathways.py`](../src/processing/pattern/platform_pathways.py) |
| `platform_transitions` | A move from one app to another that the report states in words | list: `from`, `to`, `basis`, `pattern`, `start`, `end` | `{"from": "Instagram", "to": "Snapchat", "basis": "stated"}` | `[]`. Two apps in one report are not a move | same |
| `anonymization_network` | Ways to hide that the report names | list of `Tor`, `I2P`, `dark web`, `cryptocurrency` | `["dark web"]` | missing | `extract_technology_signals` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `p2p_clients` | File-sharing programs, or `peer-to-peer` when the report names no program | list of `BitTorrent`, `Gigatribe`, `Kazaa`, `LimeWire`, `peer-to-peer` | `["LimeWire"]` | missing | same |
| `offense_technology` | The report says the offense was done "over the internet" | list of `internet` | `["internet"]` | missing | same |
| `investigation_technology` | Detection tools the report names. Also filled when a report only tells readers how to reach the CyberTipline | list of `CyberTipline`, `PhotoDNA`, `CSAI Match`, `hash matching` | `["CyberTipline"]` | missing | same |

## The investigation

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `investigation_types` | Every way the case was investigated or began | list of `cybertip`, `undercover`, `proactive`, `reactive`, `online`, `unknown` | `["cybertip", "undercover"]` | `[]`: no investigation is mentioned. `unknown`: one is mentioned, but not its kind. It can stand beside `cybertip` | `extract_investigation_info` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `investigation_type` | One of them, the first in the order `undercover`, `proactive`, `reactive`, `online`, `cybertip`, `unknown` | text | `undercover` | `null` | `_primary_investigation_type`, same file |
| `cybertip_reporter` | Who sent the CyberTip | `kind` (`esp` for a company, `public`, `unstated`), `esps` (names), `category` (such as `social_media`, when no name is given) | `{"kind": "esp", "esps": ["Dropbox"], "category": null}` | missing: no CyberTip in this case. `"kind": "unstated"`: a CyberTip, sender not named | `resolve_cybertip_reporter` in [`resolution.py`](../src/processing/field_assertions/resolution.py) |
| `reported_by` | The parent or other relative who went to the police, as a role and never a name | list of `mother`, `father`, `parent`, `stepparent`, `grandparent`, `guardian`, `sibling`, `relative` (an aunt, a cousin, or a family member; the report may not say whose family), `parent_of_friend`, `relative_of_accused` (such as a wife or a brother) | `["mother"]` | missing: the report does not say that a relative reported it | `resolve_reported_by`, same file |
| `investigative_steps` | Steps the report states | `search_warrant`, `device_seizure`, `forensic_exam` (`true` or `false`), `devices` (list) | `{"search_warrant": true, "device_seizure": true, "forensic_exam": false, "devices": ["laptop"]}` | missing | `resolve_investigative_steps`, same file |
| `agencies_involved` | Agencies the report names. Left out is one that only pays for a program or only republished the report, such as the U.S. Department of Justice behind a task force | list of names | `["FBI", "NCMEC"]` | `[]` | `_merge_organizations` in [`merge_processing.py`](../src/processing/merge_processing.py) |
| `organizations` | Agencies found by name recognition alone, before that check. Companies and schools are not in it | list of names | `["FBI"]` | missing or `[]` | same |
| `pathway_agencies_federal` | The federal ones among `agencies_involved` | list of names | `["FBI"]` | missing or `[]` | `pathway_bucket_for_label` in [`agency_context_gate.py`](../src/processing/agency_context_gate.py) |
| `pathway_agencies_state_local` | The state and local ones, before near-identical names are merged. An agency CaseLinker cannot place is listed here too | list of names | `["Kentucky State Police"]` | missing or `[]` | same |
| `agency_grounds` | The official entry behind each agency name | list, one per name: `mention`, `status` (`grounded`, `ungrounded`, `ambiguous`, `out_of_scope`, `out_of_registry`), `reason`, `agency_name`, `agency_kind`, `code` (federal), `ori` (FBI register number), `state_hint`, `slug` | `{"mention": "FBI", "status": "grounded", "agency_name": "Federal Bureau of Investigation"}` | missing | `ground_case_agencies` in [`agency_grounding.py`](../src/processing/agency_grounding.py) |

## Court outcome

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `prosecution_outcome` | How far the case had come when the report was published | `charges` (list of `count` and `charge`), `booking_status` (the furthest of `arrested`, `booked`, `charged`, `indicted`, `pleaded_guilty`, `convicted`, `sentenced`), `jail`, `sentences` (list: prison terms, supervised release, probation, fines) | `{"charges": [{"count": 1, "charge": "enticement of a minor"}], "booking_status": "sentenced", "jail": null, "sentences": ["204 months", "10 years supervised release"]}` | `null`. `"booking_status": null`: no stage is stated | `extract_prosecution_outcome` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py), sentences from `resolve_sentence` in [`resolution.py`](../src/processing/field_assertions/resolution.py) |
| `supervised_release` | Supervised release the court imposed | `terms` (list), `life` (`true` for a lifetime term) | `{"terms": ["10 years"], "life": false}` | missing | `resolve_supervised_release`, same file |
| `legal_context` | Laws, courts and operations the report names | `statutes`, `federal_districts`, `operations` (lists) | `{"statutes": ["18 U.S.C. § 2252A"], "federal_districts": ["Southern District of Ohio"], "operations": []}` | missing | `resolve_legal_context`, same file |

## Places

| Field | Meaning | Type and values | Example | When empty | Filled by |
|---|---|---|---|---|---|
| `locations` | Places the report names. It does not say what happened there | list of names | `["Columbus", "Ohio"]` | missing | `_merge_locations` in [`merge_processing.py`](../src/processing/merge_processing.py) |
| `location_grounds` | The U.S. Census entry behind each place | list, one per place: `mention`, `status` (`grounded`, `ungrounded`, `ambiguous`, `international`), `reason`, `entity_name`, `entity_kind` (`place`, `county`, `state`, `country`), `fips`, `geoid`, `state_hint`, `slug` | `{"mention": "Ohio", "status": "grounded", "fips": "39"}` | missing. `"status": "ambiguous"`: several places share the name | `ground_case_locations` in [`location_grounding.py`](../src/processing/location_grounding.py) |

## Court cases

A court case is read from filings and stored in `document_cases`. It has eleven of the fields above and five of its own, all filled by `settle` in [`case.py`](../src/processing/court/case.py). A field the filings say nothing about is `null` or `[]`, not missing.

- With the same meaning: `platforms_used`, `case_demographics`, `investigation_types`, `cybertip_reporter`, `investigative_steps`, `agencies_involved`, `legal_context`, `prosecution_outcome`.
- `date_range` runs from the first to the last filing.
- `case_topics` come from the laws charged, not from wording.
- `victim_count` counts the labels the filings use for victims, such as "Minor Victim 2".
- `severity_indicators` exists and is always `[]`.

| Field | Meaning | Type and values | Example | When empty |
|---|---|---|---|---|
| `document_kind` | Kind of document the case was read from ▪ | `pacer` | `pacer` | never |
| `conduct` | What the filings say the accused did ▪ | list of `asked_for_images`, `demanded_money`, `paid_or_gave_gifts`, `pretended_to_be_someone_else`, `threat_to_expose`, `traveled_to_meet` | `["asked_for_images"]` | `[]` |
| `offense_dates` | When the offense happened | `start` and `end`, as `YYYY-MM-DD` or `YYYY-MM` | `{"start": "2019-01", "end": "2019-06"}` | `null` |
| `wording` | What the filings call the material, and how often | term, with `filings` and `mentions` | `{"csam": {"filings": 1, "mentions": 4}}` | `{}` |
| `extraction_version` | Internal: version of the reader | text | | never |

## Internal fields

These help the program. They say nothing about the case, so leave them out of research.

| Field | Why it is there | Filled by |
|---|---|---|
| `raw_data` | What was read in, with the full text of the report. The only place where names of people are kept ▪ | [`batching.py`](../src/processing/batching.py) |
| `case_text` | The text while a case is processed. Stored only inside `raw_data` | [`batching.py`](../src/processing/batching.py) |
| `assertions`, `resolutions` | Every value each method found, and how they were settled. Stored in tables of their own, `field_assertions` and `field_resolutions` | [`assertions.py`](../src/processing/field_assertions/assertions.py), [`resolution.py`](../src/processing/field_assertions/resolution.py) |
| `extracted_features` | The JSON column that holds the fields of this guide without ▪ | `slim_extracted_features_for_storage` in [`case_storage_utils.py`](../src/storage/case_storage_utils.py) |
| `comparison_values` | Copies of other fields in the form the similarity score needs | `assign_comparison_values` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `ml_features` | Raw names found by Stanza, sentence scores, and the log of the age and agency checks | [`merge_processing.py`](../src/processing/merge_processing.py), [`semantic_concepts.py`](../src/processing/ml/semantic_concepts.py) |
| `person_spans` | Where people are named in the text, so that every public page can mask them | `person_spans` in [`people_mask.py`](../src/processing/field_assertions/people_mask.py) |
| `press_digest_pollution` | `true` when a page is a list of many separate cases, so its ages do not belong to one case | `classify_perpetrator_age_context` in [`pattern_processing.py`](../src/processing/pattern/pattern_processing.py) |
| `document_version_id`, `extraction_run_id` | Which version of the source and which run a case came from | `attach_ingest_provenance` in [`provenance.py`](../src/storage/provenance.py) |
| `created_at`, `updated_at` | When the case was stored ▪ | `store_case` |
| `perpetrator_count`, `tags`, `notes` | Columns nothing fills ▪ | none |

## Pairs that look alike

| If you want | Use | Not |
|---|---|---|
| every way a case was investigated | `investigation_types` | `investigation_type`, which keeps only one |
| an earlier record per person, with its year | `prior_history` | `previous_conviction`, which has one answer for the whole report |
| which agencies a report names | `agencies_involved` | `organizations`, which misses some and keeps ones that only pay for a program |
| how often an app is named | `platforms_used` | `platform_events`, which leaves the general words out |
| how long supervised release lasts | `supervised_release` | `prosecution_outcome.sentences`, where it stands among prison terms and fines |
| when it happened | `offense_dates`, court cases only | `date_range`, which is when it was published |
