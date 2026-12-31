#!/usr/bin/env python3
"""Install a Graph Visualizer theme for the IAM_ONTOLOGY graph (FR-7 companion).

Targets the dedicated IAM_ONTOLOGY database (see docs/ontology.md — the PGT
graph lives there, not in IAM). Installs, idempotently (safe to rerun):
- Theme "IAM Ontology" in `_graphThemeStore` (isDefault: false — the built-in
  Default stays the only default so custom themes remain UI-editable).

Conventions per .claude/skills/arangodb-visualizer-customizer:
- upsert by (graphId, name); preserve createdAt; check_rev=False
- nodeConfigMap uses background.color / background.iconName (fa6-solid:*)
- labelAttribute must exist on the documents: PGT stores the RDF local name in
  `_label` (verified live; anonymous owl:unionOf classes have none and show
  unlabeled by design).

Palette anchored on .claude/rules/arango-frontend-rules.md: Arango green for
classes (the ontology's protagonists), charcoal for properties, muted gray for
structural noise (type/unionOf).

Teardown: scripts/teardown_ontology_theme.py (NFR-6).
Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD).
"""

import sys

from _common import connect, load_env, ontology_database_name, parser
from _visualizer import ensure_collection, upsert_by_fields

GRAPH = "IAM_ONTOLOGY"
THEME_NAME = "IAM Ontology"

NODE_CONFIG = {
    "Class": {
        "background": {"color": "#006532", "iconName": "fa6-solid:cube"},
        "labelAttribute": "_label",
        "hoverInfoAttributes": ["_label", "_uri", "_rdftype"],
        "rules": [],
    },
    "Property": {
        "background": {"color": "#282828", "iconName": "fa6-solid:link"},
        "labelAttribute": "_label",
        "hoverInfoAttributes": ["_label", "_uri", "_rdftype"],
        "rules": [],
    },
    "Ontology": {
        "background": {"color": "#007339", "iconName": "fa6-solid:shapes"},
        "labelAttribute": "_label",
        "hoverInfoAttributes": ["_label", "_uri"],
        "rules": [],
    },
    "IAM_ONTOLOGY_UnknownResource": {
        "background": {"color": "#9a9a9a", "iconName": "fa6-solid:triangle-exclamation"},
        "labelAttribute": "_label",
        "hoverInfoAttributes": ["_label", "_uri"],
        "rules": [],
    },
}

_ARROW = {"sourceArrowShape": "none", "targetArrowShape": "triangle"}
_LABEL = {"color": "#1d2531"}

EDGE_CONFIG = {
    # Property -> Class structural semantics: the demo's headline edges.
    "domain": {"lineStyle": {"color": "#006532", "thickness": 1.6},
               "arrowStyle": _ARROW, "labelStyle": _LABEL,
               "hoverInfoAttributes": [], "rules": []},
    "range": {"lineStyle": {"color": "#282828", "thickness": 1.6},
              "arrowStyle": _ARROW, "labelStyle": _LABEL,
              "hoverInfoAttributes": [], "rules": []},
    # Class hierarchy from the AWS Resource Ontology alignment: brand green.
    "subClassOf": {"lineStyle": {"color": "#007339", "thickness": 1.2},
                   "arrowStyle": _ARROW, "labelStyle": _LABEL,
                   "hoverInfoAttributes": [], "rules": []},
    # rdf:type / owl:unionOf plumbing: visible but subdued.
    "type": {"lineStyle": {"color": "#9a9a9a", "thickness": 0.8},
             "arrowStyle": _ARROW, "labelStyle": _LABEL,
             "hoverInfoAttributes": [], "rules": []},
    "unionOf": {"lineStyle": {"color": "#9a9a9a", "thickness": 1.0},
                "arrowStyle": _ARROW, "labelStyle": _LABEL,
                "hoverInfoAttributes": [], "rules": []},
    # Endpoint-pair restrictions (restriction -> its property / its target classes):
    # same colors as the domain/range edges they narrow, drawn thinner.
    "onProperty": {"lineStyle": {"color": "#006532", "thickness": 1.0},
                   "arrowStyle": _ARROW, "labelStyle": _LABEL,
                   "hoverInfoAttributes": [], "rules": []},
    "allValuesFrom": {"lineStyle": {"color": "#282828", "thickness": 1.0},
                      "arrowStyle": _ARROW, "labelStyle": _LABEL,
                      "hoverInfoAttributes": [], "rules": []},
}


def main() -> None:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    db = connect(env, db_name)

    if not db.has_graph(GRAPH):
        sys.exit(f"graph {GRAPH!r} not found in {db_name!r} — run upload_ontology_pgt.py first")

    # Theme configs must only reference collections that exist in the graph.
    g = db.graph(GRAPH)
    vertex_colls = set(g.vertex_collections())
    edge_colls = {ed["edge_collection"] for ed in g.edge_definitions()}
    node_map = {k: v for k, v in NODE_CONFIG.items() if k in vertex_colls}
    edge_map = {k: v for k, v in EDGE_CONFIG.items() if k in edge_colls}
    missing = (vertex_colls - node_map.keys()) | (edge_colls - edge_map.keys())
    if missing:
        print(f"warning: graph collections without theme config: {sorted(missing)}")

    ensure_collection(db, "_graphThemeStore")
    theme_id = upsert_by_fields(
        db.collection("_graphThemeStore"),
        {"graphId": GRAPH, "name": THEME_NAME},
        {"graphId": GRAPH, "name": THEME_NAME, "isDefault": False,
         "nodeConfigMap": node_map, "edgeConfigMap": edge_map})
    defaults = [t["name"] for t in db.collection("_graphThemeStore").find(
        {"graphId": GRAPH, "isDefault": True})]
    print(f"theme: {theme_id} ({len(node_map)} node / {len(edge_map)} edge configs); "
          f"defaults present: {defaults or 'none'}")


if __name__ == "__main__":
    sys.exit(main())
