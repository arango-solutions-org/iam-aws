#!/usr/bin/env python3
"""Reverse scripts/generate_synthetic_data.py: drop the IAM_DEMO graph and its
50 vertex + 20 edge collections from the target database.

This mirrors generate_synthetic_data.py's --reset behavior as a standalone
teardown. Safe by construction: `delete_graph(..., drop_collections=True)` only
removes collections that are part of THIS graph's edge definitions — it cannot
touch unrelated collections in the same database.

Connection settings come from .env.
"""


from _common import connect, load_env, parser

GRAPH = "IAM_DEMO"


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db = connect(env)

    if not db.has_graph(GRAPH):
        print(f"graph '{GRAPH}' does not exist — nothing to do")
        return 0

    db.delete_graph(GRAPH, drop_collections=True)
    print(f"dropped graph '{GRAPH}' and its vertex/edge collections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
