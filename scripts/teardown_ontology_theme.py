#!/usr/bin/env python3
"""Reverse scripts/install_ontology_theme.py (NFR-6): remove exactly the theme.

Deletes the "IAM Ontology" theme from `_graphThemeStore` in the IAM_ONTOLOGY
database. Never touches the built-in Default theme, the graph, or its data.
(teardown_ontology_pgt.py drops the whole database; this teardown exists so the
theme is reversible on its own.)
"""

import sys

from _common import connect, load_env, ontology_database_name, parser

GRAPH = "IAM_ONTOLOGY"
THEME_NAME = "IAM Ontology"


def main() -> None:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    db = connect(env, db_name)
    if not db.has_collection("_graphThemeStore"):
        print("no _graphThemeStore collection — nothing to remove")
        return
    col = db.collection("_graphThemeStore")
    removed = 0
    for t in col.find({"graphId": GRAPH, "name": THEME_NAME}):
        col.delete(t["_key"])
        removed += 1
    print(f"removed {removed} theme doc(s) named {THEME_NAME!r} for graph {GRAPH!r}")


if __name__ == "__main__":
    sys.exit(main())
