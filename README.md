# CaseLinker

[![PyPI](https://img.shields.io/pypi/v/caselinker?color=red&style=flat)](https://pypi.org/project/caselinker/) [![cac ontology](https://img.shields.io/badge/cac%20ontology-featured-ff7a1a?labelColor=0f172a)](https://site.cacontology.projectvic.org/caselinker) [![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.18743600.svg)](https://doi.org/10.5281/zenodo.18743600)

**CaseLinker** is a project designed to group and visualize **statistical** and **contextual** information from cases involving Internet Crimes Against Children.

## Live Demo

**Try the latest version online:** [https://caselinker.up.railway.app/](https://caselinker.up.railway.app/)

The live release includes all features and a processed case corpus from publicly available ICAC / NCMEC / DOJ / State Attorneys General press materials and federal court filings. The processed corpus holds **14,564 case reports**, **347 court cases**, **348,821 extracted features**, **4,000+ distinct law-enforcement agencies**, and ***52 online platforms*** across **76** sources. Each court case is linked to the press release about it, and **322** were found by searching RECAP for the case behind a release ([how court filings are read](https://github.com/mrinaalr/CaseLinker/blob/main/ARCHITECTURE.md#court-filings)). Per-source coverage is on the in-app **Sources** page. These reports summarize investigations, arrests, and prosecutions, redacted for public release. All data was already in the public domain. CaseLinker received a Not Human Subjects Research determination from the University of Massachusetts Amherst Human Research Protection Office (HRPO Determination #7668); this research does not involve identifiable private information under federal regulations [45 CFR 46.102(e)(1), (4)].

## Technical Reports

- **Report #1: [CaseLinker: An Open-Source System for Cross-Case Analysis of Internet Crimes Against Children Reports](https://arxiv.org/pdf/2603.18020)** - Initial technical report documenting the prototype architecture, deterministic extraction pipeline, and evaluation baseline on 47 cases.
- **Report #2: [Interpretable ML Approaches for Analyzing Internet Crimes Against Children Reports](https://mrinaalr.github.io/website/CaseLinker-%20Interpretable%20ML%20Approaches%20for%20Analyzing%20Internet%20Crimes%20Against%20Children%20Reports.pdf)** - Second report covering NER integration, dataset expansion to 207 cases, and emerging patterns from the expanded dataset including the distributed network of 215 law enforcement organizations.
- **Report #3: [5 Sources, 500 Cases, and Scaling Considerations](https://mrinaalr.github.io/website/Scaling.pdf)** - Third report covering the addition of 3 new sources, facet-tree search, and data utility.
- **Report #4: [Framework for Retrospective Analysis and Case Studies of Internet Crimes Against Children Across U.S. Task Forces](https://mrinaalr.github.io/website/Framework.pdf)** - Fourth report establishing a replicable and extensible case study methodology: four-era framework (2010-2026), stratified sampling across eras, a five-dimension case study structure, and the legal and ethical grounding for the analysis.
- **Report #5: [Painting the Landscape of Internet Crimes Against Children with Interpretive Tooling](https://mrinaalr.github.io/website/PaintingTheLandscapeOfInternetCrimesAgainstChildrenWithInterpretiveTooling.html)** - Fifth and final report: a ten-page visual briefing on sixteen years of U.S. ICAC enforcement, presenting the extraction and analysis framework, 20 case studies across four eras, and aggregate findings across 5,000+ cases.

## Motivation

This project was motivated by challenges I encountered with understanding ICAC cases, including:

- **Fragmented data sources**: Cases are scattered across numerous organizations, states, and agencies
- **Cross-case analysis**: Identifying patterns, similarities, and connections between cases becomes challenging without a unified system, even when cases share common characteristics such as offense patterns, platforms, and offender demographics
- **Limitations in trend analysis**: Analyzing the evolution of online exploitation, the mediums in which it occurs, and recurring case topics
- **Manual review limits**: The difficulty of reviewing thousands of case reports, retaining relevant details, and drawing meaningful inferences across them

CaseLinker aims to address these challenges by serving as a tool for case analysis, enabling researchers, law enforcement, and advocacy organizations to better understand how these cases unfold and the broader ICAC landscape.

## Emphasis

- **Robust feature extraction** from case narratives, with explainability for clusters and analysis
- **Clustering and linking** cases based on shared characteristics such as victim context, platforms used, and law enforcement actions
- **Visualization**, with particular attention to tasteful presentation of case content, and pattern analysis across investigations

## System Architecture

CaseLinker follows a modular, layered architecture:

1. **Aggregate**: Collect each source's records into one PDF and a provenance sidecar
2. **Structure**: Turn those PDFs into case records and graphs
   - **extract**: Parse the PDFs and return a table of source text
   - **process**: Extract features, assign comparison values, and fill the case schema
   - **store**: PostgreSQL (production) / SQLite (local development)
   - **graph**: Write each case as a CASE/UCO/CAC graph and load the corpus into Oxigraph
3. **Analyze**: Case comparison, similarity detection, automated grouping, triage, and insights
4. **Visualize**: The site, API, and MCP tools (Analysis, Graph, Explore, State machines, Affordances, Search, Audit, Sources)

## Installation

### Option 1: Use Live Demo (Recommended for Quick Testing)

**No installation required.** Visit the live deployment:

- **Live Application**: [https://caselinker.up.railway.app](https://caselinker.up.railway.app)

The live version includes all features and a processed case corpus. Created for quick testing and demonstrations.

### Option 2: Install the Pipeline

```bash
pip install caselinker

caselinker process report.pdf
caselinker analyze schema --db cases.db
caselinker analyze auto --db cases.db
caselinker analyze sql --db cases.db "SELECT COUNT(*) AS n FROM cases"
```

`analyze` prints JSON and does not write the database. `sparql` needs the Oxigraph URL (`caselinker analyze sparql --oxigraph-url http://127.0.0.1:7878 'SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }'`).

```bash
pip install 'caselinker[web]'
caselinker serve
```

`serve` listens on 127.0.0.1:8000 and opens `~/.caselinker/serve.db`, which starts empty. It does not read this checkout's database or a hosted one. Railway still starts `run/main.py` with `HOST` and `PORT`.

```bash
pip install 'caselinker[mcp]'
caselinker-mcp
```

`caselinker-mcp` calls `http://127.0.0.1:8000` unless `CASELINKER_API_URL` is set. Set that to `https://caselinker.up.railway.app` to use the hosted site.

### Option 3: Local Setup (Works Out of the Box)

```bash
# Clone the repository
git clone https://github.com/mrinaalr/CaseLinker.git
cd CaseLinker

# Run setup script (creates venv and installs dependencies)
./setup.sh

# Activate virtual environment
source .venv/bin/activate

# Start the main application
python3 run/main.py
```

Then open your browser to:

- **Home**: http://localhost:8000/
- **Analysis** (question → SPARQL → answers → evidence): http://localhost:8000/analysis
- **Graph** (load, compare and query case graphs): http://localhost:8000/patterns
- **Explore** (walk the w3id IRIs): http://localhost:8000/explore
- **State machines**: http://localhost:8000/lifecycle
- **Affordances**: http://localhost:8000/visualization
- **Search**: http://localhost:8000/search
- **Audit**: http://localhost:8000/audit
- **Sources**: http://localhost:8000/sources
- **Under the hood**: http://localhost:8000/under-the-hood
- **Crash course**: http://localhost:8000/crash-course
- **API documentation**: http://localhost:8000/docs

**Database:**

- **Production (Railway)**: PostgreSQL with encrypted connections and managed backups
- **Local Development**: SQLite (`caselinker.db`) - created automatically when running locally, initially empty

### **What a fresh clone includes** (works with an empty DB):

| Included | Path | Local use |
|-------|------|-----------|
| Ontology case graphs (~14k+ expressed via CASE/UCO/CAC) | `ontology/graph_output/` | `/patterns`, `/api/ontology/*` |
| PACER court-record graphs (CASE/UCO/CAC, emitted with the CASE-UCO SDK) | `state_machines/data/<release>/` | `/sparql`, `/api/ontology/pacer` |
| Documented trajectories and AfH sets | `state_machines/data/<release>/` | `/lifecycle`, `/api/lifecycle/analysis` |
| Triage model bundle | `models/triage_bundle.joblib` | `/api/triage-live`, `/api/triage-model-corpus` |

**Reproduce the local corpus DB** (two options):

1. **Trusted API export** (full production corpus in one shot) — request a `CaseLinker-Key` at **mramachandra@umass.edu**, then:

```bash
source .venv/bin/activate
export CASELINKER_KEY='your-trusted-key'
python3 scripts/run/import_corpus_from_api.py
python3 run/main.py
```

2. **PDF ingest** (build from public data you collect; see [Process Your Own Data](#process-your-own-data) below):

```bash
source .venv/bin/activate
python3 src/main.py "path/to/your/file.pdf"

# or, after placing multiple PDFs in the repo root:

./scripts/run/ingest_all_pdfs.sh
python3 run/main.py
```

You can process additional PDFs to add more cases to the database.

## Usage

### ⚠️ Important: Data Content and Warning

**CaseLinker processes publicly available case reports and related records for research, analytical, and investigative workflow purposes.**

**While all source materials are drawn from public reports, content involves descriptions of child exploitation, abuse, or other disturbing criminal case details that may be difficult to read.**

**Please proceed with awareness of the sensitive nature of the material and use the project responsibly for research, academic, or authorized analytical purposes.**

## Entry Points

1. `src/main.py` - **CLI Tool for Processing PDFs**
   - Processes PDF files to extract and store cases in the database
   - Run this when you want to add new cases from PDF files
   - Extracts text, identifies sources, splits cases, extracts features, and stores them
   - Pre-computes clusters after storing new cases
2. `run/main.py` - **Main application**
   - Starts the web server that serves the visualization interface and API
   - Run this to access the web interface and visualizations
   - Uses pre-computed clusters on startup for fast performance
   - Provides REST API endpoints for case data, analysis, and statistics
3. `caselinker_mcp/server.py` - **MCP server for agents and operators**
   - **Local stdio:** **65 tools** (corpus + free RECAP/DOJ search + full collector READ/WRITE + local duplicate audit + record links + repair-and-expand). Collector WRITE writes JSON/PDFs under `collector_output/` on your machine
   - **Railway hosted MCP:** **49 tools** — same corpus and READ surface. Collector WRITE, local duplicate audit, record links, and repair-and-expand are not registered (no ephemeral-disk side effects). Use local MCP or the `collector/` CLI to harvest PDFs.
   - Reach out for private mcp.json keys and review `caselinker_mcp/README.md` and `caselinker_mcp/tool_registry.md` for setup, auth, and the full catalog
4. `caselinker` - **Layer commands**
   - `caselinker aggregate --url-file urls.txt --out-dir collector_output`
   - `caselinker process path/to/file.pdf`
   - `caselinker store cases.json --db cases.db`
   - `caselinker graph --db cases.db --out-dir graphs case_id`
   - `caselinker graph-load --oxigraph-url http://127.0.0.1:7878 graphs/case.nq`
   - `caselinker propose <url>`
   - `caselinker review`

**Typical use case:**

1. First, populate the database with processed PDFs or request a trusted API key
2. Then, start the web server with `run/main.py` to view and analyze cases
3. Optionally, connect an MCP client (Cursor, Claude Desktop, or any MCP-compatible host) via **stdio**, **SSE**, or **Streamable HTTP**
4. Optionally, propose public case reports upstream with `caselinker propose <url>` (see [Adding Cases](#adding-cases))

## Process Your Own Data

**The local database starts empty.** To populate CaseLinker with cases, collect PDFs, then run them through the extractor.

### Collecting PDFs

Visit the **Sources** page for agency links and what is already in the corpus: [live](https://caselinker.up.railway.app/sources) or `/sources` locally ([http://localhost:8000/sources](http://localhost:8000/sources)).

Processed sources include:

- **ICAC task forces / regional units** — Arizona ICAC, Silicon Valley ICAC, South Florida ICAC, NOVA-DC ICAC, plus ICAC-tagged feeds from state and local newsrooms
- **State Attorneys General / state DOJs** — e.g. Texas, Illinois, Pennsylvania, New Jersey, Florida, Ohio, Washington, Oregon, Utah, New Mexico, Mississippi, Louisiana, South Carolina, Hawaii, Vermont, Rhode Island, Delaware, Montana, South Dakota, Wisconsin, Idaho, Kentucky
- **State police / investigative bureaus** — e.g. Michigan SP, New York SP, TBI, GBI, NC SBI, Kentucky SP, Nebraska SP, Wyoming DCI, Iowa DCI, ALEA, Maryland SP, Minnesota BCA, Arkansas DPS, Louisiana SP
- **Local police / sheriffs / prosecutors** — e.g. LAPD, SJPD, SDPD, SPD, LVMPD, CSPD, Anchorage PD, Metro Nashville PD; Fresno / Osceola / Washoe / Sedgwick / Sacramento sheriffs; Cook County State's Attorney; Ocean County (NJ) Prosecutor; Maricopa County (AZ) Attorney
- **NCMEC** — public case summaries and CyberTipline-related publications
- **Federal** — DOJ CEOS (incl. 2002–2008 archives); ICE/HSI; CBP; NCIS; Army CID; AF OSI; USSS; U.S. Marshals Service
- **International** — Australian Federal Police; Queensland Police; Brazil Federal Police; Europol; UK NCA; New Zealand DIA; Police Scotland; Philippines NBI; Alberta ALERT ICE; An Garda Síochána

The **collector suite** (`collector/`) turns press releases into standardized, merged PDFs, either from a listing page or from the DOJ News API:

```mermaid
flowchart LR
  L["Listing / search page"] --> F["fetch_source_urls.py"]
  F --> R["resolve_press_urls.py"]
  API["DOJ News API<br/>title term"] --> H["harvest_doj_press.py"]
  H --> R
  R --> P["build_press_pdf.py<br/>→ merged PDF"]
  P --> D["src/main.py<br/>→ database"]
```

For federal cases, `collector/pacer/releases2recap.py` finds the court case behind each stored release and saves its free RECAP filings, inside CourtListener's request limits. `collector/pacer/cases2records.py` collects one docket (paid PACER with `--charge-pacer` only). Court files stay on your machine.

> Agents can orchestrate the same steps (`harvest_doj_press_topic`, `resolve_press_urls`, `build_press_pdf`, `search_courtlistener`, …) over MCP.

Full workflow and flags: **[collector/README.md](https://github.com/mrinaalr/CaseLinker/blob/main/collector/README.md)** / **[PRESS_RELEASE_COLLECTION.md](https://github.com/mrinaalr/CaseLinker/blob/main/collector/PRESS_RELEASE_COLLECTION.md)**.

### Extracting Cases

The system will:

1. Extract text from each PDF
2. Identify organization name from filename (AZICAC, NCMEC, etc.)
3. Batch cases, extract features, assign case IDs
4. Store all cases in the local SQLite database
5. Pre-compute clusters for fast visualization

**Single PDF:**

```bash
source .venv/bin/activate

python3 src/main.py "path/to/your/file.pdf"
```

**Multiple PDFs:**

```bash
python3 src/main.py "2011 Cases and Arrests – AZICAC.ORG.pdf" "2020 Reports" "2024-media-coverage-cybertipline-success-stories.pdf"
```

**All PDFs under the repo** (e.g. after a fresh DB wipe):

```bash
./scripts/run/ingest_all_pdfs.sh

# Skip NCMEC/DOJ on first pass if you want state feeds first:

./scripts/run/ingest_all_pdfs.sh --no-aggregate
```

**Court filings** (PACER / RECAP) take the same commands. They are recognized by their first page, grouped into one case per prosecution, read by rules, and linked to the press release about it. The database keeps the values and short passages with names withheld, never the filing ([naming your files](https://github.com/mrinaalr/CaseLinker/blob/main/src/processing/README.md#court-filings)).

Each press case runs through the four-layer extractor. Every layer writes its own assertion, the span gate checks each value against its source text, and `resolve_v3.0` stores only what the evidence supports. The optional local LLM adjudicates disputed extractions, quoting its source and never finalizing alone.

```mermaid
flowchart LR
  T["Case text<br/>press release"] --> SP["Surface patterns<br/>regex · token patterns"]
  T --> DP["Dependency parse<br/>spaCy grammar"]
  T --> NER["Stanza NER<br/>entities"]
  SP & DP & NER --> G["Span gate<br/>needs a passage"]
  G --> RES["Resolver<br/>evidence-family vote"]
  RES -- "open mentions" --> LLM["Local LLM<br/>optional fourth witness"]
  LLM -- "quoted evidence" --> G
  RES -.->|"proposed rules, human-approved"| SP
  RES --> CF["Case features<br/>settled values"]
  RES --> RQ["Review queue<br/>disputed values"]
  RES --> PG["Provenance graph<br/>attribution for every value"]
```

> [!NOTE]
>
> ### Your own data source

**CaseLinker can ingest any PDF, including non-public records and documents that are not press releases.** A local run of [Extracting Cases](#extracting-cases) (on your machine) can read your own file, extract features, and write them to a local SQLite database. Search and MCP can run locally, and records in the database can be mapped to ontology-aligned graphs and loaded into Oxigraph for local SPARQL queries. CaseLinker's Railway deployment serves the public site and the *public* corpus.

You may turn a privately held source into a standardized CaseLinker PDF with `collector/build_press_pdf.py`. The script was written for DOJ News API records and website pages, and writes PDFs that are batched and ingested in this format: title, publication date, source line, and body. You can rework it so an API, private spreadsheet, or case file still comes out in a standard format.

The code is modular by design, and each layer can be extended on its own ([System Architecture](#system-architecture)). The extraction pipeline is designed for press releases and federal court filings, so it may be less accurate or leave values unknown on other documents. To tune it against your own records, you may rewrite scripts and work with an agent using **[AGENTS.md](https://github.com/mrinaalr/CaseLinker/blob/main/AGENTS.md)** and the five local **[repair and expand](https://github.com/mrinaalr/CaseLinker/blob/main/caselinker_mcp/README.md#repair-and-expand)** MCP tools (which propose new fields as extensions and evaluate extraction locally). 

For a fork or a pipeline of your own, see [Forking and extending CaseLinker](https://github.com/mrinaalr/CaseLinker/blob/main/CONTRIBUTING.md#forking-and-extending-caselinker).

## Using the Visualizations

Access the **Platform Harm Dashboard** via the [live demo](https://caselinker.up.railway.app/visualization) or locally at http://localhost:8000/visualization.

**Dashboard features**:

- **Lifecycle map**: platforms placed on six exploitation lanes (distribution, storage, communities, discovery, messaging, production)
- **Detail panel**: per-platform analysis with four tabs:
  - **Affordances** → what the medium enables
  - **Misuse Surface** → how offenders abuse those properties
  - **Harm Vectors** → victim-facing harm pathways
  - **Case Evidence** → expandable quotes from `platform_affordance_evidence.json`; links to Audit for full case review
- **Filters**: search by platform name; narrow by evidence tier

## Using Search

Access Search via the [live demo](https://caselinker.up.railway.app/search) or locally at http://localhost:8000/search

Search provides a **facet decision tree** over the stored case corpus: the server builds a deterministic partition tree from structured facets (not a precomputed file on disk). The view uses **D3.js** (SVG) to render cohort nodes and edges. You can limit tree depth, **prune** which partition dimensions apply and optionally filter allowed values per facet (extracted feature), then **click any node** (branch or leaf) to list **case IDs** in that cohort for use elsewhere (e.g. single-case visualization, manual cross-case analysis). **Download CSV** saves the cohort as a table for Excel, R or pandas: one row per case, with links to the original release and the case page. Small cohorts (fewer than three cases) have IDs gated behind a demo access key. See `src/storage/facet_tree.py` and `/api/facet-tree` for the partition order and semantics. How Search relates to SPARQL, Analysis, Graph, and MCP: **[search.md](https://github.com/mrinaalr/CaseLinker/blob/main/search.md)**.

## Using Analysis

Navigate to [analysis](https://caselinker.up.railway.app/analysis) on the live demo, or http://localhost:8000/analysis locally.

**Question → SPARQL over graph store → answers, with the passages behind them.** Pick a question or write one. A template writes the SPARQL; when no template matches, a language model drafts it and CaseLinker confirms it is read-only before it runs. The query runs against the Oxigraph DB and the answer comes back as a table of cases and values. Clicking a case id opens the passages that support each value. The SPARQL is always shown and editable, and **Open in Graph** draws the matching cases in the Graph viewer.

## Ontology & Graphs ([local](http://localhost:8000/patterns) · [live](https://caselinker.up.railway.app/patterns))

To answer ***relational*** and ***analytical*** questions at corpus scale, enforcement narratives need a representation that makes relationships between entities explicit, rather than relying solely on tabular features and regex-derived tags. Expressing case data in a **structured, graph-interoperable** format supports validation, querying, and comparison across cases. The [ontology pipeline](#pipeline-flow) maps extracted features from each case narrative onto a standard investigation vocabulary, building validated knowledge graphs as a mechanism for cross-case analysis.

### **What is an ontology:**

The [CAC Ontology](https://github.com/Project-VIC-International/CAC-Ontology) (Crimes Against Children Ontology) is a formal vocabulary developed to model the entities of a child-exploitation investigation as typed, related objects: platforms, victims, offenders, investigations, and outcomes. CAC is shepherded by [Project VIC International](https://www.projectvic.org/) and is built on the Linux Foundation's [Cyber Domain Ontology](https://cyberdomainontology.org/) stack ([UCO](https://unifiedcyberontology.org/) and [CASE](https://caseontology.org/)). CaseLinker case data is aligned to this vocabulary so graphs can be shared, validated, and queried with the same tools used in forensic and intelligence workflows.

The ontology and graph interface let us ask deeper questions into ICAC issues, beyond statistical counting and surface-level analysis. Three explored and published questions over the corpus are on [platform harm analysis](https://caselinker.up.railway.app/patterns/questions/q01), [exploitation lifecycles](https://caselinker.up.railway.app/patterns/questions/q02), and [kill-chain interventions](https://caselinker.up.railway.app/patterns/questions/q03).

### **How CaseLinker uses ontologies:**

A deterministic mapping layer translates each case's extracted features into CAC entities and relationships, emits per-case RDF graphs, validates them, and merges conformant graphs into a queryable knowledge graph.

<a id="pipeline-flow"></a>

**Pipeline flow**:

1. **CaseLinker case features** — already extracted (platforms, topics, investigation signals, prosecution outcomes).
2. **Mapping layer** — deterministic translation to CAC entities and relationships (`ontology/pipeline/graph_generate.py`).
3. **RDF emission** — per-case graphs as Turtle and JSON-LD under `ontology/graph_output/`.
4. **SHACL validation** — only conformant press-release case graphs enter the merged corpus.
5. **SPARQL-queryable corpus** — canonical per-case graphs are loaded into Oxigraph (named graph per case; union default graph) and served at `GET|POST /sparql`.

The live store holds **14,564** press-release case graphs and **347** court case graphs (`…/resource/case/{case_id}`), a provenance graph for each, **82** PACER graphs for the 30 AfH cases (30 evidence, 25 trajectory, 27 observation; `urn:caselinker:pacer:<case_id>:…`), and the `pacer-v2` release graph. That is **29,905** named graphs and about **9.9 million** quads ([state_machines/graphs](https://github.com/mrinaalr/CaseLinker/blob/main/state_machines/graphs/README.md)). Agents can also build cohort graphs on demand via MCP (`case2cac` → `graph_summarize` → `export_case_graph_ttl`), or query the live store with CaseLinker’s `sparql_query` tool or the [CASE/UCO SDK](https://github.com/vulnmaster/CASE-UCO-SDK) `execute_sparql_query` tool.

> **[Graph Interface](https://caselinker.up.railway.app/patterns)**: browse and compare case graphs, look up by CAC class / platform / agency, open PACER investigations, and explore CaseLinker data.

### **Persistent IRIs (w3id)**

Case, platform, agency, location, and provenance IRIs use `https://w3id.org/caselinker/…`. Those URLs **303** to the live app and keep the path (`/resource/…`, `/ns/provenance`). The app returns HTML for browsers, or Turtle / JSON-LD when `Accept` asks for them. The registered Apache rules are [`ontology/w3id-caselinker.htaccess`](https://github.com/mrinaalr/CaseLinker/blob/main/ontology/w3id-caselinker.htaccess) (details in [`ontology/README.md`](https://github.com/mrinaalr/CaseLinker/blob/main/ontology/README.md#w3idorg)).

### **Public SPARQL**

(`GET|POST /sparql`) — SPARQL 1.1 Query only (`SELECT`, `CONSTRUCT`, `ASK`, `DESCRIBE`). No auth. Update and `SERVICE` are rejected. Rate limit is **30/minute** per IP. If a query has no outer `LIMIT`, the proxy injects **1000**; outer `LIMIT` above **10,000** is rejected. Each case is named graph `https://w3id.org/caselinker/resource/case/{case_id}`. Its provenance graph is `https://w3id.org/caselinker/resource/case/{case_id}/provenance`. Default-graph patterns see the union. Request formats, namespaces, errors, and more examples: **[ontology/docs/SPARQL.md](https://github.com/mrinaalr/CaseLinker/blob/main/ontology/docs/SPARQL.md)**.

```bash
curl -sS -X POST 'https://caselinker.up.railway.app/sparql' \
  -H 'Content-Type: application/sparql-query' \
  -H 'Accept: application/sparql-results+json' \
  --data-binary @- <<'SPARQL'
PREFIX cac-core: <https://cacontology.projectvic.org/core#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?platform ?label (COUNT(DISTINCT ?g) AS ?cases)
WHERE {
  GRAPH ?g { ?platform a cac-core:DigitalSystemEntity ; rdfs:label ?label . }
  FILTER(STRSTARTS(STR(?g), "https://w3id.org/caselinker/resource/case/") && !STRENDS(STR(?g), "/provenance"))
}
GROUP BY ?platform ?label
ORDER BY DESC(?cases)
LIMIT 8
SPARQL
```

Full ontology documentation (vocabulary, pipeline, graph pools, Q1–Q3, PACER, code map): **[ontology/README.md](https://github.com/mrinaalr/CaseLinker/blob/main/ontology/README.md)**. Court-record evidence, trajectories and the AfH model: **[state_machines/README.md](https://github.com/mrinaalr/CaseLinker/blob/main/state_machines/README.md)**.

**References**

- [CAC Ontology repository](https://github.com/Project-VIC-International/CAC-Ontology)
- [CASE/UCO SDK with CAC bindings](https://github.com/vulnmaster/CASE-UCO-SDK)
- [CASE](https://github.com/casework/CASE)
- [UCO](https://github.com/ucoProject/UCO)
- [Project VIC International](https://projectvic.org/)

## Other Features

- **Sources Tab**: View data sources and access original case reports
- **Tag-based analysis**: Cases matching selected tags, with per-tag counts (`/api/return-tagged-cases`)
- **Triage**: Rule-based tiers plus a supervised classifier; pasted text is scored without being saved ([triage.md](https://github.com/mrinaalr/CaseLinker/blob/main/triage.md))
- **Clusters**: Pre-computed similarity groups (`/api/cluster-groups`)
- **Stats**: Coverage over the dataset, case distributions and geography (`/api/stats-detailed`, `/api/location-stats`)
- **Automated analysis**: Similarity groups, priority-ranked cases, corpus insights and patterns (`/api/automated-analysis`)
- **LLM**: Natural-language queries over case statistics (SQL-backed; rate limited on production)
- **Case Studies Tab**: Era-organized narrative case studies (`data/case_studies.json`)
- **Audit Tab**: Review extracted features case-by-case with interactive highlighting to verify extraction accuracy

## Project Structure

```
CaseLinker/
├── src/
│   ├── ingestion/                    # PDF extraction, source detection, ingest_file
│   ├── processing/                   # batching.py, processing.py, merge_processing.py
│   │   ├── document_kinds/           # What a PDF is: press release, court filing
│   │   ├── court/                    # Court filings: facts, settled case, masked passages
│   │   ├── pattern/                  # Regex / rule-based feature extraction
│   │   └── ml/                       # NER, semantic concepts, content sanitization
│   ├── storage/                      # SQLite + PostgreSQL storage, facet_tree.py
│   ├── analysis/                     # analysis.py, triage.py
│   ├── linkage/                      # same-proceeding links across stored cases; court case → press release
│   ├── visualization/                # Server-side viz helpers
│   ├── cli.py                        # caselinker command
│   ├── contracts.py                  # Required keys at each layer handoff
│   ├── gate.py                       # Bounce gate + CaseLinker signature
│   ├── pipeline.py                   # aggregate, process, store, graph as functions
│   └── main.py                       # CLI: ingest PDFs → process → store
├── run/
│   ├── main.py                       # FastAPI app: pages + REST API + /sparql + /resource
│   ├── deref.py                      # w3id resource / provenance content negotiation
│   ├── sparql_proxy.py               # SPARQL parser policy (LIMIT / Update / SERVICE)
│   ├── redis_cache.py                # Optional Redis caching (production)
│   └── auth.py                       # Access gates / keys for sensitive views
├── collector/                        # press → PDF, plus collector/pacer/ court fetch
├── scripts/                          # README.md: what each script does and writes
│   ├── oxigraph/                     # Oxigraph bulk reload, PACER N-Quads, cache warm
│   ├── stats/                        # Corpus statistics scripts
│   ├── verify/                       # Claims, uniqueness, ICAC TF alignment, triage tests
│   └── run/                          # ingest_all_pdfs.sh, import_corpus_from_api.py, clear_postgres.py, train_triage_model.py
├── visualization/                    # Static HTML (served by run/main.py); README.md maps pages → routes → APIs
│   ├── assets/                       # v4.css, v4.js (shared shell), caselinker-api.js, page scripts, cover.png
│   ├── home.html                     # /
│   ├── analysis.html                 # /analysis (question → SPARQL → answers → evidence)
│   ├── patterns-graph.html           # /patterns (+ /patterns/graph alias): graph viewer
│   ├── explore.html                  # /explore: walk w3id IRIs, provenance, passages
│   ├── lifecycle.html                # /lifecycle: state machines, court cases and AfH 2.0
│   ├── visualization.html            # /visualization: platform affordances
│   ├── search.html                   # /search (facet tree)
│   ├── audit.html                    # /audit
│   ├── sources.html                  # /sources
│   ├── under-the-hood.html           # /under-the-hood
│   ├── crash-course.html             # /crash-course
│   └── questions/                    # /patterns/questions/q01–q03
├── ontology/
│   ├── README.md                     # Ontology docs (vocabulary, pipeline, pools, w3id)
│   ├── docs/SPARQL.md                # Public SPARQL 1.1 API guide
│   ├── w3id-caselinker.htaccess      # Registered at perma-id as ids/caselinker/.htaccess
│   ├── caselinker-provenance.ttl     # Provenance vocabulary (w3id ns)
│   ├── pipeline/                     # features_to_cac.py (case → CAC RDF), graph_generate.py, oxigraph_rebuild.py
│   ├── pools/                        # *_ids.txt case pools + the scripts that select them
│   ├── platform_affordance_evidence/ q2/ q3/  # Research evidence
│   ├── PACER/                        # local court-record PDFs, never committed; the PACER cost log is tracked (fetchers live in collector/pacer/)
│   └── graph_output/                 # staging + universe/ + big_bang/ + analysis/
├── state_machines/                   # Court-record evidence, trajectories, graphs, AfH theory
│   ├── evidence/                     # Bundle schema, codebook, validator
│   ├── trajectories/                 # Documented order, chains, affordance levels, AfH sets, /lifecycle payload
│   ├── graphs/                       # CASE/UCO/CAC emission, SHACL, releases
│   ├── coding/                       # Double coding, agreement, adjudication
│   └── theory/                       # Transition systems (AfH Appendix X)
├── caselinker_mcp/                   # MCP server (65 local / 49 Railway; corpus + collector + RECAP)
│   ├── server.py                     # MCPServer (mcp 2.x) entry point
│   ├── collector_tools.py            # Collector wrappers (WRITE local-only)
│   ├── public_records.py             # DOJ API + CourtListener/RECAP READ
│   ├── README.md                     # Hosted auth, Cursor config, graph workflow
│   └── tool_registry.md              # Full tool catalog (READ vs WRITE)
├── tests/                            # 12 area folders; README.md: how to run, gate tier
├── extensions/                       # Rehearsal-only readers for run_gate (restitution/)
├── models/                           # triage_bundle.joblib (optional; /api/triage-live)
├── data/                             # case_studies.json (served by /api/case-studies)
├── pyproject.toml                    # caselinker package (pip install caselinker)
├── setup.sh
├── requirements.txt                  # Core deps
├── requirements-sdk.txt              # Heavy local stack: NER/ML, translation, CASE-UCO SDK
├── config.py
├── caselinker.db                     # SQLite (local; created on first ingest)
├── triage.md                         # Triage rules and model docs
├── search.md                         # Search / facets vs SPARQL / MCP discovery map
├── Procfile                          # Railway / Heroku start command
└── ARCHITECTURE.md                   # System map: layers, data flow, diagrams, hand-off docs

```

## Case Schema & Feature Extraction

Each case includes structured features extracted from case narratives:

### **Regex extraction**

- **Perpetrator**: Age(s), registered sex offender status, gender when stated; flags for multi-defendant operations
- **Victim**: Age ranges, count when explicitly stated in victim-clause phrasing, gender after validation
- **Relationship**: Kin and role labels (father, mother, parent, sibling, teacher, coach, stranger, etc.); unknown when not stated
- **Platforms**: Named apps and surfaces — social, messaging, gaming, file hosting, livestreaming, early-era chat, Gen AI tools when cited. `online`, `internet`, `social media`, and `chat` are extracted and kept on the affordance map. They are generic tags, not named platforms: cluster rankings, event channels, and app queries leave them out.
- **Technology signals** (stored separately from the platform list): investigation tooling (PhotoDNA, hash matching, CyberTipline language), anonymization (Tor, dark web, cryptocurrency), P2P clients
- **Prosecution**: Charge phrases with counts, booking stage (arrest through sentenced), jail mentions
- **Evidence volume**: Image, video, storage, and message counts when quantified in text
- **Investigation**: Non-exclusive types — proactive, reactive, online, undercover, or unknown; agencies from pattern matching plus Stanza NER. CyberTipline-origin only when the tip is about this case
- **Prior record**: Earlier conviction, registration and supervision per defendant, with the count and year the release states (`prior_history`)

### **Pattern-based classification**

- **Case topics**: production, possession, distribution, trafficking, csam, ai_csam, sextortion, hands_on vs online_only, family vs stranger, international, multi_state, project_safe_childhood
- **Severity indicators**: infant, very_young, under_12, sexual_abuse; multiple_perpetrators when more than one offender age is stored
- **Severity phrases**: dangerous, stated, told, continue, attacked, out_of_control, attracted — used in priority scoring

### **ML enrichment**

Stanza NER adds organizations and locations, and supplies person and number spans for age resolution. A spaCy dependency parse records which noun an age hangs on. Semantic sentence scoring stores concept scores; grooming may add a severity tag, and a strong possession score may add the possession topic. Production, AI-CSAM, and sextortion stay regex-only. Most concept scores are kept for analysis. An optional local LLM (`CASELINKER_LLM=1`, Ollama `qwen3:8b`) sharpens what the rules leave open, adjudicating matters the deterministic layers could not settle.

### **Field assertions and resolution**

Regex, spaCy, Stanza, statute lookup, temporal tags, an optional LLM, and human overrides each write their own assertion. A span gate and `resolve_v3.0` decide what becomes a final; disagreements stay in review. MCP: `get_case_assertions`, `get_field_disagreements`.

How the readers, the gate, and the resolver fit together in **[src/processing/README.md](https://github.com/mrinaalr/CaseLinker/blob/main/src/processing/README.md)**.

### **Clustering & storage**

- **Comparison values**: Normalized vectors (platforms, demographics, investigation, evidence, topics, severity, date) for similarity and pre-computed clusters
- **Agency pathways**: Federal vs state/local splits where inferable from narrative context
- **Preserved data**: Raw narrative, source organization, source URL when present, source publication date from formatted PDFs, timestamps

## API Endpoints

Corpus reads take `scope=all` (default; a release and its court case count once), `press` or `pacer`.

- `GET /` - Home page
- `GET /api/corpus` - Full sqlite rebuild (localhost or `CaseLinker-Key` in `CASELINKER_TRUSTED_KEYS`). One JSON object of table rows. `scripts/run/import_corpus_from_api.py` calls this.
- `GET /api/cases` - Case list export (localhost or `CaseLinker-Key` in `CASELINKER_TRUSTED_KEYS`)
- `GET /api/cases-summaries-chunk` - Public paginated summaries (`offset`, `limit` ≤ 500); UI loads the full timeline via many small responses, not one bulk JSON
- `POST /api/cases-summaries-by-ids` - Public batched summaries (max 500 ids per request, more is a 400) for cluster membership and similar flows; `not_found` lists ids that match no case
- `GET /api/cases/{case_id}` - Single case. Public responses omit `raw_data` and `case_text` and serve the release as `case_text_redacted` with every person masked; localhost and trusted keys get the raw text
- `GET /api/case-count` - Total case count (public, rate limited)
- `GET /api/sources-stats` - Per-source case counts, first and last year, and per-year counts for every stored source key, plus corpus totals and `source_count` (public, cached; drives the Sources page)
- `GET /api/case-ids-by-filter` - Case IDs matching filter query params (public, rate limited)
- `GET /api/tags` - Distinct tag values across the corpus (public, rate limited)
- `POST /api/tag-threader` - Tag co-occurrence threading analysis (public, rate limited)
- `GET /visualization` - Platform Harm Dashboard (Q1 affordance-misuse-harm analysis, tiered evidence, manual platform analysis)
- `GET /api/platform-affordance-evidence` - platform affordance evidence index or per-platform cohort (`platform`, optional `tier`, optional `require_fresh=true`)
- `GET /search` - Facet decision tree over stored cases (D3); prune filters; cohort case IDs via API
- `GET /lifecycle` - State machines: court cases as dated offenses and legal stages, the AfH 2.0 trajectories, and the AfH model (public HTML; payload embedded server-side)
- `GET /api/lifecycle/cases` - The page payload, `source=afh` (default) or `court`: events, roles, dates, standing, sources; no quotes or names (trusted `CaseLinker-Key` or localhost)
- `GET /api/lifecycle/analysis` - Chains, unordered pairs, Aff(c), H(c), ψ and the coverage identity (trusted key or localhost)
- `GET /analysis` - Analysis page: question → SPARQL over graph store → answers, with the passages behind them (templates, or Groq-written read-only SPARQL when no template matches)
- `GET /api/facet-tree` - Build facet tree JSON (`max_depth`, optional prune query params)
- `GET /api/facet-distinct` - Distinct primary-bucket values per facet (for Search prune UI)
- `POST /api/facet-cohort-members` - Case IDs for a facet path (same prune semantics as tree; small cohorts gated)
- `POST /api/cohort-sparql` - One-row-per-case SPARQL (source, platforms, agencies, phase, steps, charges, sentences) for a list of case ids (public, rate limited; does not reveal gated cohorts)
- `GET /patterns` — Ontology & Graphs explorer (CAC force graph + lookup; research below the fold)
- `GET /patterns/graph` — same page (alias)
- `GET /patterns/questions/{question_id}` — Q01–Q03 findings pages
- `GET /api/ontology/cases` — graph pool catalog (`pool=compare|full|all|universe|analysis`; metadata only)
- `GET /api/ontology/merged` — pre-merged flat nodes for a pool (public, cached; not `full`)
- `GET /api/ontology/lookup` — find cases across full staging (`pool=full` default, max 2000); class/platform/agency/case text
- `GET /api/ontology/pacer` — the PACER dataset manifest (cases, named graphs, review mode)
- `POST /api/ontology/cache/warm` — rebuild/warm merged-graph cache (`pool=compare|all|universe|analysis|both`)
- `GET /ontology/graph_output/{case_id}.jsonld|.ttl` — staging (full corpus); also `{pool}/{case_id}…` for universe/big_bang/analysis
- `GET /ontology/platform-affordance-evidence/*`, `/ontology/q2/*`, `/ontology/q3/*`, `/ontology/question_data/*` — platform affordance evidence and Q2–Q3 evidence JSON
- `GET /ontology/q_results.json` — aggregated question results when present
- `GET|POST /sparql` — SPARQL 1.1 over CASE/UCO/CAC graphs (public, 30/min; [SPARQL.md](https://github.com/mrinaalr/CaseLinker/blob/main/ontology/docs/SPARQL.md))
- `GET /mcp/sse` — MCP SSE transport (requires `Authorization: Bearer <MCP_ACCESS_KEY>`)
- `GET|POST /mcp-http/` — MCP Streamable HTTP transport (same auth)
- `GET /api/triage-eval` - Stratified train/test metrics on live cases (same pipeline as `scripts/verify/test_triage.py`)
- `GET /api/triage-model-corpus` - Saved bundle predictions over live DB; optional `facet_constraints` JSON query param (rate limited)
- `POST /api/triage-live` - Classify pasted batch text in memory only; requires bundle; no persistence
- `GET /sources` - Sources page: registry of record sets with live per-source counts from `/api/sources-stats`
- `GET /api/case-studies` - Case study content document (eras, studies, default form URL)
- `GET /api/case-studies/notes/{case_id}` - Community notes for a study id
- `POST /api/case-studies/notes/{case_id}` - Append a community note (rate limited)
- `POST /api/proposals` - Proposal intake: URL + signature only, no files (off unless `PROPOSALS_ENABLED`; reviewed, never auto-approved)
- `GET /audit` - Data audit page for reviewing extracted features case-by-case
- `GET /api/automated-analysis` - Run automated analysis (case grouping, triage, insights)
- `POST /api/return-tagged-cases` - Get cases matching selected tags (intersection logic)
- `GET /api/stats` - Get case statistics (total cases, extracted features count, sources)
- `GET /api/stats-detailed` - Detailed corpus statistics (public, rate limited)
- `GET /api/location-stats` - Location/geography aggregates (public, rate limited)
- `GET /api/wording` - What releases and court filings call CSAM: documents and mentions per wording (public, rate limited)
- `GET /api/technology-revolver` - Technology-by-era data keyed by era buckets (public, rate limited)
- `GET /api/cluster-groups` - Pre-computed similarity cluster groups (public, rate limited)
- `GET /under-the-hood` - Architecture/methodology page
- `GET /crash-course` - Crash course (atlas + slides); linked from Under the Hood
- `POST /api/llm/chat` - LLM chat endpoint (public; per-IP daily cap, exempt for localhost/trusted key)
- `POST /api/cache/clear` - Clear server caches (rate limited 10/hour)
- `GET /api` - API info root; `GET /healthz` - health check
- `GET /docs` - Interactive API documentation

## Technology Stack

- **Backend**: Python 3.12+, FastAPI, Uvicorn
- **Data Processing**: Pandas, NumPy
- **PDF Processing**: PyMuPDF (primary), pdfplumber (layout fallback)
- **Database**: PostgreSQL (production) / SQLite (local development)
  - Production: Railway PostgreSQL with encrypted connections
  - Local: SQLite database auto-created on first run
- **Visualization**: D3.js, HTML/CSS/JavaScript
- **ML/NER**: 
  - spaCy dependency parser, Stanza NER, and an optional local LLM (Ollama `qwen3:8b`)
  - Semantic concept scoring (grooming, possession, AI-generated CSAM language, and related themes) merged into case topics and severity where thresholds are met
  - **Supervised triage (experimental)**: scikit-learn random forest or decision tree; labels from rule-based priority scores; `joblib` bundle loaded at inference time
- **Ontology & Graphs**: RDFLib, pySHACL, Oxigraph (SPARQL)
- **Caching**: in-process memory, optional Redis (`REDIS_URL`) on production
- **Agents**: MCP server (`mcp` 2.x) over stdio, SSE, and Streamable HTTP
- **Architecture**: Modular 4-layer pipeline

## Deployment

CaseLinker can be deployed to cloud platforms for public access. The app includes a `Procfile` for deployment to Railway, Heroku, and similar platforms. The SPARQL proxy reads `OXIGRAPH_URL` (private Oxigraph base URL). After regenerating case graphs, reload the store with `python3 scripts/oxigraph/rebuild_oxigraph.py` (wholesale overwrite, not incremental). Optional Redis (`REDIS_URL`) backs the server caches (facet trees, merged graphs, source aggregates); without it the app caches in memory.

## Sources and Ethics

- **Public Data Only**: CaseLinker's corpus contains cases from publicly available sources (ICAC Task Forces Cases and Arrests, NCMEC CyberTipline Success Stories, DOJ CEOS Press Releases, and State Attorneys General's Office Press Releases). These reports are publicly available, summarize investigations, arrests, and case details, and are redacted for public release. All data was already in the public domain. This project received a determination from the University of Massachusetts Amherst Human Research Protection Office (HRPO Determination #7668); this research does not contain identifiable private information under federal regulations [45 CFR 46.102(e)(1), (4)].
- **See** `/sources` **page for full disclaimer regarding data usage**

## Adding Cases

```bash
caselinker propose <url>
```

- **Local**: CaseLinker fetches the public case report, builds the case graph on your machine, and signs it.
- **Bounce gate**: Only public, relevant, valid cases pass. Everything else bounces with a named reason.
- **Verified**: CaseLinker rebuilds the case from the same URL and checks the signature, and every case is reviewed before it joins the corpus.

## Contributing

Anyone can contribute to CaseLinker. The roadmap, conventions, and how to send a change are in **[CONTRIBUTING.md](https://github.com/mrinaalr/CaseLinker/blob/main/CONTRIBUTING.md)**.