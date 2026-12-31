#!/usr/bin/env python3
"""Reverse scripts/install_ontology_queries.py (NFR-6): remove exactly those queries.

Deletes `_queries` docs iam_ont_q01..q05 in the IAM_ONTOLOGY database and any
`_viewpointQueries` edges pointing at them. Touches nothing else.
"""

import sys

from _common import connect, load_env, ontology_database_name, parser


def main() -> None:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    db = connect(env, db_name)
    if not db.has_collection("_queries"):
        print("no _queries collection — nothing to remove")
        return
    result = list(db.aql.execute(
        """
        LET keys = (FOR q IN _queries
            FILTER STARTS_WITH(q._key, 'iam_ont_q') RETURN q._id)
        LET links = LENGTH(FOR e IN _viewpointQueries FILTER e._to IN keys
            REMOVE e IN _viewpointQueries RETURN 1)
        LET docs = LENGTH(FOR id IN keys REMOVE PARSE_IDENTIFIER(id).key IN _queries RETURN 1)
        RETURN { docs, links }
        """))[0]
    print(f"removed {result['docs']} queries and {result['links']} viewpoint links")


if __name__ == "__main__":
    sys.exit(main())
