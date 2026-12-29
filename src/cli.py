"""The caselinker command. Each subcommand calls one layer function."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _version() -> str:
    try:
        return version("caselinker")
    except PackageNotFoundError:
        return "(not installed)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="caselinker")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    commands = parser.add_subparsers(dest="command", required=True)

    aggregate = commands.add_parser("aggregate", help="Write one PDF and a provenance sidecar for a source")
    aggregate.add_argument("--url-file", required=True)
    aggregate.add_argument("--out-dir", required=True)
    aggregate.add_argument("--out-name", default="collected.pdf")

    process = commands.add_parser("process", help="Read one PDF and print the case ids")
    process.add_argument("pdf")
    process.add_argument("--out", default="", help="Write the case records as JSON for store")

    store = commands.add_parser("store", help="Write a JSON list of cases into the named database")
    store.add_argument("cases_json")
    store.add_argument("--db", required=True)

    graph = commands.add_parser("graph", help="Write case graphs under --out-dir")
    graph.add_argument("--db", required=True)
    graph.add_argument("--out-dir", required=True)
    graph.add_argument("case_ids", nargs="+")

    load = commands.add_parser("graph-load", help="Load N-Quads into the named Oxigraph")
    load.add_argument("--oxigraph-url", required=True)
    load.add_argument("nq", nargs="+")

    propose = commands.add_parser("propose", help="Sign a public case report URL and submit it")
    propose.add_argument("url")

    review = commands.add_parser("review", help="List or decide pending proposals")
    review.add_argument("--approve", type=int, default=None)
    review.add_argument("--reject", type=int, default=None)
    review.add_argument("--out-dir", default="")

    analyze = commands.add_parser("analyze", help="Read-only schema, analysis, SQL, or SPARQL as JSON")
    modes = analyze.add_subparsers(dest="analyze_command", required=True)

    schema = modes.add_parser("schema", help="SQLite tables and columns, and Oxigraph classes when given")
    schema.add_argument("--db", required=True)
    schema.add_argument("--oxigraph-url", default="")

    auto = modes.add_parser("auto", help="Automated analysis, or tag threading with --tags category:tag")
    auto.add_argument("--db", required=True)
    auto.add_argument("--tags", action="append", default=[])
    auto.add_argument("--scope", choices=("all", "press", "pacer"), default="all", help="Press releases and court cases, or one of them")

    said = modes.add_parser("wording", help="What documents call child sexual abuse material, and how often")
    said.add_argument("--db", required=True)

    sql = modes.add_parser("sql", help="One read-only SELECT")
    sql.add_argument("--db", required=True)
    sql.add_argument("query", nargs="?", default="")
    sql.add_argument("--file", default="")

    sparql = modes.add_parser("sparql", help="One SELECT or ASK against an Oxigraph")
    sparql.add_argument("--oxigraph-url", required=True)
    sparql.add_argument("query", nargs="?", default="")
    sparql.add_argument("--file", default="")

    serve = commands.add_parser("serve", help="API on 127.0.0.1:8000 with an empty local database")
    serve.add_argument("--db", default="", help="SQLite file to create or open. Default: ~/.caselinker/serve.db")
    serve.add_argument("--port", type=int, default=8000)
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # print ? for what the terminal cannot show
    args = build_parser().parse_args(argv)
    if args.command == "aggregate":
        from caselinker.pipeline import collect

        result = collect(args.url_file, args.out_dir, out_name=args.out_name)
        print(result["pdf"])
        return 0
    if args.command == "process":
        from caselinker.pipeline import process

        if not Path(args.pdf).is_file():
            print(f"File not found: {args.pdf}", file=sys.stderr)
            return 1
        try:
            cases = process(args.pdf)
        except Exception as exc:
            print(f"Cannot process {args.pdf}: {exc}", file=sys.stderr)
            return 1
        if args.out:
            Path(args.out).write_text(
                json.dumps(cases, ensure_ascii=False),
                encoding="utf-8",
            )
        print(len(cases))
        for case in cases:
            print(case.get("id"))
            if case.get("filings"):
                types = ", ".join(filing["doc_type"] for filing in case["filings"])
                print(f"  {len(case['filings'])} filing(s): {types}", file=sys.stderr)
        if args.out:
            print(args.out)
        return 0
    if args.command == "store":
        from caselinker.pipeline import store

        if not Path(args.cases_json).is_file():
            print(f"File not found: {args.cases_json}", file=sys.stderr)
            return 1
        cases = json.loads(Path(args.cases_json).read_text(encoding="utf-8"))
        print(store(cases, args.db))
        return 0
    if args.command == "graph":
        from caselinker.graphs.graph_generate import graph

        if not Path(args.db).is_file():
            print(f"Database not found: {args.db}", file=sys.stderr)
            return 1
        result = graph(args.case_ids, Path(args.out_dir), db_path=Path(args.db))
        print(len(result["generated"]))
        if result.get("nquads"):
            print(result["nquads"])
        failed = result["failed"]
        for failure in failed:
            print(f"FAIL {failure['case_id']}")
        missing = [r["case_id"] for r in result.get("skipped", []) if r.get("reason") == "not in DB"]
        for case_id in missing:
            print(f"Case not found in {args.db}: {case_id}", file=sys.stderr)
        return 1 if failed or missing else 0
    if args.command == "graph-load":
        from caselinker.graphs.oxigraph_rebuild import graph_load

        result = graph_load(args.oxigraph_url, [Path(path) for path in args.nq])
        print(result["quads_sent"])
        return 0
    if args.command == "propose":
        return _propose(args.url)
    if args.command == "review":
        return _review(args)
    if args.command == "analyze":
        return _analyze(args)
    if args.command == "serve":
        from caselinker.serve import serve

        return serve(port=args.port, db_path=args.db)
    raise AssertionError(args.command)


def _analyze(args) -> int:
    from caselinker.analyze import AnalyzeFailure, auto, read_query, schema, sparql_query, sql_query, wording

    try:
        if args.analyze_command == "schema":
            payload = schema(args.db, args.oxigraph_url)
        elif args.analyze_command == "auto":
            payload = auto(args.db, args.tags or [], args.scope)
        elif args.analyze_command == "wording":
            payload = wording(args.db)
        elif args.analyze_command == "sql":
            query = _query_text(args.query, args.file)
            payload = sql_query(args.db, query)
        elif args.analyze_command == "sparql":
            query = _query_text(args.query, args.file)
            payload = sparql_query(args.oxigraph_url, query)
        else:
            raise AnalyzeFailure("Unknown analyze mode.")
    except AnalyzeFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    json.dump(payload, sys.stdout, default=str)
    sys.stdout.write("\n")
    return 0


def _query_text(query: str, file_path: str) -> str:
    from caselinker.analyze import AnalyzeFailure, read_query

    if query == "-":
        if file_path:
            raise AnalyzeFailure("Pass a query or --file, not both.")
        return sys.stdin.read()
    return read_query(query, file_path)


def _propose(url: str) -> int:
    import os

    import httpx

    from caselinker.gate import Attestation, attest

    corpus = os.environ.get("CASELINKER_CORPUS_DB", "").strip() or None
    result = attest(url, corpus_db=corpus)
    if not isinstance(result, Attestation):
        print(result.reason)
        return 1
    payload = result.public_dict()
    endpoint = os.environ.get("CASELINKER_PROPOSALS_URL", "https://caselinker.up.railway.app/api/proposals")
    try:
        response = httpx.post(endpoint, json=payload, timeout=30)
    except httpx.HTTPError as exc:
        print(result.subject)
        print(result.signature)
        print(type(exc).__name__)
        return 1
    if response.status_code == 404:
        print("Proposals are not open on this server yet.")
        return 1
    print(result.subject)
    print(result.signature)
    print(response.status_code)
    return 0 if response.status_code < 300 else 1


def _review(args) -> int:
    import os

    import httpx

    from caselinker.gate import Attestation, export_case, summary_of, verify
    from caselinker.gate import attest as rebuild

    token = os.environ.get("PROPOSALS_ADMIN_TOKEN", "").strip()
    endpoint = os.environ.get(
        "CASELINKER_PROPOSALS_URL", "https://caselinker.up.railway.app/api/proposals"
    ).rstrip("/")
    headers = {"X-Proposals-Token": token}
    corpus = os.environ.get("CASELINKER_CORPUS_DB", "").strip() or None
    if args.approve is None and args.reject is None:
        response = httpx.get(endpoint, headers=headers, timeout=30)
        print(response.status_code)
        if response.status_code != 200:
            return 1
        for item in response.json():
            print(item.get("id"), item.get("subject"))
        return 0
    proposal_id = args.approve if args.approve is not None else args.reject
    response = httpx.get(endpoint, headers=headers, timeout=30)
    if response.status_code != 200:
        print(response.status_code)
        return 1
    found = next((item for item in response.json() if item.get("id") == proposal_id), None)
    if found is None:
        print("missing")
        return 1
    attestation = Attestation(
        subject=found["subject"],
        source_digest=found["source_digest"],
        graph_digest=found["graph_digest"],
        caselinker_version=found["caselinker_version"],
        model_versions=found["model_versions"],
        python=found["python"],
        signature=found["signature"],
        signer=found.get("signer"),
    )
    outcome = verify(attestation, corpus_db=corpus)
    print(outcome)
    if args.reject is not None or outcome != "verified":
        httpx.post(f"{endpoint}/{proposal_id}/decision", headers=headers, json={"decision": "reject"}, timeout=30)
        return 0 if args.reject is not None else 1
    rebuilt = rebuild(attestation.subject, corpus_db=corpus)
    if not isinstance(rebuilt, Attestation):
        print(getattr(rebuilt, "reason", "unreachable"))
        return 1
    from caselinker.gate import bounce_gate

    verdict = bounce_gate(attestation.subject, corpus_db=corpus)
    if not verdict.eligible or verdict.case_record is None or not verdict.graph_ttl:
        print(verdict.reason)
        return 1
    case, turtle = export_case(verdict.case_record, verdict.graph_ttl, attestation.subject)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "cases.json").write_text(json.dumps([case]), encoding="utf-8")
    (out / f"{case['id']}.ttl").write_text(turtle, encoding="utf-8")
    shown = summary_of(verdict)
    print(shown["domain"], shown["agency"], shown["node_count"])
    httpx.post(f"{endpoint}/{proposal_id}/decision", headers=headers, json={"decision": "approve"}, timeout=30)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
