#!/usr/bin/env python3
"""Reverse scripts/generate_aws_graph.py: drop the IAM_AWS graph and its vertex
and edge collections from the AWS-vocabulary database (ARANGO_AWS_DATABASE,
default `IAM_AWS`).

Safe by construction: `delete_graph(..., drop_collections=True)` only removes
collections that are part of THIS graph's edge definitions. The database itself
is left in place, as is everything else in it.

Connection settings come from .env.
"""

from _common import aws_database_name, connect, load_env, parser
from generate_aws_graph import GRAPH


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db = connect(env, aws_database_name(env))

    if not db.has_graph(GRAPH):
        print(f"graph '{GRAPH}' does not exist — nothing to do")
        return 0

    db.delete_graph(GRAPH, drop_collections=True)
    print(f"dropped graph '{GRAPH}' and its vertex/edge collections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
