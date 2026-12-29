# CaseLinker Ontology

CaseLinker maps each extracted case into a **CASE / UCO / CAC** knowledge graph: typed investigations, events, platforms, agencies, victim and offender roles, charges, and outcomes. The live store is public SPARQL. This directory is the mapping code, the graphs, the research evidence, and the docs.

| | |
|---|---|
| Live SPARQL | [`https://caselinker.up.railway.app/sparql`](https://caselinker.up.railway.app/sparql) |
| Protocol, limits, errors, example queries | **[docs/SPARQL.md](docs/SPARQL.md)** |
| OpenAPI | [`/docs`](https://caselinker.up.railway.app/docs) (`GET\|POST /sparql`) |
| Graph explorer | [`/patterns`](https://caselinker.up.railway.app/patterns) (nav: **Ontology & Graphs**; alias `/patterns/graph`) |
| SDK MCP consumer | [CASE/UCO SDK v1.34.0](https://github.com/vulnmaster/CASE-UCO-SDK/releases/tag/v1.34.0) `execute_sparql_query` |
| Mapping (as implemented) | [MAPPING_PLAN.md](MAPPING_PLAN.md) |
| Mapper | [features_to_cac.py](pipeline/features_to_cac.py) |

The repo README keeps the one-page method summary. This file is the working documentation for the graphs.

## Vocabulary

The [CAC Ontology](https://github.com/Project-VIC-International/CAC-Ontology) (Crimes Against Children, Project VIC) is the investigation vocabulary. It sits on the Linux Foundation [Cyber Domain Ontology](https://cyberdomainontology.org/) stack: [UCO](https://unifiedcyberontology.org/) (identity, role, core) and [CASE](https://caseontology.org/). CaseLinker does not invent predicates; it binds extracted features to CAC classes and UCO types so the same SPARQL and SHACL tools used in forensic workflows apply here.

All 97 CAC v3.1.0 modules and shapes, UCO 1.5.0, CASE 1.5.0, gUFO 1.0.0 and the W3C Web Annotation vocabulary are vendored byte-for-byte in [`vendor/`](vendor/); the pins are recorded in [`CAC_ONTOLOGY_VERSION`](CAC_ONTOLOGY_VERSION). Every term a graph uses must be declared there or in `caselinker-provenance.ttl` (`term_resolution.py`, `tests/graphs/test_term_resolution.py`). Override the search path with `CAC_ONTOLOGY_DIR` (directory containing `cacontology-core-shapes.ttl`); otherwise the mapper uses these pinned files. Missing or empty shapes raise; validation never reports `conforms=True` with zero shapes loaded. Bindings and class lookup: [CASE/UCO SDK](https://github.com/vulnmaster/CASE-UCO-SDK) with `CASE_UCO_EXTENSIONS=cac`.

**Prefixes used in instance graphs** (full list and SPARQL preamble: [docs/SPARQL.md](docs/SPARQL.md#namespaces)):

```
cac:          https://cacontology.projectvic.org#
cac-core:     https://cacontology.projectvic.org/core#
cac-plat:     https://cacontology.projectvic.org/platforms#
cac-legal:    https://cacontology.projectvic.org/legal-outcomes#
uco-identity: https://ontology.unifiedcyberontology.org/uco/identity/
uco-role:     https://ontology.unifiedcyberontology.org/uco/role/
```

Instance IRIs are `https://w3id.org/caselinker/resource/{case|platform|agency}/…`. Each case is a **named graph** at `https://w3id.org/caselinker/resource/case/{case_id}`. Its provenance graph is `https://w3id.org/caselinker/resource/case/{case_id}/provenance`. `dcterms:identifier` on `cac:CACInvestigation` is the CaseLinker case id. The public application, including SPARQL, stays at `https://caselinker.up.railway.app/`. CAC, CASE, and UCO namespaces are unchanged. Provenance terms are `https://w3id.org/caselinker/ns/provenance#` (vocabulary document: [`caselinker-provenance.ttl`](caselinker-provenance.ttl), version 3.1).

### w3id.org

Persistent IRIs under `https://w3id.org/caselinker/` are registered with [perma-id/w3id.org](https://github.com/perma-id/w3id.org/pull/6927), merged 2026-10-20. The registered file is [`w3id-caselinker.htaccess`](w3id-caselinker.htaccess) → `ids/caselinker/.htaccess` in that repo (their docroot is `ids/`). It answers **303 See Other** and keeps the path, so a case IRI redirects to `GET /resource/…` on the live app (HTML, Turtle, or JSON-LD). The vocabulary IRI `…/ns/provenance` redirects to `GET /ns/provenance`.

## What a case graph contains

```mermaid
flowchart LR
  inv["cac:CACInvestigation"]
  phase["cac-core:Phase"]
  event["cac-core:Event"]
  plat["cac-plat:* Platform"]
  agency["cac-multi / cac-tf Agency"]
  vRole["cac:VictimRole"]
  oRole["cac:OffenderRole"]
  person["uco-identity:Person"]
  charge["cac-legal:CriminalCharge"]
  proc["cac-legal:LegalProceeding"]

  inv -->|hasPhase / currentPhase| phase
  inv -->|hasStep| event
  inv -->|involvesAgency| agency
  inv -->|uco-core:object| person
  inv -->|uco-core:object| plat
  event -->|usesChannel, one event only| plat
  vRole -->|participatesInEvent, one event only| event
  oRole -->|participatesInEvent, one event only| event
  person -->|Has_Role relationship| vRole
  person -->|Has_Role relationship| oRole
  proc -->|hasCharge| charge
  inv -->|hasStep| proc
```

Typical triples: investigation metadata (`dcterms:source`, `dcterms:created`, `dcterms:date` at the precision stored), current prosecution phase, offense events (`cac:hasStep`), the case's people and platforms as `uco-core:object` of the investigation (`cac:usesChannel` and `cac:participatesInEvent` only when the case has one event), victim/offender/defendant roles played by those `Person` nodes through `Has_Role` relationships, ages as `AgeAtTimeSituation`, the CyberTip report and who sent it (`uco-core:object`, `hotlines:reportedBy`), and legal outcomes when the press release supports them. Every term is declared in `vendor/` (`tests/graphs/test_term_resolution.py`); nothing is added to satisfy a SHACL shape (`shacl_validation.py`). Mapping rules and unmappable gaps: [MAPPING_PLAN.md](MAPPING_PLAN.md).

Example files: [`graph_output/nj_ag_2017_001.ttl`](graph_output/nj_ag_2017_001.ttl) (Turtle) and the matching `.jsonld`.

## Pipeline

```mermaid
flowchart TD
  db["Case features in SQLite / PostgreSQL"]
  map["features_to_cac.CaseToCAC.map_case"]
  rdf["Per-case Turtle + JSON-LD"]
  shacl["pyshacl vs cacontology-*-shapes.ttl"]
  pools["Copy into universe / big_bang / analysis"]
  nq["oxigraph_rebuild N-Quads"]
  ox["Oxigraph --union-default-graph"]
  sparql["Public SPARQL endpoint"]
  viz["/patterns + /api/ontology/*"]
  mcp["MCP case2cac → session graph"]

  db --> map --> rdf --> shacl
  rdf --> pools
  rdf --> nq --> ox --> sparql
  pools --> viz
  db --> mcp
```

1. **Features** — already extracted (platforms, topics, investigation signals, prosecution outcomes).
2. **Map** — [`features_to_cac.py`](pipeline/features_to_cac.py) (`CaseToCAC.map_case`). Batch wrapper: [`graph_generate.py`](pipeline/graph_generate.py).
3. **Emit** — `{case_id}.ttl` + `{case_id}.jsonld` under [`graph_output/`](graph_output/).
4. **Validate** — SHACL; non-conformant graphs are reported (`validate()` / `validate_shacl=True`).
5. **Serve** — Oxigraph bulk reload into an empty store ([`oxigraph_rebuild.py`](pipeline/oxigraph_rebuild.py), [`scripts/oxigraph/rebuild_oxigraph.py`](../scripts/oxigraph/rebuild_oxigraph.py)). Query policy (LIMIT / Update / SERVICE): [`run/sparql_proxy.py`](../run/sparql_proxy.py). HTTP route: [`run/main.py`](../run/main.py) `GET|POST /sparql`.

Rebuild is remap-and-overwrite, not incremental. Platform/agency extra facts can vary by batch order ([issue #10](https://github.com/mrinaalr/CaseLinker/issues/10)).

How to query the live store, including GET vs POST, `VALUES` + `LIMIT` ordering, and error codes: **[docs/SPARQL.md](docs/SPARQL.md)**.

## Graph pools

The live Oxigraph store holds **14,564** press-release and **347** court case graphs (`cac:CACInvestigation`, one named graph per case), a provenance graph for each, **82** PACER graphs of the state machines, and the pacer-v2 release graph: **29,905** named graphs and about **9.9 million** quads. The live corpus is **14,564 case reports** and **347 court cases** and **348,821 extracted features**. Separately, each released PACER case has an evidence graph and, where it has any, a trajectory and an observation graph under `urn:caselinker:pacer:<case_id>:…` (see [docs/SPARQL.md](docs/SPARQL.md#pacer-graphs)). Ontology & Graphs **Find/load/compare** uses the full staging set (`pool=full`, max **2000** graphs merged at once). Big Bang / Universe / Analysis remain secret merge modes over locked subsets (`*_ids.txt`).

| Pool | ID list | Folder | Used by |
|---|---|---|---|
| Full mapped corpus | all sqlite IDs | `graph_output/*.ttl` (staging) | Oxigraph / SPARQL + `/patterns` Find/load (`pool=full`, max 2000 merge) |
| Universe | [`universe_ids.txt`](pools/universe_ids.txt) (3,713) | `graph_output/universe/` | `/patterns` secret Universe |
| Big Bang | [`big_bang_ids.txt`](pools/big_bang_ids.txt) (1,000) | `graph_output/big_bang/` | `/patterns` Big Bang |
| Analysis | [`analysis_ids.txt`](pools/analysis_ids.txt) (119) | `graph_output/analysis/` | MCP / research cohorts |
| Compare | [`selected_200_ids.txt`](pools/selected_200_ids.txt) (200) | subset of universe | `/patterns` compare chips |

Canonical TTL for Oxigraph: **universe > staging > big_bang > analysis** (first match wins). Merged viz JSON: [`merge_graph_cache.py`](pipeline/merge_graph_cache.py) (`GET /api/ontology/merged?pool=…`).

Static files are public: `/ontology/graph_output/{pool}/{case_id}.ttl|.jsonld`.

## Code map

| Path | Role |
|---|---|
| [`features_to_cac.py`](pipeline/features_to_cac.py) | Feature dict → rdflib graph; SHACL validate; CLI for one case |
| [`court_graph.py`](pipeline/court_graph.py) | What a court case adds: filings, what each states, links to its press cases |
| [`graph_generate.py`](pipeline/graph_generate.py) | Batch generate TTL/JSON-LD; builds in several processes, `--workers N` sets how many |
| [`graph_utils.py`](pipeline/graph_utils.py) | Shared RDF helpers |
| [`oxigraph_rebuild.py`](pipeline/oxigraph_rebuild.py) | Canonical TTL → named-graph N-Quads |
| [`merge_graph_cache.py`](pipeline/merge_graph_cache.py) | Merged node lists for Patterns |
| [`select_cases.py`](pools/select_cases.py) | Stratified / compare-set selection |
| [`big_bang.py`](pools/big_bang.py) / [`eval_big_bang_graphs.py`](pools/eval_big_bang_graphs.py) | Bridge-dense subset + SHACL eval |
| [`noise_filter.py`](pipeline/noise_filter.py) | Noise / false-positive filter used by mapping |
| [`platform_affordance_evidence/`](platform_affordance_evidence/) [`q2/`](q2/) [`q3/`](q3/) | Research evidence (see below) |
| [`PACER/`](PACER/) | PACER docket → lifecycle facts (feeds `/lifecycle`) |
| [`docs/SPARQL.md`](docs/SPARQL.md) | Public SPARQL 1.1 API |
| [`caselinker-provenance.ttl`](caselinker-provenance.ttl) | Provenance vocabulary (`w3id.org/caselinker/ns/provenance`) |
| [`w3id-caselinker.htaccess`](w3id-caselinker.htaccess) | Registered as `ids/caselinker/.htaccess` at perma-id/w3id.org |
| [`MAPPING_PLAN.md`](MAPPING_PLAN.md) | Feature-to-CAC mapping as implemented (generated by `pipeline/mapping_table.py`) |

## Research questions (Q1–Q3)

The graphs exist so these questions can be asked at corpus scale, not only in SQL.

| | Question | Evidence |
|---|---|---|
| **Q1** | What about a platform (affordance / surface / harm) made exploitation possible? | [`platform_affordance_evidence/`](platform_affordance_evidence/) — [`platform_affordance_evidence.json`](platform_affordance_evidence/platform_affordance_evidence.json), [`platform_affordance_evidence_table.md`](platform_affordance_evidence/platform_affordance_evidence_table.md) |
| **Q2** | What does offending and enforcement look like across offense subsets? | [`q2/`](q2/) — [`q2_lifecycle.json`](q2/q2_lifecycle.json), [`q2_lifecycle_table.md`](q2/q2_lifecycle_table.md) |
| **Q3** | Where can technology or enforcement intervene? | [`q3/`](q3/) — [`q3_interventions.json`](q3/q3_interventions.json), [`q3_intervention_table.md`](q3/q3_intervention_table.md) |

Rebuild tables: `python3 ontology/platform_affordance_evidence/platform_affordance_evidence.py` (same pattern for q2/q3). Narrative pages: `/patterns/questions/q01`–`q03`.

## Court cases

A court case read from PACER or RECAP filings is mapped by the same pipeline as a press case and served the same way: `https://w3id.org/caselinker/resource/case/pacer_…`, with a provenance graph beside it. It adds a node per filing and a relationship to every press case about the same prosecution, so a walk goes from a release to its indictment and judgment and back. Queries: [docs/SPARQL.md](docs/SPARQL.md#court-cases).

## PACER and lifecycle

[`PACER/`](PACER/) is the local store of public federal court records (PDFs, never committed). [`state_machines/`](../state_machines/README.md) codes them into evidence bundles, emits CASE/UCO/CAC graphs with the CASE-UCO SDK and serves each case as `urn:caselinker:pacer:<case_id>:evidence`, `:trajectories` and, where the dataset has them, `:observations`; the same dataset feeds `/lifecycle`. They are a **coded overlay** on 30 of the records, not a substitute for the case graphs.

## MCP (on-demand cohorts)

`sparql_query` runs SPARQL 1.1 Query against the published store, a local Oxigraph, or a local `.nq` file. Session CAC graphs are a separate path, built from case IDs:

`filter_cases_by_tags` / `get_cohort_members` → `case2cac` → `graph_summarize` / `graph_compare_cohorts` → `export_case_graph_ttl` (optional write into `graph_output/analysis/`).

See [`caselinker_mcp/README.md`](../caselinker_mcp/README.md). curl and the CASE/UCO SDK tool `execute_sparql_query` also query the published store ([docs/SPARQL.md](docs/SPARQL.md)).

## Regenerate locally

```bash
# Map all DB ids → graph_output/*.ttl + *.jsonld (SHACL on), in several processes. A stopped run continues from done.txt
python3 ontology/pipeline/graph_generate.py

# Build the N-Quads for a reload; the load runs in the web service after a volume wipe (docs/SPARQL.md#reloading-the-store)
python3 scripts/oxigraph/rebuild_oxigraph.py --output caselinker.nq.gz --no-load
```

One-off: `python3 ontology/pipeline/features_to_cac.py <case_id>`. Live SPARQL tests: `CASELINKER_SPARQL_LIVE=1 pytest tests/api/test_sparql_live.py -q`. Proxy unit tests: `pytest tests/api/test_sparql_proxy.py tests/graphs/test_oxigraph_rebuild.py -q`.

## External references

- [Affordances for Harm (AfH)](https://doi.org/10.5281/zenodo.21347781)
- [CAC Ontology](https://github.com/Project-VIC-International/CAC-Ontology)
- [CASE](https://github.com/casework/CASE) · [UCO](https://github.com/ucoProject/UCO) · [Project VIC](https://projectvic.org/)
- [CASE/UCO SDK](https://github.com/vulnmaster/CASE-UCO-SDK) (v1.34.0, pinned in `SDK_VERSION`)
- [Oxigraph](https://github.com/oxigraph/oxigraph) (SPARQL 1.1 store)
