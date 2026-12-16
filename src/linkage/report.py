"""Fit the linker on the local corpus and print the held-out recall.

Does not write the database. ``--write`` refreshes the pinned gold groups and
the weight file the per-case tool loads. The recall it prints is the held-out,
docket-hidden, within-source figure.
"""

from __future__ import annotations

import argparse
import json

from caselinker.linkage.engine import (
    GOLD_PATH,
    PARAMETERS_PATH,
    default_db,
    evaluate,
    gold_groups,
    load_records_with_text,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Held-out record-linkage report")
    parser.add_argument("--write", action="store_true", help="refresh gold_groups.json and parameters.json")
    parser.add_argument("--db", default="", help="sqlite path; default is the local caselinker.db")
    args = parser.parse_args(argv)
    db = __import__("pathlib").Path(args.db) if args.db else default_db()
    if not db.is_file():
        raise SystemExit(f"sqlite database not found: {db}")
    records = load_records_with_text(db)
    report = evaluate(records)
    if args.write:
        groups = [list(group) for group in gold_groups(records)]
        GOLD_PATH.write_text(
            json.dumps({"extractor": "office-prefixed-docket-v1", "groups": groups}, indent=2) + "\n",
            encoding="utf-8",
        )
        PARAMETERS_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {
        "cases": len(records),
        "gold_groups": report["gold_groups"],
        "deterministic_pairs": report["deterministic_pairs"],
        "train_groups": report["train_groups"],
        "heldout_groups": report["heldout_groups"],
        "thresholds": report["thresholds"],
        "records_with_district": report["records_with_district"],
        "records_without_district": report["records_without_district"],
        "heldout": report["heldout"],
        "heldout_without_district": report["heldout_without_district"],
        "failure_proxy": report["failure_proxy"],
        "precision": report["precision"],
        "recall_scope": report["recall_scope"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
