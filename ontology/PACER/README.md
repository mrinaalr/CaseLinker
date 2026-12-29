# PACER source documents (local only)

This folder is where the PACER court records live on a researcher's machine: the PDFs fetched by [`collector/pacer/`](../../collector/pacer/) (`cases2records.py`, `corpus2pacer.py`). They are **not** in git. Only this README and the cost log, `BULK_FOLDER/pacer_cost.csv`, are tracked.

| What | Where |
|---|---|
| Source PDFs and their page text | here, and in `local/pacer_text/<case_id>/` (both gitignored) |
| Court cases in the database, read by rules | `document_*` tables ([`src/processing/README.md`](../../src/processing/README.md#court-filings)); free filings collected by `releases2recap.py` go to `local/recap/` |
| Records outside the AfH release | `EXTERNAL/` (kept, not coded; for example a case with no press record) |
| Coded evidence, derived trajectories, CASE/UCO/CAC graphs | [`state_machines/`](../../state_machines/README.md); releases in `state_machines/data/<release_id>/` |
| Court-case graphs in the SPARQL store | `https://w3id.org/caselinker/resource/case/pacer_…` |
| Coded graphs in the SPARQL store | named graphs `urn:caselinker:pacer:<case_id>:evidence`, `…:trajectories` and, where the release has them, `…:observations` |

Keep a checksummed backup of the PDFs somewhere access-controlled: they are the evidence every coded event cites.
