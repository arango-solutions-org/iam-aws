#!/usr/bin/env python3
"""FR-4 read-only index evaluation: explains, full-scan evidence, timings.

For every query file of the chosen suite:
  - explain: which indexes are used, which EnumerateCollectionNodes (full scans)
    remain, traversal edge-index details
  - execute once and record server execution time + row count

Also dumps existing indexes + counts for the collections the queries touch.
Read-only: creates/drops nothing. Output: JSON to stdout (redirect to a file).

Suites:
  pg   queries/pg/*.aql  against ARANGO_DATABASE (default)
  aws  queries/aws/*.aql against ARANGO_AWS_DATABASE, the graph in AWS-ontology
       vocabulary built by scripts/generate_aws_graph.py

Usage:
    python scripts/eval_indexes.py [--suite pg|aws] [--skip-timing] > index-eval.json
"""

import json
import re
import sys
import time
from pathlib import Path

from _common import SUITES, connect, load_env, parser, suite_argument

REPO = Path(__file__).resolve().parent.parent
QUERY_DIR = REPO / "queries" / "pg"

# Collections whose index state matters for the evaluation (the queries' hot filters + traversals).
HOT_COLLECTIONS = [
    "aws_iam_role", "aws_s3_bucket", "aws_ebs_volume", "aws_ec2_instance",
    "aws_lambda_function",
    "MAY_ASSUME", "HAS_ACCESS", "MAY_WRITE", "MAY_READ", "LINKED_TO", "ACTS_AS",
    "BOUND_TO",
]

SUITE_HOT_COLLECTIONS = {
    "pg": HOT_COLLECTIONS,
    "aws": [
        "IAMRole", "S3Bucket", "EBSVolume", "EC2Instance", "LambdaFunction",
        "canAssumeRole", "hasEffectiveAccess", "canWrite", "canRead", "hasInstanceProfile",
        "hasExecutionRole", "hasRole", "attachedTo",
    ],
}


def walk_nodes(plan):
    for node in plan.get("nodes", []):
        yield node


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--skip-timing", action="store_true",
                    help="explain only; do not execute the queries")
    suite_argument(ap)
    args = ap.parse_args()
    env = load_env()
    suite = SUITES[args.suite]
    query_dir, hot_collections = suite.query_dir, SUITE_HOT_COLLECTIONS[suite.name]
    db = connect(env, suite.database(env))

    report = {"collections": {}, "queries": []}

    for name in hot_collections:
        if not db.has_collection(name):
            continue
        coll = db.collection(name)
        report["collections"][name] = {
            "count": coll.count(),
            "indexes": [
                {"name": ix.get("name"), "type": ix.get("type"),
                 "fields": ix.get("fields"), "sparse": ix.get("sparse")}
                for ix in coll.indexes() if ix.get("type") != "primary"
            ],
        }

    for path in sorted(query_dir.glob("q*.aql")):
        text = path.read_text()
        body = "\n".join(l for l in text.splitlines() if not l.startswith("//")).strip()
        entry = {"file": path.name}
        try:
            plan = db.aql.explain(body, all_plans=False, opt_rules=["-all", "+all"])
            plan = plan.get("plan", plan)
            full_scans, index_nodes, traversals = [], [], []
            for node in walk_nodes(plan):
                t = node.get("type")
                if t == "EnumerateCollectionNode":
                    full_scans.append(node.get("collection"))
                elif t == "IndexNode":
                    index_nodes.append({
                        "collection": node.get("collection"),
                        "indexes": [i.get("name") for i in node.get("indexes", [])],
                    })
                elif t == "TraversalNode":
                    # "indexes" shape varies across plans ({"base":[...], "levels":{...}},
                    # plain lists, nested dicts) — extract index names defensively.
                    names = sorted(set(re.findall(r"'name':\s*'([^']+)'",
                                                  str(node.get("indexes", "")))))
                    traversals.append({
                        "edgeCollections": node.get("edgeCollections"),
                        "options": {k: node.get("options", {}).get(k)
                                    for k in ("minDepth", "maxDepth")},
                        "indexNames": names,
                    })
            entry["full_scans"] = full_scans
            entry["index_nodes"] = index_nodes
            entry["traversals"] = traversals
            entry["estimatedCost"] = plan.get("estimatedCost")
        except Exception as exc:  # noqa: BLE001
            entry["explain_error"] = str(exc)[:300]

        if not args.skip_timing and "explain_error" not in entry:
            try:
                t0 = time.monotonic()
                cursor = db.aql.execute(body, count=True, ttl=300)
                rows = cursor.count()
                entry["rows"] = rows
                entry["wall_s"] = round(time.monotonic() - t0, 3)
                stats = cursor.statistics() or {}
                entry["exec_s"] = round(stats.get("execution_time", 0), 3)
            except Exception as exc:  # noqa: BLE001
                entry["exec_error"] = str(exc)[:300]

        report["queries"].append(entry)

    json.dump(report, sys.stdout, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
