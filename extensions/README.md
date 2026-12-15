# Extensions

Extensions allow CaseLinker to read new fields. Developers and agents can propose new readers, then rehearse and evaluate them on stored text. See [Repair and expand](../caselinker_mcp/README.md#repair-and-expand) for the MCP tools that build and benchmark them.

| Tool | Does |
|---|---|
| `scaffold_extension` | Writes `extensions/<name>/` |
| `run_gate(extension=…)` | Runs it on a frozen sample of stored cases; reports what the gate keeps and which cases it would move |
| `profile_new_source(path, extension=…)` | Runs it on a new document |

Results live in those reports. Adopting an extension into ingest, or storing its field, is a maintainer decision.

`search_warrant`, `device_seizure`, and `forensic_exam` are stored as `investigative_steps`. Imposed `supervised_release` terms, including a lifetime term, are stored as `supervised_release`. The copies under `extensions/` are the rehearsal that those readers were measured with. Ingest uses the detectors in `src/processing/pattern/assertion_patterns.py`.

| Extension | Field | Type | Kinds | Roles |
|---|---|---|---|---|
| [`restitution`](restitution/) | `restitution` | `money` | `press_release` | `ordered`, `exposure` |
| [`search_warrant`](search_warrant/) | `search_warrant` | `literal` | `press_release` | `stated` |
| [`device_seizure`](device_seizure/) | `device_seizure` | `literal` | `press_release` | `stated` |
| [`forensic_exam`](forensic_exam/) | `forensic_exam` | `literal` | `press_release` | `stated` |
| [`prison_term`](prison_term/) | `prison_term` | `duration` | `press_release` | `imposed` |
| [`supervised_release`](supervised_release/) | `supervised_release` | `duration` | `press_release` | `imposed` |
| [`lifetime_supervision`](lifetime_supervision/) | `lifetime_supervision` | `literal` | `press_release` | `imposed` |
| [`fine_imposed`](fine_imposed/) | `fine_imposed` | `money` | `press_release` | `imposed` |
| [`special_assessment`](special_assessment/) | `special_assessment` | `money` | `press_release` | `imposed` |
| [`registration_ordered`](registration_ordered/) | `registration_ordered` | `literal` | `press_release` | `ordered` |
| [`extradition`](extradition/) | `extradition` | `literal` | `press_release` | `stated` |
| [`detention_pending`](detention_pending/) | `detention_pending` | `literal` | `press_release` | `stated` |
| [`forfeiture_ordered`](forfeiture_ordered/) | `forfeiture_ordered` | `literal` | `press_release` | `ordered` |

## Contract

`extensions/<name>/extension.py`:

```python
DOCUMENT_KINDS = ("press_release",)   # press_release, pacer, investigative_note, cybertip
FIELDS = {"restitution": "money"}     # new fields only: number, money, duration, literal

def detect_restitution(ctx):          # every detect_* is a detector; ctx.text, ctx.doc_kind, ctx.case_id
    return [{"field": "restitution", "role": "ordered",
             "span_start": s, "span_end": e, "confidence": 0.8}]
```

- The span is the value. The gate reads it from the span and ignores any `value`.
- `FIELDS` and `DOCUMENT_KINDS` are literals; they are parsed, not imported.
- `age`, `sentence`, `investigation_type` stay out of `FIELDS` and go through the core span gate.

`test_extension.py` runs a made-up `SAMPLE` and asserts the kept spans, values and roles. No real text, no names.

## Test

```bash
DATABASE_URL='' .venv/bin/python -m pytest -q extensions/<name>/test_extension.py
```

A gate pass lists the cases a change moves; reading them is the review. Add a row to the table with each extension.
