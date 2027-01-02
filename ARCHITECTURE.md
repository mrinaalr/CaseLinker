# CaseLinker Architecture

> **CaseLinker** reads public ICAC case reports, turns them into a structured, provenance-tracked, graph-queryable corpus, and serves it through a web app, a REST API, a public SPARQL endpoint and an MCP server for deeper analysis. The same corpus feeds the analysis tools: platform-harm evidence, similarity clusters and triage, facet cohorts, CAC knowledge graphs and lifecycle state machines, each reachable from a browser, a script or an agent. Live at [caselinker.up.railway.app](https://caselinker.up.railway.app/).

| At a glance | |
|---|---|
| Corpus | **18,354** case reports from **89** public sources, 2002–2026: ICAC task forces, state attorneys general, state police, NCMEC, DOJ, federal and international agencies |
| Court cases | **1243** federal prosecutions read from 2,233 PACER and RECAP filings, **543** of them linked to the press release about the same case ([5. Court filings](#court-filings)) |
| Extracted | **460,142** structured features; **4,000+** distinct law-enforcement agencies (live count on [`/sources`](https://caselinker.up.railway.app/sources)) |
| Graphs | 18,354 press and 1243 court case graphs, a provenance graph for each, 82 PACER graphs for the 30 AfH cases, and the pacer-v2 release graph: **39,276** named graphs, about **13.2 million** quads |
| Lifecycles | Federal court records coded as evidence, read as documented trajectories; a separate theory layer implements the AfH transition-system model they can be checked against |
| Analysis | Platform harm (Q1 affordance → misuse → harm evidence), similarity clusters and automated insights, rule and model triage, 11-dimension facet cohorts |
| Agents | 65 MCP tools locally, 49 hosted, over stdio, SSE and Streamable HTTP |
| Code | ~127k lines of Python, ~17k lines of site HTML/CSS/JS, 164 test modules (1,333 test functions) |

## Contents

1. [The system in one picture](#1-the-system-in-one-picture)
2. [Design principles](#2-design-principles)
3. [Collection](#3-collection)
4. [Ingestion and batching](#4-ingestion-and-batching)
5. [Extraction: four readers, one decision](#5-extraction-four-readers-one-decision)
6. [Storage](#6-storage)
7. [Analysis: clusters, triage, facets](#7-analysis-clusters-triage-facets)
8. [Knowledge graphs](#8-knowledge-graphs)
9. [Lifecycle state machines](#9-lifecycle-state-machines)
10. [Web app and API](#10-web-app-and-api)
11. [MCP server](#11-mcp-server)
12. [Deployment](#12-deployment)
13. [Data policy](#13-data-policy)
14. [Verification](#14-verification)
15. [Repository map](#15-repository-map)
16. [Hand-off docs](#16-hand-off-docs)
17. [How it got here](#17-how-it-got-here)

---

## 1. The system in one picture

```mermaid
flowchart TD
  subgraph SRC["Public sources"]
    NEWS["Agency newsrooms<br/>listing and search pages"]
    DOJ["DOJ News API"]
    COURT["CourtListener / RECAP / PACER<br/>court filings"]
  end

  subgraph COL["Collection · collector/"]
    URLS["fetch_source_urls.py<br/>harvest_doj_press.py"]
    RESOLVE["resolve_press_urls.py"]
    PDF["build_press_pdf.py<br/>one page per article, merged PDF"]
    C2R["pacer/releases2recap.py · cases2records.py<br/>free RECAP first, paid PACER capped"]
  end

  subgraph ING["Ingestion · src/ingestion"]
    KIND["document_kinds<br/>press release or court filing"]
    TXT["PyMuPDF, pdfplumber fallback<br/>source detection · pt→en translation"]
  end

  subgraph PROC["Processing · src/processing"]
    BATCH["batching.py<br/>one case per Source: line"]
    FP["case_fingerprint.py<br/>content-locked case ids"]
    READERS["four readers<br/>patterns · dependency · NER · LLM"]
    GATE["span_gate.py"]
    RESOLVE2["resolution.py · resolve_v3.0"]
    MERGE["merge_processing.py<br/>location and agency grounding"]
    FILINGS["document_kinds/pacer.py<br/>one record per prosecution, OCR for scans"]
    COURTREAD["court/<br/>rules: value, page, who states it"]
  end

  subgraph STORE["Storage · src/storage"]
    DB[("SQLite or PostgreSQL<br/>cases · assertions · resolutions<br/>review queue · provenance")]
    CDB[("same database<br/>document_cases · filings · facts<br/>links to press cases")]
  end

  subgraph ANA["Analysis · src/analysis"]
    SCOPE["scope.py<br/>all · press · pacer"]
    SIM["similarity clusters · triage · insights"]
    FACET["facet_tree.py"]
  end

  subgraph KG["Knowledge graphs · ontology/"]
    MAP["features_to_cac.py<br/>court_graph.py"]
    TTL["case.ttl + case.jsonld<br/>case.provenance.ttl"]
    SHACL["pySHACL against pinned CAC shapes"]
    OX[("Oxigraph<br/>one named graph per case")]
  end

  subgraph SM["Lifecycle · state_machines/"]
    LSTAR["court records → documented trajectories<br/>AfH transition systems"]
  end

  subgraph LINK["Record linkage · src/linkage"]
    RL["same proceeding · reads the corpus · writes nothing"]
  end

  subgraph SERVE["Serving · run/ · caselinker_mcp/"]
    API["FastAPI<br/>14 pages · REST · /sparql · /resource"]
    MCP["MCP server · 65 local / 49 hosted"]
  end

  NEWS --> URLS
  DOJ --> URLS
  URLS --> RESOLVE --> PDF
  COURT --> C2R
  PDF --> KIND --> TXT --> BATCH --> FP --> READERS --> GATE --> RESOLVE2 --> MERGE --> DB
  C2R --> KIND --> FILINGS --> COURTREAD --> CDB
  DB <-->|"court_links.py"| CDB
  DB --> SCOPE --> SIM --> API
  CDB --> SCOPE
  CDB --> MAP
  DB --> FACET --> API
  DB --> MAP --> TTL --> SHACL --> OX --> API
  C2R -.->|"filings modeled with the CASE-UCO SDK"| LSTAR --> API
  DB --> RL --> MCP
  DB --> MCP
  API --> MCP
```

The record linker reads stored cases and decides which publications are the same court case. It does not run at ingestion, it does not change a case id, and it does not write the database or the graphs. `record_links` scores one case against its block. The held-out measurement is `python -m caselinker.linkage.report`.

Three stores, one corpus:

| Store | Holds | Served by |
|---|---|---|
| Relational (SQLite locally, PostgreSQL on Railway) | Press cases and court cases with the links between them. Case rows, satellites, every reader's assertion, resolutions, review queue, provenance tables, precomputed analysis | REST API, facet search, triage, MCP |
| RDF (Oxigraph) | One named graph per press case and per court case, each with a provenance graph; the coded PACER dataset of the state machines | `GET\|POST /sparql`, `/resource/…` dereferencing, graph explorer |
| Files in the repo | Per-case Turtle and JSON-LD, PACER datasets (bundles, derived views, graphs, manifest), research evidence JSON, case studies | Graph explorer pools, `/lifecycle`, Q1–Q3 pages, fresh clones with an empty DB |

---

## 2. Design principles

- **Public records only, no direct identifiers in derived data.** Source text may contain names. Structured fields, API output, graphs, exports, logs, issues and commits never do. See [13. Data policy](#13-data-policy).
- **Deterministic first.** Regex, grammar and NER are the witnesses. The LLM is optional, reads sentence windows, must quote its source, and cannot finalize a value alone.
- **No span, no value.** Every stored assertion points at a character span of the original text. Assertions are append-only; resolution is versioned and re-runnable without re-extraction.
- **A wrong final is worse than review.** Disagreement between evidence families vetoes a value. Open items go to a review queue, not to a column.
- **Standard vocabularies.** CAC, UCO and CASE for cases; PROV-O and Web Annotation for provenance; Census FIPS and FBI CDE for grounding; persistent `w3id.org/caselinker` IRIs. CaseLinker binds, it does not invent. Two small local vocabularies carry only what those cannot say: the provenance terms in [`caselinker-provenance.ttl`](ontology/caselinker-provenance.ttl) and the experimental `clt:` terms of the PACER graphs, each justified term by term in the [extension's README](ontology/extensions/caselinker-trajectory/README.md).
- **Agents read; humans investigate.** MCP tools let an agent ask complex relational questions over the corpus: cohorts, facet trees, session graphs, SPARQL and comparisons across the whole corpus in a single call. Answers come from stored assertions and graphs, never from the agent's own inference, and no tool writes a claim back into the database.

---

## 3. Collection

`collector/` turns any public press release into a merged PDF with a predictable layout (`Title / Publication date / Source: https://… / body`). Topic filters are optional gates for the CSEA corpus, not the engine.

```mermaid
flowchart LR
  L["Listing or search page"] -->|"fetch_source_urls.py"| U["sources/urls.txt"]
  A["DOJ News API"] -->|"harvest_doj_press.py"| R["*_resolved.json"]
  U -->|"resolve_press_urls.py"| R
  R -->|"build_press_pdf.py --doj-file"| P["merged PDF"]
  U -.->|"build_press_pdf.py --url-file (no justice.gov)"| P
  P --> N["check_expand_novelty.py<br/>verify_cac.py"] --> I["src/main.py"]
```

| Script | Role |
|---|---|
| [`build_press_pdf.py`](collector/build_press_pdf.py) | The engine. URL or resolved DOJ record → one ReportLab page → merged PDF. Host extractors, Jina fallback, native PDF via pdfplumber. Writes a provenance sidecar (document identity, scraper, URL canonicalization). |
| [`harvest_doj_press.py`](collector/harvest_doj_press.py) | DOJ discovery by title term (newest first), optional body regex and CAC gate, novelty against existing DOJ PDFs. |
| [`resolve_press_urls.py`](collector/resolve_press_urls.py) | Router for URLs you already have: `justice.gov` through the API (Akamai bot-wall is never fetched), everything else `mode: scrape`. |
| [`fetch_source_urls.py`](collector/fetch_source_urls.py) | Listing harvester: HTML, Squarespace, Google CSE, search.usa.gov, WordPress REST, optional Jina. |
| [`http_policy.py`](collector/http_policy.py) | Honest user agent, robots.txt enforcement, crawl delay. A 403 stops the host. |
| [`check_expand_novelty.py`](collector/check_expand_novelty.py), [`remove_pdf_pages_by_text.py`](collector/remove_pdf_pages_by_text.py), [`filter_merged_pdf.py`](collector/filter_merged_pdf.py) | Dedupe and page surgery before ingest. |
| [`pacer/releases2recap.py`](collector/pacer/releases2recap.py) | Finds the court cases behind stored press releases. Lists federal criminal dockets on the subject, 20 to a request, keeps those whose defendant a release from the same district names, and saves the filings RECAP holds for free. Resumes where it stopped. |
| [`pacer/recap_limits.py`](collector/pacer/recap_limits.py) | Keeps every CourtListener request inside the account's own allowance (5 a minute, 50 an hour, 125 a day on a free account), read from the account itself and shared by all processes. |
| [`pacer/cases2records.py`](collector/pacer/cases2records.py), [`pacer/corpus2pacer.py`](collector/pacer/corpus2pacer.py) | One federal docket → filings. Free RECAP by default; `--free` saves every filing RECAP holds for free; purchases require `--charge-pacer --max-spend N` and log to `pacer_cost.csv`. |

Hard hosts (login, CAPTCHA, JS bot-walls without an API) are stop-and-ask, never try-harder. Output PDFs and JSON are gitignored.

Hand-off: [`collector/README.md`](collector/README.md) (onboarding) · [`collector/PRESS_RELEASE_COLLECTION.md`](collector/PRESS_RELEASE_COLLECTION.md) (extractors, DOJ API quirks, troubleshooting).

---

## 4. Ingestion and batching

**Ingestion** ([`src/ingestion/ingestion.py`](src/ingestion/ingestion.py)) takes a PDF path and returns a DataFrame row of `extracted_text`, `source`, `source_file`, `source_url`.

- Kind: [`document_kinds`](src/processing/document_kinds/__init__.py) asks the file name, then the first page. A court filing takes the [court route](#court-filings); every other file is a press release and is read as before.
- Text: PyMuPDF first; pdfplumber when PyMuPDF returns under 50 characters.
- Source: `detect_source_from_content` from filename and content cues, with one entry per source in `data/sources.toml` (AZICAC, NCMEC, state AG, DOJ, international feeds).
- International feeds: [`international_text.py`](src/ingestion/international_text.py) translates Portuguese locally with a CTranslate2 model under `models/`; English feeds pass through. No translation API is ever called.

**Batching** ([`src/processing/batching.py`](src/processing/batching.py)) splits one merged PDF into cases. `case_batching` dispatches on source: AZICAC annual reports split on `In [Month]`; NCMEC media layouts by year; GBI, Idaho, Texas AG and SV ICAC have their own splitters; every collector-built PDF splits on its `Source: https://` line, with wrapped URLs stitched back by [`source_url_continuations.py`](src/processing/source_url_continuations.py).

**Identity.** The readable id stays `{org}_{year}_{NNN}`. A release that states no date has `0000` as its year and no date in any field. [`case_fingerprint.py`](src/processing/case_fingerprint.py) hashes the normalized article text (normalization `fp-1`, stored with every fingerprint) and that hash decides the ordinal, so a re-ingest of the same article keeps its id and a different normalization version refuses to mint. Two gates keep an article from being stored twice:

| Gate | Where | Rule |
|---|---|---|
| Fingerprint | `case_batching` → `case_fingerprints` | Same normalized text already has an id → skip, report `duplicate_of` |
| Canonical URL | [`source_url_gate.py`](src/processing/source_url_gate.py) | Same canonical URL already stored under another source → skip |

**Provenance capture** ([`src/storage/provenance.py`](src/storage/provenance.py)) records `source_documents`, `source_document_versions` (sha256 of content, parser name and version) and one `extraction_runs` row per ingest, carrying the code revision, NER backend, LLM digest and rule set. Each case row links to both.

Entry point: `python3 src/main.py <pdf…>` runs ingest → process → store → optional cluster precompute. [`scripts/run/ingest_all_pdfs.sh`](scripts/run/ingest_all_pdfs.sh) keeps models warm across every PDF in the repo root. Stanza and MiniLM run once, in the main process, on a GPU when there is one; the other steps run in several processes, as many as the cores and memory allow (`INGEST_WORKERS`).

---

## 5. Extraction: four readers, one decision

An age or a sentence is never stored because one function returned it. Each reader writes its own assertion with method, version, family, role, confidence and a character span. The span gate checks the span against the original text. The resolver counts votes by family and stores only what the evidence supports.

```mermaid
flowchart LR
  T["case_text"] --> SP["surface_pattern<br/>regex · spaCy token patterns<br/>victim-age gate · compiled rules"]
  T --> DP["dependency<br/>spaCy parse: which noun the age hangs on"]
  T --> NER["ner<br/>Stanza, in batches"]
  T --> LK["lookup · temporal<br/>statutes, publication dates, prior-case terms"]
  SP --> G["span gate<br/>no span, no value"]
  DP --> G
  NER --> G
  LK --> G
  G --> R["resolve_v3.0<br/>one vote per family"]
  R -->|"still open or contested"| LLM["llm (optional)<br/>sentence windows, must quote, 0.6"]
  R -->|"open age mentions"| ST["student (optional)<br/>linear model on agreed ages, 0.6"]
  LLM --> G
  ST --> G
  H["human<br/>config/victim_age_overrides.json"] --> R
  R --> F["finals → legacy columns<br/>merge_processing.py"]
  R --> Q["review_queue"]
  R --> P["field_assertions + field_resolutions<br/>→ provenance graph"]
```

### Readers and families

| Reader | Method ids | Family | Notes |
|---|---|---|---|
| Regex and spaCy token patterns, victim-age gate, approved compiled rules | `regex`, `spacy_token`, `victim_age_gate`, `compiled_rule` | `surface_pattern` | Press-release grammar: "Name, 32,", "N-year-old", "charged … (age 20)", "posing as", "faces up to" |
| spaCy dependency parse | `spacy_dep` | `dependency` | Links a number to the noun it modifies; "posed as", "images of" |
| Stanza NER | `ner_stanza` | `ner` | Reads 128 cases at a time, each different sentence once, and saves what it finds in `stanza_cache.db`. Keeps an age only when a person entity sits on it. Perpetrator cue capped at 0.65, so it corroborates and never finalizes |
| Statute lookup, temporal tags | `statute_lookup`, `temporal` | `lookup`, `temporal` | "under the age of 18", publication dates, terms from an earlier case |
| Local LLM | `llm` | `llm` | Off unless `CASELINKER_LLM=1`. Ollama `qwen3:8b` by default. Only mentions the others left open |
| Age student | `student` | `student` | Off unless trained. Admits only roles whose held-out precision clears a 0.99 Wilson lower bound (today: `perpetrator`, `statutory_threshold`) |
| Human | `human` | `human` | Verdicts in `config/victim_age_overrides.json`; win outright |

Fields with assertions today: `age`, `sentence`, `date`, `investigation_type` (CyberTip scope), `cybertip_reporter` (who filed the tip), `reported_by` (a parent or another relative who went to the police) and `prior_history` (earlier conviction, registration or supervision at the time, per masked defendant). Phase 4 corpus: 64,275 age, 36,798 date, 20,853 sentence, 4,885 investigation-type, 1,700 prior-history and 208 CyberTip-reporter assertions.

### Resolution rules ([`resolution.py`](src/processing/field_assertions/resolution.py), rule set `resolve_v3.0`)

1. Human wins.
2. `unknown` is an abstention, never a competing role.
3. Votes count by family. Two methods in one family are one vote. A family that asserts two roles for one mention abstains.
4. Two families that disagree veto the mention. It never finalizes.
5. One role from two families → `agreed`. One family at confidence ≥ 0.7 → `resolved`. Otherwise → `needs_review`.
6. Settled mentions finalize while other mentions in the same case stay contested (`partial`).
7. No numeric thresholds. 18 is not a defendant because it is 18; 14 is not a victim because it is 14.
8. A value settled as victim at one mention and read as decoy, claimed or depicted at another stays contested.

Statuses: `empty`, `resolved`, `agreed`, `partial`, `needs_review`, `disagreement`. Resolution never edits assertions, so [`scripts/run/reresolve_assertions.py`](scripts/run/reresolve_assertions.py) re-votes the corpus under a new rule set without re-extracting.

### Span gate ([`span_gate.py`](src/processing/field_assertions/span_gate.py))

Matching uses NFKC, casefold and straightened apostrophes; offsets always map back to the original string. An age span must be the age token in an age-shaped context. A sentence span must be a duration or dollar amount whose clause decides the kind (exposure overrides). Durations, counts and bare numbers are never ages.

### What lands in the columns ([`merge_processing.py`](src/processing/merge_processing.py))

The columns the API and graphs read hold the settled vote only. Decoy, claimed, statutory and depicted ages stay out of `perpetrator_age` and victim ages. "Faces up to" and prior-case terms stay out of `prosecution_outcome.sentences`. CyberTip origin counts only when the tip is about this case, not a "report a tip" footer. `date_range` takes the publication day when the batch date was only a year. `prior_history` holds one record per masked defendant (`p1`, `p2`): earlier conviction, registration or supervision at the time.

Pattern extraction ([`pattern/pattern_processing.py`](src/processing/pattern/pattern_processing.py)) still produces the wide feature set in one pass: platforms (named apps plus generic `online` / `chat` / `social media`), technology signals (investigation tooling, anonymization, P2P), topics (`production`, `possession`, `distribution`, `trafficking`, `csam`, `ai_csam`, `sextortion`, `hands_on` vs `online_only`, `family` vs `stranger`, `international`, `multi_state`, `project_safe_childhood`), severity indicators and phrases, victim count, relationship, prior record, charges and booking stage, evidence volume, investigation types, agencies, perpetrator admissions. Semantic concept scores from `all-MiniLM-L6-v2` ([`semantic_concepts.py`](src/processing/ml/semantic_concepts.py)) add `grooming` as a severity tag above 0.35 and otherwise stay as analysis features.

### The LLM, used narrowly ([`llm_extraction.py`](src/processing/ml/llm_extraction.py))

Reads up to eight sentence windows, not the document. Returns a role from a fixed enum and an exact quote that must occur once in its window and cover the mention; quotes that fail the gate are dropped. Confidence 0.6 sits under the 0.7 line, so it can confirm or veto a deterministic family but never store a value by itself. Replies are cached by provider, model digest, prompt hash and parameters; transport errors and truncated output are never cached. [`scripts/run/llm_residue_pass.py`](scripts/run/llm_residue_pass.py) runs it as a resumable pass over stored open mentions and counts its finals and vetoes separately. [`scripts/run/propose_compiled_rule.py`](scripts/run/propose_compiled_rule.py) drafts a regex from reviewer-confirmed quotes; the draft runs only after a person commits it to `APPROVED` in [`compiled_rules.py`](src/processing/field_assertions/compiled_rules.py). None are approved.

### Grounding (after the vote)

Witnesses settle what the text said. Grounding settles which real-world thing it names, and is not a family vote.

| Linker | Authority | Output |
|---|---|---|
| [`location_grounding.py`](src/processing/location_grounding.py) | Pinned 2024 Census gazetteer (`data/gazetteer/`, `MANIFEST.json` checksums) | `location_grounds`: GEOID, state hint and its source. Hint priority: same sentence → trailing ", ST" → USAO district → case source |
| [`agency_grounding.py`](src/processing/agency_grounding.py) | Pinned FBI CDE ORI registry plus a federal table (`data/agency_registry/`) | `agency_grounds`: ORI or federal id; `grounded`, `ambiguous`, `ungrounded`, `out_of_scope`, `out_of_registry` |

Grounded rows mint readable IRIs (`location/fips/{geoid}`, agency by ORI) in the CAC mapper, so the same county name in two states never shares a slug. Agency strings are normalized before grounding by [`agency_label_normalize.py`](src/processing/agency_label_normalize.py), [`agency_context_gate.py`](src/processing/agency_context_gate.py) and [`agency_possessive_repair.py`](src/processing/agency_possessive_repair.py). State police ground to their state's CDE record or, where CDE lists only local stations, one shared statewide node; an ungrounded place gets no `Location` node.

### Document kinds

A press release goes through the four readers above. Any other kind of document is one module in [`src/processing/document_kinds/`](src/processing/document_kinds/): it says how its files are recognized, how they become records and how one record is read. The module is found by being in the folder, so a fork adds a kind without touching the pipeline. [`detectors.py`](src/processing/field_assertions/detectors.py) also takes detectors per kind, under the same gate and resolver; `collect_assertions(..., trace=[])` records every candidate with the detector that raised it, kept or dropped. `diagnose_case` and `run_gate` read it (§11).

### Court filings

A federal court case is many PDFs: a complaint, an indictment, a plea agreement, a judgment. CaseLinker reads them as **one court case per prosecution**, by rules and without a model.

```mermaid
flowchart LR
  P["PACER or RECAP PDF"] --> PG["pages<br/>text layer, or tesseract for a scan"]
  PG --> CUT["filings<br/>cut at the court's page stamp, typed by title"]
  CUT --> GRP["one record per prosecution<br/>name, RECAP docket or printed case number"]
  GRP --> F["facts.py<br/>value + page + standing"]
  F --> SET["case.py<br/>settled case, same shape as a press case"]
  F --> SN["snippets.py<br/>short masked snippet"]
  SET --> L["court_links.py<br/>the press releases about it"]
  SN --> L
  L --> DB[("document_* tables")]
```

| Step | Module | Rule |
|---|---|---|
| Recognize, cut, group | [`document_kinds/pacer.py`](src/processing/document_kinds/pacer.py) | One PDF may hold a whole case or one filing. Files join by the name given to the case, by RECAP's docket or by the case number printed on them. A case never gets an id that holds a docket number |
| Read | [`court/facts.py`](src/processing/court/facts.py) | A filing states only what it can state: a sentence or a conviction comes from a judgment, a charge from a charging document, a docket sheet states no conduct. Search warrants, seized devices, forensic exams and the service that sent a CyberTip are read with the press patterns, when the filing says the step was taken in this case. The number of times an offense was charged is not taken from a judgment |
| Settle | [`court/case.py`](src/processing/court/case.py) | The settled values take the shape of a press case, so the mapper, the filters and the analysis read both. What a filing calls a child ("Minor Victim 1", "Victim A") is read only to count the children and is never stored: a letter can be the start of a name |
| Order | [`court/sequence.py`](src/processing/court/sequence.py) | The legal stages the filings document and the dated counts of the last charging document. The graph and `/lifecycle` both read it |
| Name the material | [`terms.py`](src/processing/terms.py) | Graph labels and pages say CSAM where a statute, filing or release says child pornography. Stored values and quoted passages keep the source's words, the graph keeps them as `skos:altLabel`, and `/api/wording` counts what each kind of document says |
| Quote | [`court/snippets.py`](src/processing/court/snippets.py) | A few words around the value. A word is kept only when many press releases write it in small letters ([`ordinary_words.txt`](src/processing/court/ordinary_words.txt)) or it is a legal term; names, initials, handles, addresses, labels of children, graphic detail and quoted speech become `[withheld]` |
| Link | [`linkage/court_links.py`](src/linkage/court_links.py) | `docket`: the release prints the case number. `defendant`: the release names a defendant of the caption, in the same district. `file_name`: the file was named after the release. `codefendant`: the release is about another defendant of the case, so it takes no sentence or status from it. Prosecutors and judges named in a filing are not defendants. Never by name when the charges are about something else, or when the case was opened long after the release |

Every fact keeps who states it, so an allegation is never read as a finding:

| Standing | From |
|---|---|
| `ALLEGATION` | indictment, information |
| `SWORN_AFFIDAVIT` | complaint and its affidavit |
| `ADMITTED`, `ADMITTED_UNDER_OATH` | plea agreement, statement of facts; plea hearing |
| `JUDICIAL_FINDING` | judgment, findings of fact |
| `ADVOCACY`, `PROCEDURAL` | sentencing memorandum, brief; docket sheet, order |

What only a lawyer's memorandum or brief says stays as evidence and does not settle the case: a search warrant is mentioned in the filings of 177 cases and settled in 133.

A court case that no stored release is about is left out, and the run lists it; `KEEP_UNLINKED_CASES=1` stores it too. Give all court folders to one run: the docket number is never stored, so a filing that arrives later joins its case only under the same name.

Checked by eye on filings the rules had not seen: charges 14 of 14, convictions 9 of 9, prison terms 9 of 9, supervised release 7 of 7, offense dates 14 of 14, platforms and agencies 16 of 16 each, warrants and other steps 43 of 46, CyberTip senders 22 of 24, children's ages about 8 in 10. **Conduct is the weak field**: about one in three values was wrong, so it is kept as evidence with a confidence of 0.67 and is in no count, filter or graph node.

Orchestration lives in [`processing.py`](src/processing/processing.py) `process_cases`: batch → MiniLM batch encode → Stanza bulk NER → then in worker processes: pattern extract → spaCy pipe → `collect_assertions` → `resolve` → optional LLM round → merge → comparison values. Set `CASELINKER_PROFILE=1` for per-stage timings.

Hand-off: [`src/processing/README.md`](src/processing/README.md).

---

## 6. Storage

```mermaid
erDiagram
  cases }o--o{ document_cases : document_case_links
  document_cases ||--o{ document_filings : has
  document_filings ||--o{ document_facts : states
  source_documents ||--o{ source_document_versions : versions
  source_document_versions ||--o{ cases : document_version_id
  extraction_runs ||--o{ cases : extraction_run_id
  extraction_runs ||--o{ field_assertions : run_id
  cases ||--o| case_fingerprints : fingerprint
  cases ||--o{ victim_demographics : has
  cases ||--o{ perpetrator_demographics : has
  cases ||--o{ prosecution_outcomes : has
  cases ||--o{ field_assertions : append_only
  cases ||--o{ field_resolutions : latest_wins
  cases ||--o{ review_queue : open_items
```

| Table | Written by | Holds |
|---|---|---|
| `cases` | `store_case` | One row per case: `id`, `source`, `source_url`, `date_start/end`, counts, relationship, JSON arrays for `platforms_used`, `severity_indicators`, `case_topics` (indexed), `raw_data` (ingest blob with `case_text`), `extracted_features` (slim structured JSON), provenance links |
| `victim_demographics`, `perpetrator_demographics`, `prosecution_outcomes` | `store_case` | Satellite rows for age ranges, regions, prior conviction, status, charges, sentences |
| `field_assertions` | [`assertion_store.py`](src/storage/assertion_store.py) | One row per reader claim. Triggers reject UPDATE and DELETE on both databases |
| `field_resolutions` | same | One row per (run, case, field, rule set); re-resolution appends and the latest wins |
| `review_queue` | same | Open items for `needs_review`, `disagreement`, `partial` |
| `case_fingerprints` | [`fingerprint_store.py`](src/storage/fingerprint_store.py) | Fingerprint, normalization version, id |
| `source_documents`, `source_document_versions`, `extraction_runs` | [`provenance.py`](src/storage/provenance.py) | Document identity, content hash, parser, run metadata |
| `document_cases` | [`document_store.py`](src/storage/document_store.py) | One row per court case, in the shape of a row in `cases` |
| `document_filings`, `document_facts` | same | Each filing (type, docket entry, date, pages, file hash) and each value read from it (page, position, standing, masked snippet). Never the text of a page |
| `document_case_links` | same | Court case, press case, and how the pair was found: `docket`, `defendant`, `codefendant` or `file_name` |
| `cluster_groups_slim`, `automated_analysis_slim`, `technology_revolver_slim` | precompute | Durable caches per scope, keyed by what is stored, so a corpus change invalidates them |

The case record as code sees it (`get_all_cases` merges `extracted_features` onto the row). What each field means, its values and what an empty one stands for: [`data/FIELDS.md`](data/FIELDS.md).

```yaml
id: nj_ag_2017_001                      # {org}_{year}_{NNN}, ordinal locked to a text fingerprint
source, source_url, date_start, date_end
victim_count, perpetrator_count, relationship_to_victim
platforms_used[], severity_indicators[], case_topics[]
raw_data: {case_text, source_file, month_year, …}          # the only place a name may live
extracted_features:
  date_range, case_demographics, perpetrator_age, perpetrator_gender
  perpetrator_registered_sex_offender, previous_conviction, multi_defendant_operation
  investigation_type, investigation_types[], agencies_involved[], organizations[], locations[]
  location_grounds[], agency_grounds[]
  prosecution_outcome: {charges[], booking_status, jail, sentences[]}
  evidence_volume, severity_phrases[], perpetrator_admissions[], perpetrator_admission_themes[]
  investigation_technology[], anonymization_network[], p2p_clients[], offense_technology[]
  ml_features: {semantic_severity, ner_entities}
  comparison_values                                          # vectors for similarity
document_version_id, extraction_run_id
```

**Two databases, one class.** Every query is written once, in [`case_storage_base.py`](src/storage/case_storage_base.py). [`storage.py`](src/storage/storage.py) (SQLite) and [`storage_postgres.py`](src/storage/storage_postgres.py) (psycopg2 pool, and the retry of a dropped connection) add how a connection is opened and a `Dialect` with the SQL that differs. `DATABASE_URL` selects Postgres; `CASELINKER_DB` points SQLite elsewhere. [`test_storage_parity.py`](tests/storage/test_storage_parity.py) calls every public method on both and compares the answers.

**Reproduce the corpus.** `GET /api/corpus` streams every table as one JSON object (trusted key); [`scripts/run/import_corpus_from_api.py`](scripts/run/import_corpus_from_api.py) rebuilds a local SQLite from it. Or ingest PDFs yourself.

---

## 7. Analysis: clusters, triage, facets

All of it lives in [`src/analysis/`](src/analysis/) and [`src/storage/facet_tree.py`](src/storage/facet_tree.py).

**Scope** ([`scope.py`](src/analysis/scope.py)). Every analysis runs on the full corpus, on press releases or on court cases: `scope=all|press|pacer` in the API and the MCP tools, `--scope` on the command line, a switch on `/analysis`. A release and the court case it is about are one prosecution, so `all` counts them once, under the release's id, with what either document says. When several releases are about one judgment, its sentence counts once.

**Similarity** (`calculate_case_similarity`): a weighted blend of per-dimension Jaccard and overlap scores, normalized by the weights present.

| Dimension | Weight | Compared as |
|---|---|---|
| Case topics | 0.25 | Jaccard |
| Demographics | 0.20 | Victim age-range overlap, victim count ratio, perpetrator age sets, registered-offender agreement |
| Platforms | 0.15 | Jaccard |
| Investigation | 0.15 | Type equality plus agency Jaccard |
| Severity indicators | 0.15 | Jaccard |
| Relationship | 0.10 | Exact or partial match |

`group_similar_cases` unions pairs above 0.45 and curates groups with shared characteristics; `generate_automated_insights` adds platform, severity and topic distributions, repeat-offender and relationship patterns, and keyword extraction.

**Triage.** `triage_cases` scores priority from weighted factors (severity indicators 0.35, victim count 0.30, case type, severity phrases, evidence volume 0.10, registered status) and normalizes to 5–10. [`train_triage_model.py`](scripts/run/train_triage_model.py) bins those scores into tiers and trains a random forest or decision tree on the tabular features; the bundle ships as `models/triage_bundle.joblib`. [`triage.py`](src/analysis/triage.py) runs the saved bundle over the live corpus and over pasted text in memory, never writing to the database. The model is accountable to the rules, not a parallel policy.

**Facet tree.** A deterministic partition of the corpus over eleven dimensions in order: Topic → Severity → Platform → Investigation type → Source → Agency → Prosecution outcome → Location → Severity phrase → Perpetrator admission → Era. Each node carries a hashed `cohort_group_id`, a count with any-tag semantics and a facet signature. Cohorts under three cases hide their ids behind a demo key. Eras: 2010–2014, 2015–2018, 2019–2022, 2023–2026.

**Precompute.** Clusters, automated analysis and the technology revolver are computed offline, once per scope, by [`scripts/run/precompute_clusters.py`](scripts/run/precompute_clusters.py) into the slim tables and Redis; runtime compute is disabled on Railway.

**Research evidence.** [`ontology/platform_affordance_evidence/`](ontology/platform_affordance_evidence/) (Q1, platform affordance → misuse → harm), [`ontology/q2/`](ontology/q2/) (lifecycles) and [`ontology/q3/`](ontology/q3/) (interventions) are precomputed indexes with build scripts beside them. Their API responses carry a `freshness` block that says the snapshot is unverified against the live corpus rather than implying it is current.

Hand-off: [`search.md`](search.md) (which surface answers which question) · [`triage.md`](triage.md).

---

## 8. Knowledge graphs

Every case is mapped onto the [CAC Ontology](https://github.com/Project-VIC-International/CAC-Ontology) (Crimes Against Children, Project VIC) on the [UCO](https://unifiedcyberontology.org/) / [CASE](https://caseontology.org/) stack. All 97 CAC modules and their SHACL shapes, plus UCO 1.5.0, CASE 1.5.0 and gUFO 1.0.0, are vendored in `ontology/vendor/`; the pins are recorded in [`CAC_ONTOLOGY_VERSION`](ontology/CAC_ONTOLOGY_VERSION) (CAC `v3.1.0`). Missing or empty shapes raise; validation never reports conformance against zero shapes.

```mermaid
flowchart LR
  inv["cac:CACInvestigation<br/>dcterms:identifier = case_id"]
  phase["cac-core:Phase"]
  event["cac-core:Event"]
  plat["cac-plat Platform"]
  agency["Agency (ORI-grounded)"]
  loc["uco-location:Location (FIPS-grounded)"]
  vRole["cac:VictimRole"]
  oRole["cac:OffenderRole"]
  person["uco-identity:Person"]
  charge["cac-legal:CriminalCharge"]
  proc["cac-legal:LegalProceeding"]
  prov["provenance graph<br/>oa:Annotation per assertion"]

  inv -->|"hasPhase / currentPhase"| phase
  inv -->|"hasStep"| event
  prior["uco-core:Annotation<br/>prior history (tag per kind)"]
  rso["cac-registry:RegisteredSexOffender<br/>/ RecidivistSexOffender"]
  inv -->|"involvesAgency · dcterms:publisher"| agency
  inv -->|"dcterms:spatial (grounded only)"| loc
  prior -->|"uco-core:object"| person
  person -->|"Has_Role"| rso
  event -->|"usesChannel (one event only)"| plat
  vRole -->|"participatesInEvent (one event only)"| event
  oRole -->|"participatesInEvent (one event only)"| event
  person -->|"uco-core:Relationship Has_Role"| vRole
  person -->|"uco-core:Relationship Has_Role"| oRole
  proc -->|"hasCharge"| charge
  inv -->|"hasStep"| proc
  inv -.->|"dcterms:provenance"| prov
```

**Pipeline.** [`features_to_cac.py`](ontology/pipeline/features_to_cac.py) `CaseToCAC.map_case` turns a case dict into an rdflib dataset (platforms, topics, roles, severity, investigation type, prosecution, agencies, locations, technology, NLP features, admissions). [`graph_generate.py`](ontology/pipeline/graph_generate.py) batch-writes `{case_id}.ttl` and `.jsonld` under `ontology/graph_output/` and, beside each, `{case_id}.provenance.ttl` from [`provenance_export.py`](ontology/pipeline/provenance_export.py). pySHACL validates against the core shapes; a `done.txt` lets a stopped run continue.

**Provenance graphs.** Every assertion is a W3C Web Annotation and a CAC `AssessmentResult` with `TextPositionSelector` and `TextQuoteSelector`, confidence, method and issue time. Runs and methods are PROV-O activities and software agents; each resolution records the assertions it derived from. The vocabulary ([`caselinker-provenance.ttl`](ontology/caselinker-provenance.ttl), version 3.1) adds `evidenceFamily`, `resolutionStatus`, `ruleSetVersion`, grounding terms (`fipsCode`, `oriCode`, `groundStatus`, registry versions). [`caselinker-provenance-shapes.ttl`](ontology/caselinker-provenance-shapes.ttl) rejects a graph missing any of them.

**Court cases.** A court case is mapped by the same `CaseToCAC`, so one query reads both corpora. [`court_graph.py`](ontology/pipeline/court_graph.py) adds what only court records have: a node per filing (`cac-legal:Indictment`, `cac-legal:CriminalComplaint`, or `cac-core:Artifact`), what each filing states, a `cac-core:Event` for each numbered count with its offense, dates and platform, a phase for each legal stage with `cac-legal:transitionsToPhase` between them, and a `uco-core:Relationship` to every press case about the same prosecution. No node names or labels a child; the graph holds how many and their ages, as a press graph does. A press case is `cac:CACInvestigation` with `dcterms:source` at its release; a court case is `cac:CACInvestigation` whose id starts with `pacer_`. Its provenance graph holds one annotation per fact with filing, page, standing and masked snippet. That file is not in git; the case graph is.

**Pools.** Rebuild is remap-and-overwrite, not incremental. The pool folders are copies of the full set, and the store build prefers them, so refresh them after every `graph_generate.py` ([runbook](#12-deployment)).

| Pool | Ids | Folder | Used by |
|---|---|---|---|
| Full corpus (staging) | all DB ids | `graph_output/*.ttl` | Oxigraph, `/patterns` find and load |
| Universe | [`universe_ids.txt`](ontology/pools/universe_ids.txt) (3,713) | `graph_output/universe/` | `/patterns` Universe |
| Big Bang | [`big_bang_ids.txt`](ontology/pools/big_bang_ids.txt) (1,000) | `graph_output/big_bang/` | bridge-dense subset |
| Analysis | [`analysis_ids.txt`](ontology/pools/analysis_ids.txt) (119) | `graph_output/analysis/` | MCP exports, research cohorts |
| Compare | [`selected_200_ids.txt`](ontology/pools/selected_200_ids.txt) (200) | subset of universe | `/patterns` compare chips |

**Oxigraph.** [`oxigraph_rebuild.py`](ontology/pipeline/oxigraph_rebuild.py) picks one canonical Turtle per case (universe > staging > big_bang > analysis), loads it as named graph `https://w3id.org/caselinker/resource/case/{case_id}` and its sidecar as `…/{case_id}/provenance`, writes one N-Quads file and bulk-loads it into an empty store with `POST /store?no_transaction`, which keeps no write-ahead log ([`scripts/oxigraph/rebuild_oxigraph.py`](scripts/oxigraph/rebuild_oxigraph.py), [reload procedure](ontology/docs/SPARQL.md#reloading-the-store)). The service runs `ghcr.io/oxigraph/oxigraph:0.5.13`. The store runs with `--union-default-graph`. The coded records of the state machines come from a dataset of their own ([`state_machines/graphs`](state_machines/graphs/README.md)) as `urn:caselinker:pacer:<case_id>:evidence`, `:trajectories` and, where the dataset has them, `:observations` (or evidence only, `--pacer-graphs evidence`), loaded in the same bulk load with `--pacer-release` and checked against the manifest with `--verify`.

**Public SPARQL** ([`run/sparql_proxy.py`](run/sparql_proxy.py)). SPARQL 1.1 Query only, classified with rdflib's parser rather than regex. Update and `SERVICE` are rejected; a missing outer `LIMIT` becomes 1000 and anything above 10,000 is a 400. 30 requests per minute per IP, 32 s store timeout. While a rebuild holds the lock ([`sparql_rebuild_lock.py`](run/sparql_rebuild_lock.py)) the endpoint returns 503. When the Railway store is asleep, [`oxigraph_wake.py`](run/oxigraph_wake.py) retries once and then answers HTTP 200 with `status: "waking"`, `retry: true` and `Retry-After`, so agents never see a raw 502.

**Persistent IRIs.** Cases, platforms, agencies, locations and the provenance vocabulary live under `https://w3id.org/caselinker/`. The registration ([`w3id-caselinker.htaccess`](ontology/w3id-caselinker.htaccess)) answers 303 and keeps the path, landing on `GET /resource/{path}` or `GET /ns/provenance`. [`run/deref.py`](run/deref.py) builds a `CONSTRUCT` for the named graph or node, reads it from Oxigraph and renders HTML, Turtle or JSON-LD by `Accept`. If the host ever moves, only the redirect changes.

**Session graphs for agents.** `sparql_query` runs SPARQL 1.1 Query. Cohort graphs are a separate path, built on demand: `case2cac(case_ids)` → `graph_summarize` / `graph_get_neighbors` / `graph_find_cases_by_concept` / `graph_compare_cohorts` → `export_case_graph_ttl`. Session graphs sit in Redis for two hours with an in-memory fallback.

Hand-off: [`ontology/README.md`](ontology/README.md) · [`ontology/docs/SPARQL.md`](ontology/docs/SPARQL.md) · [`ontology/MAPPING_PLAN.md`](ontology/MAPPING_PLAN.md).

---

## 9. Lifecycle state machines

The press-release corpus answers *what happened at scale*. [`state_machines/`](state_machines/) answers *how an offense moved*, from federal court records. `/lifecycle` shows two sets of cases, and a tab switches between them:

| | Court cases | AfH 2.0 |
|---|---|---|
| Cases | every court case in the database | the 30 cases of the paper |
| Read by | rules, at ingest | two pinned local language models, and a fixed rule for what both coded |
| A step is | an offense as charged, with its dates and platform; then a legal stage with its filing date | one act, with its actor, standing and passage |
| Affordances | what the platform offered on those dates (level A, availability) | what the record ties to the act |
| Use it for | counts and time between stages, over many cases | the steps inside one offense |
| Code | [`trajectories/court.py`](state_machines/trajectories/court.py) | [`trajectories/payload.py`](state_machines/trajectories/payload.py) |

The rest of this section is about the AfH release.

- **Evidence.** Each case is coded by two coders into a bundle $D=(\Pi,E,R,P,U)$: participants, events with their event roles and dated assertions, relations, page-level provenance with the legal standing of each passage, and an assertion status on every claim. The published dataset is machine-coded: two pinned local models code each case and a fixed rule publishes what both coded; a human-adjudicated dataset is a second mode of the same gate and is not what `pacer-v1` is.
- **Trajectories.** The documented order is the transitive closure of cited order and dates; trajectories are its maximal chains of offender acts, each step carrying the affordances the record ties to it. Unordered pairs are reported, never forced.
- **Graphs.** Bundles are emitted as CASE/UCO/CAC with the CASE-UCO SDK, checked with SHACL (no violations of CaseLinker's own shapes; every case fails or is partial only on the upstream CAC `ActionSemanticsShape` defect, CAC-Ontology#74; SHACL checks structure, not whether an act happened), and released with a manifest under stable IRIs `urn:caselinker:pacer:<case>:evidence|trajectories|observations`.
- **Theory.** Finite transition systems for AfH Appendix X; a documented trajectory can be checked for compatibility with a specified model (`theory.admits_partial_order`); the dataset does not run that check.
- **Serving.** `/lifecycle` (public; the current dataset, machine-coded), the trusted `/api/lifecycle/cases` and `/api/lifecycle/analysis`, and the public manifest at `/api/ontology/pacer`.

These describe the observable enforcement record only: what the court documents say happened, at the standing they say it.

Hand-off: [`state_machines/README.md`](state_machines/README.md).

---

## 10. Web app and API

[`run/main.py`](run/main.py) is one FastAPI app: static pages from [`visualization/`](visualization/), the REST API, the SPARQL proxy, w3id dereferencing and the mounted MCP transports. D3.js renders the pages; [`assets/caselinker-api.js`](visualization/assets/caselinker-api.js) adds a partner key from `sessionStorage` when present.

| Page | File | What it does |
|---|---|---|
| `/` | `home.html` | Ask box, nine tools, corpus counts |
| `/analysis` | `analysis.html` | Question → SPARQL (templates, or Groq for the rest) → rows → passages in the released text; LLM mode runs read-only SQL over the case table. A switch keeps it to press releases or court cases |
| `/patterns` (+ `/patterns/graph`, `/patterns/questions/q01–q03`) | `patterns-graph.html`, `questions/` | Graph viewer: find cases by class / platform / agency / id, load or compare them on the canvas, filter by spine; Q1–Q3 findings |
| `/explore` | `explore.html` | Walk w3id IRIs by hand: case → steps, agencies, platforms → provenance graph → annotation → passage, with the source text highlighted; a release → its court case → a filing → what it states |
| `/lifecycle` | `lifecycle.html` | Court cases as dated offenses and legal stages, the 30 AfH cases as documented acts, and the theory view ([`state_machines/README.md`](state_machines/README.md)) |
| `/visualization` | `visualization.html` | Platform affordances: platforms on six lifecycle lanes; affordances, misuse surface, harm vectors, case evidence |
| `/search` | `search.html` | Facet decision tree; copy a cohort as SPARQL or open it in the graph viewer |
| `/audit` | `audit.html` | Feature-by-feature review with the passage highlighted. A court case shows its stored snippets by filing and page |
| `/sources` | `sources.html` | Source registry with live counts |
| `/under-the-hood`, `/crash-course` | `under-the-hood.html`, `crash-course.html` | Pipeline layers; guided tour |

Retired pages (their APIs remain): `/clusters`, `/stats`, `/query`, `/llm`, `/triage`, `/case-studies`, `/tech-landscape`.

API families (full list with parameters in the README and at [`/docs`](https://caselinker.up.railway.app/docs)):

| Family | Routes | Access |
|---|---|---|
| Corpus reads | `/api/cases-summaries-chunk`, `/api/cases-summaries-by-ids`, `/api/cases/{id}`, `/api/case-count`, `/api/case-ids-by-filter`, `/api/tags` | Public, rate limited. Single cases are sanitized (no `raw_data`) and capped at 20 narratives per IP per day |
| Assertions | `/api/cases/{id}/assertions`, `/api/assertions/disagreements` | Public offsets; span excerpts and LLM quotes need a trusted key |
| Search and cohorts | `/api/facet-tree`, `/api/facet-distinct`, `/api/facet-cohort-members`, `/api/cohort-sparql`, `/api/return-tagged-cases`, `/api/tag-threader` | Public; small cohorts behind `COHORT_DEMO_ACCESS_KEY`; `/api/return-tagged-cases` returns release text only with bulk access |
| Analysis | `/api/automated-analysis`, `/api/cluster-groups`, `/api/stats`, `/api/stats-detailed`, `/api/location-stats`, `/api/technology-revolver`, `/api/triage-eval`, `/api/triage-model-corpus`, `/api/triage-live` | Public, served from precomputed caches |
| Graphs | `/api/ontology/cases`, `/api/ontology/merged`, `/api/ontology/lookup`, `/api/ontology/pacer`, static `/ontology/graph_output/…`, `GET\|POST /sparql`, `/resource/{path}`, `/ns/provenance` | Public; SPARQL 30/min |
| Research | `/api/platform-affordance-evidence`, `/api/case-studies` | Public |
| Bulk and sensitive | `/api/corpus`, `/api/cases`, `/api/lifecycle/cases`, `/api/lifecycle/analysis` | Localhost or `CaseLinker-Key` in `CASELINKER_TRUSTED_KEYS` |
| LLM | `/api/llm/chat`, `/api/sparql/from-nl` | 15/min and 50/day per IP; trusted key lifts the daily cap |
| Admin | `/api/cache/clear`, `/api/ontology/cache/warm`, `/api/oxigraph/warm`, `/healthz` | Rate limited |

Corpus reads, search and analysis take `scope=all`, `press` or `pacer` ([7. Analysis](#7-analysis-clusters-triage-facets)). `/api/cases` and `/api/cases-summaries-chunk` list press cases unless asked for court cases.

Runtime details worth knowing: slowapi rate limits per route; GZip and proxy-header middleware; CORS on `/sparql` is same-origin unless `SPARQL_CORS_ORIGINS` lists more; a background thread loads the slim caches at startup and never computes them on Railway; Redis ([`redis_cache.py`](run/redis_cache.py)) fronts the precomputed payloads when `REDIS_URL` is set; `HEAD` mirrors `GET`.

---

## 11. MCP server

[`caselinker_mcp/server.py`](caselinker_mcp/server.py) exposes the corpus to agents with `mcp` 2.x `MCPServer`. Tools are thin wrappers over the REST API plus MCP-only graph, SPARQL, public-records and collector helpers.

| Tier | Local | Hosted | Examples |
|---|---:|---:|---|
| REST wrappers | 33 | 33 | `get_cases_page`, `get_platform_transitions`, `filter_cases_by_tags`, `get_facet_tree`, `get_field_disagreements`, `triage_text`, `get_stats_detailed` |
| Corpus graphs | 8 | 8 | `tree_traversal`, `list_sources`, `case2cac`, `graph_*`, `export_case_graph_ttl` |
| SPARQL | 1 | 1 | `sparql_query` with `live`, `oxigraph` or `nq` backends under the same Query-only policy |
| Free public records (READ) | 5 | 5 | `search_doj_press_releases`, `search_courtlistener`, `list_free_recap_documents`, `resolve_free_recap_download`, `probe_press_url` |
| Collector (WRITE, local disk) | 8 | 0 | `harvest_doj_press_topic`, `fetch_press_listing_urls`, `resolve_press_urls`, `build_press_pdf`, `collect_case_dual_path`, `download_free_recap`, `fetch_free_key_docs`, `drop_collected_pdf_pages` |
| Local duplicate audit and record links (READ) | 3 | 0 | `find_ingested_duplicates`, `verify_duplicate_pdf_pages`, `record_links` |
| Local DB analysis | 2 | 2 | `get_sentencing_stats`, `filter_cases_by_jurisdiction` |
| Repair and expand (local) | 5 | 0 | `describe_pipeline`, `diagnose_case`, `profile_new_source`, `scaffold_extension`, `run_gate` |
| **Total** | **65** | **49** | |

Six tools are trusted-key sensitive: `get_all_cases`, `get_lifecycle_cases` and `get_trajectory_analysis` return 403 without one; `get_case` and `get_case_assertions` return sanitized payloads; `llm_chat` keeps the daily cap.

| Transport | Where | Auth |
|---|---|---|
| stdio | `python -m caselinker_mcp.server` (local `.mcp.json` file, not tracked in git) | `CASELINKER_KEY` env forwarded as `CaseLinker-Key` |
| SSE | `https://caselinker.up.railway.app/mcp/sse` (+ `POST /mcp/messages`) | `Authorization: Bearer <MCP_ACCESS_KEY>`; optional per-request `CaseLinker-Key` header |
| Streamable HTTP | `https://caselinker.up.railway.app/mcp-http/` | same |

**Repair and expand.** Five local tools let an agent propose a change to extraction and measure it: a compiled rule over every stored case, an extension under [`extensions/`](extensions/) on a frozen sample, or the checkout's own code against `origin/main`. Proposals run in a child process ([`proposal_runner.py`](caselinker_mcp/proposal_runner.py)) and every candidate is re-gated in the parent, so a proposal cannot change the checks it is scored by. The gate lists the cases a change moves; it has no labelled answers, so a pass is not a verdict. Resolved and pattern-layer fields are both covered; `run_gate` replays base and checkout over every case and reports each moved value (`full=true` adds NER). Nothing writes to the corpus and nothing is admitted without a commit. Hand-off: [`caselinker_mcp/README.md` → Repair and expand](caselinker_mcp/README.md#repair-and-expand).

When MCP points at a local SQLite, [`facet_local.py`](caselinker_mcp/facet_local.py) builds facet trees straight from the file. Session graphs live in Redis (`caselinker:mcp:graph:{id}`, 2 h) or process memory. No resources or prompts are registered.

Hand-off: [`caselinker_mcp/README.md`](caselinker_mcp/README.md) · [`caselinker_mcp/tool_registry.md`](caselinker_mcp/tool_registry.md).

---

## 12. Deployment

Intel Macs are not supported: `torch==2.13.0` has no Intel Mac build on PyPI. Apple silicon Macs, Linux, and Windows are supported.

```mermaid
flowchart LR
  B["Browsers"] --> WEB
  AG["MCP clients<br/>Cursor · Claude · SDK"] -->|"Bearer MCP_ACCESS_KEY"| WEB
  SDK["CASE/UCO SDK execute_sparql_query"] --> WEB
  subgraph RAIL["Railway"]
    WEB["web · uvicorn run/main.py<br/>Procfile"]
    PG[("PostgreSQL<br/>DATABASE_URL")]
    RD[("Redis<br/>REDIS_URL")]
    OXI[("Oxigraph<br/>OXIGRAPH_URL, private")]
  end
  WEB --> PG
  WEB --> RD
  WEB -->|"/sparql · /resource"| OXI
  subgraph LOCAL["Researcher machine"]
    SQ[("caselinker.db")]
    LOX[("local Oxigraph 127.0.0.1:7878")]
    OL["Ollama qwen3:8b"]
    CLI["src/main.py · collector/ · scripts/"]
  end
  CLI --> SQ
  CLI -.->|"CASELINKER_LLM=1"| OL
  CLI -.->|"rebuild_oxigraph.py --no-load"| LOX
```

| Variable | Service | Purpose |
|---|---|---|
| `DATABASE_URL` | web, scripts | Postgres; unset → SQLite `caselinker.db` (`CASELINKER_DB` overrides the path) |
| `REDIS_URL` | web, MCP | Cache for precomputed payloads and session graphs; optional |
| `OXIGRAPH_URL` | web, MCP | Private store base URL; `/sparql` returns 503 when unset |
| `CASELINKER_TRUSTED_KEYS` | web | Comma list of partner keys for bulk and sensitive routes |
| `MCP_ACCESS_KEY` | web | Bearer gate on the hosted MCP transports |
| `GROQ_API_KEY`, `GEMINI_API_KEY` | web | LLM chat and NL→SPARQL |
| `COHORT_DEMO_ACCESS_KEY` | web | Reveals ids of cohorts under three cases |
| `CASELINKER_API_URL`, `CASELINKER_KEY`, `MCP_COLLECTOR_WRITE` | MCP | Target API, forwarded key, force collector writes on or off |
| `CASELINKER_LLM`, `CASELINKER_LLM_PROVIDER`, `CASELINKER_LLM_BASE_URL` | ingest | Optional LLM witness |
| `KEEP_UNLINKED_CASES` | ingest | `1` also stores a court case no release is about |
| `COURTLISTENER_API_TOKEN` | collector, MCP | Token for free RECAP lookups, kept inside the account's limits |
| `INGEST_WORKERS`, `STANZA_DEVICE`, `CASELINKER_STANZA_CACHE` | ingest | Processes to extract with; `cpu`, `cuda` or `mps`; path of the saved Stanza results, `0` to turn them off |
| `CAC_ONTOLOGY_DIR`, `CASELINKER_GAZETTEER_DIR`, `CASELINKER_AGENCY_REGISTRY_DIR` | ontology, ingest | Override pinned authorities |
| `CASELINKER_MODELS_DIR`, `CASELINKER_TRIAGE_BUNDLE` | web | Where the triage bundle lives |

Runbook for a corpus change, from the repo root with `.venv` active:

```bash
SKIP_PRECOMPUTE_CLUSTERS=1 ./scripts/run/ingest_all_pdfs.sh     # or python3 src/main.py <pdf>; court PDFs go in last, all in one run
python3 scripts/run/precompute_clusters.py                       # slim caches + Redis
python3 ontology/pipeline/graph_generate.py                      # TTL, JSON-LD, provenance
for f in ontology/graph_output/{universe,big_bang,analysis}/*.{ttl,jsonld}; do cp "ontology/graph_output/${f##*/}" "$f"; done   # refresh the pools
python3 scripts/oxigraph/rebuild_oxigraph.py --no-load --output caselinker.nq.gz --pacer-release <id>   # then wipe the volume and load from the web service (ontology/docs/SPARQL.md#reloading-the-store)
```

Locally, `python3 run/main.py` serves on port 8000, `scripts/run/local_oxigraph.sh` runs a read-only store from an N-Quads backup, and `scripts/run/reresolve_assertions.py` re-votes stored assertions under a new rule set without touching the PDFs.

---

## 13. Data policy

- **Sources.** Public, redacted press materials and public federal court records. UMass Amherst HRPO Determination #7668: not private or identifiable information under 45 CFR 46.102(e)(1), (4).
- **Names stay in source text.** `raw_data.case_text`, the PDFs, process memory during extraction and verbatim review excerpts (`span_text`, LLM quotes, admission context) may hold a name. Structured derived fields, the public API, MCP responses, graph files, provenance graphs, exports, logs, issues, pull requests and commit messages never do. Excerpts are withheld from public assertion responses and returned only to a trusted key. Files built offline from release text, such as the platform-affordance evidence, are masked with `[PERSON]` from the stored person spans when they are written, and only their public files are served.
- **Court filings are not stored.** The database keeps the values and masked snippets of a few words, never a page, a docket number or a file name. Court PDFs and the evidence files that quote the snippets (`pacer_*.provenance.ttl`) stay out of git.
- **Quasi-identifiers are research data.** Age, county or city, date, charge, occupation and relationship type are kept and published.
- **Tiers.** Public (rate limited, sanitized), demo key (small cohort ids), trusted `CaseLinker-Key` (bulk export, narratives, excerpts, lifecycle data), `MCP_ACCESS_KEY` (who may connect to hosted MCP).
- **When a name leaks.** Strip it from public output first, fix the writer, migrate stored rows, report counts and case ids only.
- **Content warning** on every page and in the README: the material describes child exploitation and abuse.

---

## 14. Verification

Every claim in a PR is either verified (ran it) or asserted (read it), and labeled.

| What | Where |
|---|---|
| Unit and integration tests, 198 files in 12 folders | [`tests/`](tests/) ([map](tests/README.md)): extraction end to end from real excerpts ([`test_field_assertions.py`](tests/extraction/test_field_assertions.py)), SQLite/Postgres parity, provenance, fingerprints, SPARQL proxy policy, Oxigraph rebuild, dereferencing, grounding, collector fetchers, SHACL canary that must fail |
| Live checks | `CASELINKER_SPARQL_LIVE=1 pytest tests/api/test_sparql_live.py -q` |
| Phase 3 paired samples | Two 200-case samples (development seed 20261017, holdout seed 20261018), one seat per source, frozen ids and per-case judgments under [`scripts/verify/`](scripts/verify/); [`phase3_paired_results.py`](scripts/verify/phase_3/phase3_paired_results.py) adds Wilson intervals |
| Grounding precision | Frozen location and agency samples and holdouts with reports in [`scripts/verify/extraction/`](scripts/verify/extraction/); hint sources under 95% precision are demoted by policy file |
| Paper claims | [`scripts/verify/paper/`](scripts/verify/paper/): a registry of 64 claims from the Affordances for Harm paper, snapshot manifests and drift modes (`verify_paper.py`) |
| Corpus hygiene | [`verify_cac.py`](scripts/verify/verify_cac.py) before ingest, [`validate_case_uniqueness.py`](scripts/verify/validate_case_uniqueness.py), MCP duplicate audit tools |

Phase 3 result on the holdout: sentence finals went from 19.6% wrong to 0.8%, and 17% more ages were stored at comparable accuracy (1.0% against 0.6%). Full table in [`.github/RELEASE_v3.md`](.github/RELEASE_v3.md).

---

## 15. Repository map

```
CaseLinker/
├── src/
│   ├── main.py                        CLI: ingest → process → store → clusters
│   ├── parallel.py                    worker processes for the ingest and the graph build
│   ├── ingestion/               ingestion.py, international_text.py
│   ├── processing/              processing.py (orchestration), batching.py, merge_processing.py,
│   │   │                              case_fingerprint.py, source_url_gate.py, *_grounding.py, agency_* gates
│   │   ├── field_assertions/          assertions.py, span_gate.py, resolution.py, detectors.py, compiled_rules.py
│   │   ├── pattern/  regex extractors, assertion_patterns.py, statute_lookup.py, temporal_tags.py
│   │   └── ml/       ner_extraction.py, stanza_batches.py, stanza_cache.py, spacy_patterns.py, semantic_concepts.py,
│   │                                  llm_extraction.py, age_student.py, content_sanitization.py
│   ├── storage/                 case_storage_base.py, storage.py, storage_postgres.py, assertion_store.py, provenance.py,
│   │                                  document_store.py, fingerprint_store.py, facet_tree.py, case_storage_utils.py
│   │   ├── document_kinds/            one module per kind of PDF: pacer.py
│   │   └── court/                     facts.py, case.py, sequence.py, snippets.py, ordinary_words.txt
│   ├── linkage/                 court_links.py, districts.py, case-to-case tag links
│   ├── analysis/   analysis.py, scope.py, triage.py
│   └── visualization/           server-side timeline and filter helpers
├── run/                               main.py (FastAPI), sparql_proxy.py, deref.py, oxigraph_wake.py,
│                                      sparql_rebuild_lock.py, redis_cache.py, corpus_export.py
├── caselinker_mcp/                    server.py, client.py, sparql_tool.py, facet_local.py,
│                                      public_records.py, collector_tools.py, clean_and_validate.py
├── ontology/
│   ├── pipeline/                      features_to_cac.py, court_graph.py, graph_generate.py, provenance_export.py,
│   │                                  shacl_validation.py, oxigraph_rebuild.py, cohort_sparql.py
│   ├── pools/                         *_ids.txt, select_cases.py, big_bang.py, eval_big_bang_graphs.py
│   ├── vendor/                        pinned CAC, UCO, CASE, gUFO, OA copies (CAC_ONTOLOGY_VERSION)
│   ├── caselinker-provenance.ttl      provenance vocabulary and shapes
│   ├── graph_output/                  staging + universe/ big_bang/ analysis/ (TTL, JSON-LD, provenance)
│   ├── PACER/                         local court-record PDFs (never committed)
│   ├── platform_affordance_evidence/  q2/  q3/   research evidence indexes
│   └── docs/SPARQL.md
├── state_machines/                    evidence/, trajectories/, graphs/, coding/, theory/
├── collector/                         press and court collection suite, pacer/
├── scripts/                           README.md: what each script does and writes
│   ├── run/                           ingest_all_pdfs.sh, import_corpus_from_api.py, precompute_clusters.py,
│   │                                  reresolve_assertions.py, llm_residue_pass.py, train_*.py, backfill_*.py
│   ├── verify/                        extraction/ precision + holdouts, phase_3/, paper/ claims, verify_cac.py
│   ├── oxigraph/                      rebuild_oxigraph.py, warm_oxigraph.py
│   ├── stats/  ontology_audit/
├── visualization/                     11 HTML pages, assets/ (v4 shell, D3 viewers), questions/
├── data/                              case_studies.json, gazetteer/, agency_registry/
├── config/                            victim_age_overrides.json (human verdicts)
├── models/                            triage_bundle.joblib (tracked), translation and student bundles (local)
├── tests/                             collection/ extraction/ grounding/ graphs/ storage/ api/ mcp/ privacy/ research/
├── extensions/                        rehearsal-only readers (restitution/)
├── Procfile  setup.sh  requirements.txt  requirements-sdk.txt  config.py  .mcp.json
└── README.md  ARCHITECTURE.md  search.md  triage.md
```

---

## 16. Hand-off docs

| Doc | Owns |
|---|---|
| [`README.md`](README.md) | Product overview, install, reports, page tour, full route list |
| [`src/processing/README.md`](src/processing/README.md) | Readers, span gate, resolver rules, LLM and student passes, how to run extraction |
| [`ontology/README.md`](ontology/README.md) | Vocabulary, pins, pools, graph pipeline, w3id, regeneration |
| [`ontology/docs/SPARQL.md`](ontology/docs/SPARQL.md) | Public SPARQL protocol, named graphs, limits, errors, examples |
| [`ontology/MAPPING_PLAN.md`](ontology/MAPPING_PLAN.md) | Feature-to-CAC mapping as implemented, generated from the mapper |
| [`state_machines/README.md`](state_machines/README.md) | Court-record evidence, trajectories, graphs and datasets, AfH theory |
| [`caselinker_mcp/README.md`](caselinker_mcp/README.md) | MCP setup, transports, keys, graph workflow |
| [`caselinker_mcp/tool_registry.md`](caselinker_mcp/tool_registry.md) | Every tool, backend, READ vs WRITE, host split |
| [`collector/README.md`](collector/README.md) | Collecting a new source, quality gates, court records |
| [`collector/PRESS_RELEASE_COLLECTION.md`](collector/PRESS_RELEASE_COLLECTION.md) | Extractors, DOJ API behavior, troubleshooting |
| [`search.md`](search.md) | Which discovery surface answers which question |
| [`triage.md`](triage.md) | Rule layer, model, evaluation, live paste contract |
| `config/victim_age_overrides.README.md` | Local file (not in git): human verdicts and how to apply them |
| [`.github/RELEASE_v1.md`](.github/RELEASE_v1.md) … [`RELEASE_v4.md`](.github/RELEASE_v4.md) | What each phase shipped and measured |
| [`scripts/verify/paper/claims.md`](scripts/verify/paper/claims.md) | Registered paper claims |

---

## 17. How it got here

| When | Milestone |
|---|---|
| Jan 2026 | Design document and layer templates |
| Feb 2026 | Prototype: 47 Arizona ICAC cases, regex extraction, tag linking, D3 views, Railway. **Phase 1** and [Report #1](https://arxiv.org/pdf/2603.18020) |
| Mar 2026 | NCMEC CyberTipline data, Stanza NER merged with patterns, PostgreSQL, locations and map, facet-tree search |
| Apr 2026 | Texas AG and GBI feeds, 2,000 cases, random-forest triage, technology landscape, first case studies |
| May 2026 | 50 sources and 5,000 cases, verification scripts, first CAC knowledge graphs, platform-harm framework |
| Jun 2026 | MCP server over stdio, SSE and Streamable HTTP; PACER framework; state machines and L\*; CourtListener fetch; paper verification suite |
| Jul 2026 | **Phase 2**: 7,426 cases, Platform Harm Dashboard (Q1), lifecycles (Q2), interventions (Q3), 37 read-only MCP tools |
| Aug 2026 | Contributor provenance capture and claim-snapshot drift (PRs #6, #7); public SPARQL on Oxigraph; 41 PACER investigations as 297 CASE-UCO graphs |
| Sep 2026 | Ontology & Graphs explorer, LLM-assisted SPARQL, 10,000 cases. **Phase 2.5**: 10,282 cases, PyMuPDF ingest, crash course. Collector MCP tools, international sources with local translation, duplicate-URL gate |
| Oct 2026 | **Phase 3**: four-layer extractor with span gate and `resolve_v3.0`, provenance graphs, w3id IRIs with dereferencing, content-locked case ids, Census and CDE grounding, snapshot freshness disclosure. 10,711 cases, 131,332 features |
| Nov 2026 | Six new sources (Metro Nashville PD, Louisiana SP, Ocean County Prosecutor, Kentucky AG, Maricopa County Attorney, Sacramento SO) for 76 total. **Phase 4**: declared terms in case graphs, evidence linked to quotes, prior convictions per defendant, PACER rebuilt from machine-coded court records, repair-and-expand MCP. Full re-ingest, SQLite, graph and SPARQL rebuild. 10,802 cases, 231,988 features |

Research outputs: five technical reports (listed in the [README](README.md#technical-reports)) and the companion paper *Affordances for Harm* ([DOI](https://doi.org/10.5281/zenodo.21347781)), whose questions CaseLinker was built to answer.
