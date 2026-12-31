#!/usr/bin/env python3
"""Check the IAM_DEMO -> AWS Resource Ontology mapping and write the extension ontology.

The mapping lives in four tables under ontology/aws-mapping/ (see
docs/aws-ontology-mapping.md). This script:

1. checks the tables against the recorded schema (scripts/_schema.py) and against
   the AWS Resource Ontology: every term exists, and every use of a property fits
   its declared domain and range;
2. writes ontology/iam-aws-extension.ttl: a separate ontology, in its own
   namespace, that owl:imports the AWS ontology and declares only the terms it
   lacks (the rows of extension.csv). The AWS ontology itself is never edited;
3. writes ontology/aws-mapping/hierarchy.csv: the ontology's class -> parent
   links for every mapped class, which scripts/generate_aws_graph.py stores on
   each vertex as its list of classes.

Both files are written only after every check has passed. hierarchy.csv is a tracked
input of the graph build, so a run with its own --out leaves it alone unless
--hierarchy-out says where the table should go.

Touches no database. Needs a checkout of the AWS Resource Ontology
(AWS_ONTOLOGY_TTL, default ../aws-ontology/ontology/aws.ttl) at the commit named in
docs/aws-ontology-mapping.md: a newer one can state other parent links.

Run:  python scripts/build_aws_extension.py [--out PATH] [--hierarchy-out PATH] [--check]
"""

import os
from collections import Counter
from pathlib import Path

from rdflib import Graph
from rdflib.compare import isomorphic

from _aws_mapping import (
    EXTENSION_FILE,
    HIERARCHY_FILE,
    REPO,
    depth,
    extension_graph,
    hierarchy_rows,
    lineage,
    load,
    ontology_problems,
    structural_problems,
    target_schema,
    write_hierarchy,
)
from _common import parser

AWS_TTL = Path(os.environ.get(
    "AWS_ONTOLOGY_TTL", REPO.parent / "aws-ontology" / "ontology" / "aws.ttl"))


def summary(mapping) -> list:
    """Human-readable counts, plus how tight the mapped graph's definition would be."""
    lines = []
    for name, rows, key in (("collections", mapping.classes, "status"),
                            ("relationship pairs", mapping.relationships, "status"),
                            ("attributes", mapping.attributes, "status"),
                            ("extension terms", mapping.extension, "kind")):
        counts = ", ".join(f"{n} {k}" for k, n in sorted(Counter(r[key] for r in rows).items()))
        lines.append(f"  {name}: {len(rows)} ({counts})")
    schema = target_schema(mapping)
    pairs = sum(len(p) for p in schema.values())
    allowed = sum(len({s for s, _ in p}) * len({o for _, o in p}) for p in schema.values())
    lines.append(f"  mapped graph: {len(schema)} properties, {pairs} subject->object pairs; an edge "
                 f"definition per property would allow {allowed} combinations")
    mapped = {row["class"] for row in mapping.classes}
    chains = lineage(mapping)
    lines.append(f"  class hierarchy: {len(mapping.hierarchy)} parent links, "
                 f"{len(set(chains) - mapped)} classes above the {len(mapped)} mapped ones, "
                 f"up to {max(depth(mapping, c) for c in mapped)} levels")
    return lines


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--out", type=Path, default=EXTENSION_FILE, metavar="PATH",
                    help="where to write the extension ontology (default: ontology/iam-aws-extension.ttl)")
    ap.add_argument("--hierarchy-out", type=Path, metavar="PATH",
                    help="where to write the class -> parent table (default: "
                         "ontology/aws-mapping/hierarchy.csv, or nowhere when --out is given)")
    ap.add_argument("--check", action="store_true",
                    help="write nothing; fail if the file at --out is not what the tables produce")
    args = ap.parse_args()
    if args.check and args.hierarchy_out:
        ap.error("--check writes nothing, so it takes no --hierarchy-out")

    mapping = load()
    aws = None
    hierarchy_changed = False
    if AWS_TTL.is_file():
        aws = Graph()
        aws.parse(str(AWS_TTL))
        if not args.check:
            # hierarchy.csv is a copy of the ontology's parent links: refresh it in memory
            # before the checks, which compare it with the other tables and with the
            # ontology. The file itself is written only once they have passed.
            try:
                rows = hierarchy_rows(mapping, aws)
            except ValueError:
                rows = None   # a malformed class term; the structural check reports it
            if rows is not None and rows != mapping.hierarchy:
                mapping.hierarchy = rows
                hierarchy_changed = True
    problems = structural_problems(mapping)
    if not problems:
        if aws is None:
            raise SystemExit(f"{AWS_TTL} not found: the mapping cannot be checked without the AWS "
                             f"Resource Ontology. Check it out there or set AWS_ONTOLOGY_TTL.")
        problems = ontology_problems(mapping, aws)
    if problems:
        print(f"{len(problems)} problem(s) in the mapping:")
        for p in problems:
            print(f"  - {p}")
        return 1

    graph = extension_graph(mapping)
    if args.check:
        if not args.out.is_file():
            print(f"{args.out} does not exist; run without --check to write it")
            return 1
        if not isomorphic(Graph().parse(str(args.out)), graph):
            print(f"{args.out} is out of date with ontology/aws-mapping/; run without --check")
            return 1
        print(f"{args.out} is up to date")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        graph.serialize(destination=str(args.out), format="turtle")
        print(f"wrote {args.out}: {len(graph)} triples")
        hierarchy_out = args.hierarchy_out
        if hierarchy_out is None and hierarchy_changed:
            if args.out.resolve() == EXTENSION_FILE.resolve():
                hierarchy_out = HIERARCHY_FILE
            else:
                print(f"NOTE: {HIERARCHY_FILE} differs from the ontology's parent links; left as it "
                      f"is because --out was given (use --hierarchy-out to write the table)")
        if hierarchy_out is not None:
            hierarchy_out.parent.mkdir(parents=True, exist_ok=True)
            write_hierarchy(mapping.hierarchy, hierarchy_out)
            print(f"wrote {hierarchy_out}: {len(mapping.hierarchy)} parent links")
    print("mapping checks passed")
    for line in summary(mapping):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
