"""The caselinker command. Each subcommand calls one layer function."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="caselinker")
    commands = parser.add_subparsers(dest="command", required=True)

    aggregate = commands.add_parser("aggregate", help="Write one PDF and a provenance sidecar for a source")
    aggregate.add_argument("--url-file", required=True)
    aggregate.add_argument("--out-dir", required=True)
    aggregate.add_argument("--out-name", default="collected.pdf")

    process = commands.add_parser("process", help="Read one PDF and print the case ids")
    process.add_argument("pdf")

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
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "aggregate":
        from caselinker.pipeline import collect

        result = collect(args.url_file, args.out_dir, out_name=args.out_name)
        print(result["pdf"])
        return 0
    if args.command == "process":
        from caselinker.pipeline import process

        cases = process(args.pdf)
        print(len(cases))
        for case in cases:
            print(case.get("id"))
        return 0
    if args.command == "store":
        from caselinker.pipeline import store

        cases = json.loads(Path(args.cases_json).read_text())
        print(store(cases, args.db))
        return 0
    if args.command == "graph":
        from caselinker.graphs.graph_generate import graph

        result = graph(args.case_ids, Path(args.out_dir), db_path=Path(args.db))
        print(len(result["generated"]))
        return 0
    if args.command == "graph-load":
        from caselinker.graphs.oxigraph_rebuild import graph_load

        result = graph_load(args.oxigraph_url, [Path(path) for path in args.nq])
        print(result["quads_sent"])
        return 0
    raise AssertionError(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
