#!/usr/bin/env python3
"""Reverse scripts/save_queries.py (NFR-6): remove exactly the FR-2 saved queries.

Deletes `_queries` docs with keys iam_q01..iam_q13 (created by save_queries.py)
and any `_viewpointQueries` edges pointing at them. Leaves iam_q13v (owned by
teardown_visualizer.py), the visualizer's built-in queries, and all other objects
untouched.

With --suite aws it does the same for graph IAM_AWS in ARANGO_AWS_DATABASE
(keys iam_aws_q01..iam_aws_q13).

Connection settings come from .env.
"""

import sys

from _common import SUITES, connect, load_env, parser, suite_argument


def main() -> None:
    ap = parser(__doc__)
    suite_argument(ap)
    suite = SUITES[ap.parse_args().suite]
    env = load_env()
    db = connect(env, suite.database(env))
    result = db.aql.execute(
        """
        LET keys = (FOR q IN _queries
            FILTER q.graphId == @g AND q._key =~ @pattern
            RETURN q._id)
        LET links = (FOR e IN _viewpointQueries FILTER e._to IN keys
            REMOVE e IN _viewpointQueries RETURN 1)
        LET docs = (FOR id IN keys REMOVE PARSE_IDENTIFIER(id).key IN _queries RETURN 1)
        RETURN { queries_removed: LENGTH(docs), links_removed: LENGTH(links) }
        """,
        bind_vars={"g": suite.graph, "pattern": f"^{suite.key_prefix}_q[0-9][0-9]$"},
    )
    r = list(result)[0]
    print(f"removed {r['queries_removed']} saved queries, {r['links_removed']} viewpoint links")


if __name__ == "__main__":
    sys.exit(main())
