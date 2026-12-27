**CaseLinker Phase 5** makes CaseLinker **installable**, **consistent** and **citable**. `pip install caselinker` runs the pipeline, site and MCP server on your own machine. A 3-hour run processed 14,564 case reports from 76 sources into ontology-conformant knowledge graphs. Case ids are frozen, so a citation keeps pointing at the same record. A record linking engine connects separate releases about the same court case. Phase 5 is the last phase before CaseLinker 1.0.

## Highlights

- **Installable.** `pip install caselinker` collects, processes, stores, graphs and analyzes case reports. `caselinker serve` runs the site, and `caselinker-mcp` runs the MCP server.
- **Consistent.** The same deterministic pipeline ran over every case, with records and graphs that can be reproduced from source PDFs.
- **Record linking, a first look.** Releases that share a federal district and docket number link as the same proceeding.
- **Investigative steps and supervision.** Search warrants, device seizures, forensic exams and supervised release terms are extracted, stored and mapped to the CAC ontology.
- **Frozen case ids.** Each case mints a fingerprint from its release text and fingerprints lock case ids.
- **3,762 new cases** from U.S. Attorney's Offices, 1,135 of them from districts the corpus covered thinly.
- **Corpus.** **14,564** cases, **345,254** features, **76** sources, **9,656,491** quads.

----

## Phase 5 in detail

### One package, six layers

CaseLinker is now a Python package with one module per layer ([#124](https://github.com/mrinaalr/CaseLinker/pull/124)): aggregate, process, store, graph, analyze and visualize. Each layer runs alone or hands its output to the next ([#138](https://github.com/mrinaalr/CaseLinker/pull/138)).

```bash
pip install caselinker

caselinker process report.pdf --out cases.json
caselinker analyze schema --db cases.db
caselinker analyze sql --db cases.db "SELECT COUNT(*) AS n FROM cases"

pip install 'caselinker[web]' && caselinker serve
pip install 'caselinker[mcp]' && caselinker-mcp
```

| Command | What it does |
|---|---|
| `aggregate` | Writes one PDF and a provenance sidecar for a source |
| `process` | Reads a PDF into case records |
| `store` | Writes case records to a database |
| `graph`, `graph-load` | Writes CASE/UCO/CAC graphs, then loads them into Oxigraph |
| `analyze` | Schema, automated analysis, read-only SQL and SPARQL ([#145](https://github.com/mrinaalr/CaseLinker/pull/145)) |
| `serve` | The API and site on localhost, starting from an empty database ([#146](https://github.com/mrinaalr/CaseLinker/pull/146)) |
| `propose`, `review` | Submits a public case report URL for the corpus, then a maintainer approves or rejects it |

`caselinker graph` exits 1 and prints the id of every case whose graph failed ([#144](https://github.com/mrinaalr/CaseLinker/pull/144)).

### Extraction

- **Investigative steps** ([#119](https://github.com/mrinaalr/CaseLinker/pull/119)). Search warrants, device seizures and forensic exams are stored as `investigative_steps` with the quote that states them.
- **Supervised release** ([#119](https://github.com/mrinaalr/CaseLinker/pull/119)). The imposed term is stored as the release states it, and a lifetime term is stored as `life`. A statutory ceiling ("faces up to") is not a term.
- **CyberTips** ([#161](https://github.com/mrinaalr/CaseLinker/pull/161)). Tips that were "reported", and tips that led police, detectives, officers or authorities to an account or address, are now extracted.
- **Platform moves** ([#117](https://github.com/mrinaalr/CaseLinker/pull/117)). A stated move ("from Snapchat to Telegram") is stored as a transition, with a direction. `get_platform_transitions` returns each one. Two platforms named in the same release are not automatically a transition.
- **Labels and dates** ([#102](https://github.com/mrinaalr/CaseLinker/pull/102)). Charges in the Project Safe Childhood footer no longer count as the case's charges, and year-only dates are no longer stored as January 1.

### Graphs

Every case graph is rebuilt from the new extraction. All 14,564 pass SHACL validation, and each links to its provenance graph.

- **Steps and supervision** are typed with declared CAC classes, so SPARQL finds every case the database holds. For device seizures that is 1,788 cases, up from 500.
- **Multi-defendant cases, evidence volume and admission themes** reach case graphs, and a charge that names a conspiracy adds one `ConspiracyToCommitCSA` event ([#116](https://github.com/mrinaalr/CaseLinker/pull/116)).
- **Generic platform tags** ("social media", "chat") are kept apart from named platforms ([#104](https://github.com/mrinaalr/CaseLinker/pull/104)).

### Fidelity

- **Values.** Ages, sentences and other quoted values are checked against the exact words they came from, and dropped when unsupported.
- **Graphs.** SHACL evidence shapes fail an age, sentence, CyberTip or reporter node that has no quote behind it.
- **Changes.** `run_gate` replays a code change over stored cases and lists every case it moves, before and after.

> [!NOTE]
> CaseLinker aims for fidelity against case records and does **not** publish a corpus-wide F1. Release formats differ across agencies and over time, so a score on one labelled sample may not hold for the next batch. CaseLinker opts to store values only when the evidence supports it, and disputed values stay in review.

**Tests.** 1,792 tests cover extraction, graphs, the API, MCP, privacy and court records, and all of them pass. They live in [`tests/`](https://github.com/mrinaalr/CaseLinker/tree/main/tests) and run with `pytest`.

### Record linking

An indictment and the sentencing that follows it are two releases and two case ids. The linking engine compares records and labels each pair ([#166](https://github.com/mrinaalr/CaseLinker/pull/166)).

| Label | Meaning |
|---|---|
| `same_proceeding` | Both records name the same federal district and the same docket number |
| `possible_link` | The pair scores above the 99th percentile of non-matching pairs |
| `non_link` | Everything else |

- **Method.** Fellegi–Sunter weights on district, stage, charge family, agency, sentence and docket, fit on half of the docket groups and scored once on the other half. Names are not an input.
- **Result.** On the rebuilt corpus, 48 docket groups give 50 known pairs. With the docket hidden, 23 of 25 held-out pairs reach `possible_link`. With the district hidden too, 0 of 25 do, so a possible link rests on shared districts.
- **Records stay separate.** The engine reads the database and writes nothing. The MCP tool `record_links` returns the candidates for one case.

### Stable case ids

Each id is locked to a fingerprint of its release text, and the id map is carried across every re-ingest. All 10,802 Phase 4 cases keep their ids.

### Corpus

- **3,762 new cases** from U.S. Attorney's Office press releases ([#168](https://github.com/mrinaalr/CaseLinker/pull/168)). 3,574 involve defendants new to the corpus. The other 188 add a new stage of the case for a defendant already present.
- **District harvesting.** `harvest_doj_press.py --district` collects from named U.S. Attorney districts. 30 thinly covered districts gained 1,135 cases, led by Northern Ohio (226), Central California (111), Eastern Oklahoma (84) and Eastern Michigan (74).
- **Runs on a laptop.** The whole corpus rebuilds on a MacBook Air (M4, 16 GB), with no GPU server and no LLM.

| Step | In | Out | Time |
|---|---|---|---|
| Extract | 88 PDFs | 14,564 cases in SQLite | **1 h 48 min** |
| Build graphs | 14,564 cases | 14,564 case graphs, each with a provenance graph | **44 min** |
| **Total** | | | **2 h 32 min** |

### Queries, tools, and processing

- **Errors are clear.** A SPARQL query the store cancels returns 504 ([#163](https://github.com/mrinaalr/CaseLinker/pull/163)), a failed case-summary read returns 503 ([#153](https://github.com/mrinaalr/CaseLinker/pull/153)), and `get_knowledge_graph` lists the valid pools when presented with an unknown one ([#152](https://github.com/mrinaalr/CaseLinker/pull/152)).
- **Class lookup** returns only the investigations that contain the class. Before, one match could return every case ([#160](https://github.com/mrinaalr/CaseLinker/pull/160)).
- **Investigation types** include every label a case carries, so an undercover case that began with a CyberTip counts under both ([#140](https://github.com/mrinaalr/CaseLinker/pull/140)).
- **Extensions.** Twelve new readers were built through the MCP server's repair-and-expand tools and rehearsed on every stored case ([#119](https://github.com/mrinaalr/CaseLinker/pull/119)).
- **Sources** is searchable by agency name, site or short label, with tab to complete ([#115](https://github.com/mrinaalr/CaseLinker/pull/115)).
- **NER progress** shows during ingest ([#170](https://github.com/mrinaalr/CaseLinker/pull/170)).
- **Tool count:** 64 local, 48 hosted.

## Changed

| Phase 4 | Phase 5 |
|---|---|
| Clone and run `setup.sh` | `pip install caselinker`; cloning still works |
| `src/Processing Layer/` and the other layer folders | `src/processing/`, `src/storage/` and `src/linkage/`, imported as `caselinker.*` |
| Provisional case ids | Frozen ids, unchanged from Phase 4 |
| Releases about the same court case sat apart | `record_links` finds them by district and docket number |
| 132,676 features | 345,254 features. Phase 5 counts more fields and skips "unknown" values, so the two totals are not comparable |
| `/visualization` on the Phase 4 evidence | Live corpus by default, AfH 2.0 at `?release=afh2.0` |

## Data & Ethics

- Records come from public, redacted sources (ICAC reports, NCMEC materials, DOJ CEOS and State AG press releases, federal PACER filings).
- UMass Amherst HRPO Determination **#7668**: no identifiable private information under 45 CFR 46.102(e)(1), (4).

## Citation

> Ramachandran, M. (2026). *CaseLinker: An Open-Source System for Cross-Case Analysis of Internet Crimes Against Children Reports* (Version 5.0) [Computer software]. https://doi.org/10.5281/zenodo.18743600

## Links

- **Live demo:** https://caselinker.up.railway.app/
- **PyPI:** https://pypi.org/project/caselinker/
- ***Affordances for Harm*:** [10.5281/zenodo.21347780](https://doi.org/10.5281/zenodo.21347780)
- **Phase 4:** [10.5281/zenodo.24387447](https://doi.org/10.5281/zenodo.24387447)
- **Phase 3:** [10.5281/zenodo.23461974](https://doi.org/10.5281/zenodo.23461974)
- **Phase 2.5:** [10.5281/zenodo.22803051](https://doi.org/10.5281/zenodo.22803051)
- **Phase 2:** [10.5281/zenodo.21348119](https://doi.org/10.5281/zenodo.21348119)
- **Research site:** https://end-child-exploitation.com/

## Pull requests

Merged in Phase 5: [#102](https://github.com/mrinaalr/CaseLinker/pull/102), [#104](https://github.com/mrinaalr/CaseLinker/pull/104), [#105](https://github.com/mrinaalr/CaseLinker/pull/105), [#109](https://github.com/mrinaalr/CaseLinker/pull/109), [#110](https://github.com/mrinaalr/CaseLinker/pull/110), [#111](https://github.com/mrinaalr/CaseLinker/pull/111), [#112](https://github.com/mrinaalr/CaseLinker/pull/112), [#115](https://github.com/mrinaalr/CaseLinker/pull/115), [#116](https://github.com/mrinaalr/CaseLinker/pull/116), [#117](https://github.com/mrinaalr/CaseLinker/pull/117), [#119](https://github.com/mrinaalr/CaseLinker/pull/119), [#124](https://github.com/mrinaalr/CaseLinker/pull/124), [#132](https://github.com/mrinaalr/CaseLinker/pull/132), [#133](https://github.com/mrinaalr/CaseLinker/pull/133), [#134](https://github.com/mrinaalr/CaseLinker/pull/134), [#135](https://github.com/mrinaalr/CaseLinker/pull/135), [#136](https://github.com/mrinaalr/CaseLinker/pull/136), [#138](https://github.com/mrinaalr/CaseLinker/pull/138), [#139](https://github.com/mrinaalr/CaseLinker/pull/139), [#140](https://github.com/mrinaalr/CaseLinker/pull/140), [#144](https://github.com/mrinaalr/CaseLinker/pull/144), [#145](https://github.com/mrinaalr/CaseLinker/pull/145), [#146](https://github.com/mrinaalr/CaseLinker/pull/146), [#151](https://github.com/mrinaalr/CaseLinker/pull/151), [#152](https://github.com/mrinaalr/CaseLinker/pull/152), [#153](https://github.com/mrinaalr/CaseLinker/pull/153), [#160](https://github.com/mrinaalr/CaseLinker/pull/160), [#161](https://github.com/mrinaalr/CaseLinker/pull/161), [#163](https://github.com/mrinaalr/CaseLinker/pull/163), [#164](https://github.com/mrinaalr/CaseLinker/pull/164), [#166](https://github.com/mrinaalr/CaseLinker/pull/166), [#168](https://github.com/mrinaalr/CaseLinker/pull/168), [#169](https://github.com/mrinaalr/CaseLinker/pull/169), [#170](https://github.com/mrinaalr/CaseLinker/pull/170).

## Acknowledgements

Phase 5 merged contributions from [@amisavaliya](https://github.com/amisavaliya) ([#170](https://github.com/mrinaalr/CaseLinker/pull/170)), [@Hadikashif456](https://github.com/Hadikashif456) ([#144](https://github.com/mrinaalr/CaseLinker/pull/144)), [@jay23606](https://github.com/jay23606) ([#163](https://github.com/mrinaalr/CaseLinker/pull/163)), [@radouane-tamouss](https://github.com/radouane-tamouss) ([#153](https://github.com/mrinaalr/CaseLinker/pull/153), [#160](https://github.com/mrinaalr/CaseLinker/pull/160), [#161](https://github.com/mrinaalr/CaseLinker/pull/161)), [@Tejaa11](https://github.com/Tejaa11) ([#152](https://github.com/mrinaalr/CaseLinker/pull/152)) and [@Daronely](https://github.com/Daronely) ([#151](https://github.com/mrinaalr/CaseLinker/pull/151)). Thank you!
