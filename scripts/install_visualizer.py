#!/usr/bin/env python3
"""Install Graph Visualizer assets for the IAM_DEMO graph (FR-3).

With --suite aws: the same assets for graph IAM_AWS in ARANGO_AWS_DATABASE, the
graph in AWS-ontology vocabulary. Its theme is not a second set of tables: the
colours and icons below are carried over through ontology/aws-mapping/, so a
class looks like the collection it came from and a property like its source edge.

Installs, idempotently (safe to rerun):
- Theme "IAM Security" in `_graphThemeStore` (isDefault: false — the built-in
  Default stays the only default so custom themes remain UI-editable).
- `_viewpointQueries` links so the FR-2 saved queries appear in the Visualizer
  Queries panel, plus a visual variant of Q13 (returns edges, not id triples).
- Canvas actions in `_canvasActions` linked via `_viewpointActions`.

Conventions per .claude/skills/arangodb-visualizer-customizer:
- upsert by stable key / (graphId, name); preserve createdAt; check_rev=False
- nodeConfigMap uses background.color/background.iconName (fa6-solid:*)
- canvas actions RETURN p or e (never v, never a hand-built {vertices, edges}
  object — the Visualizer does not draw that shape); WITH clause built from live schema
- attribute-based styling rules are OMITTED in v1: only number/string
  singleValue rules are verified; the demo's risk flags are booleans. Author one
  boolean rule in the UI first, read it back, then script it (skill authoring tip).

Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD/DATABASE).
"""

import re
import sys
from dataclasses import dataclass

from _aws_mapping import Mapping, load
from _common import SUITES, connect, load_env, parser, suite_argument
from _visualizer import ensure_collection, ensure_viewpoint, now_iso, upsert_by_fields
from generate_aws_graph import MappingError, Plan

GRAPH = SUITES["pg"].graph
DEFAULT_ICON = "cube"
DEFAULT_EDGE_COLOR = "#9a9a9a"

# ---------------------------------------------------------------- palette
# Anchored on the Arango brand palette (.claude/rules/arango-frontend-rules.md):
# Arango green for identity (the demo's protagonists), brand red reserved for
# risk, muted gray for structure. Other domains use restrained categorical hues.
COLORS = {
    "identity": "#006532",   # Arango green (main)
    "compute": "#2b6cb0",    # blue
    "storage": "#d69e2e",    # amber
    "network": "#6b46c1",    # purple
    "security": "#319795",   # teal (protective controls)
    "other": "#9a9a9a",      # brand muted gray
}

DOMAIN_OF = {
    "identity": [
        "aws_iam_user", "aws_iam_role", "aws_iam_group", "aws_iam_instance_profile",
        "aws_iam_policy", "aws_iam_aws_managed_policy", "aws_iam_user_inline_policy",
        "aws_iam_role_inline_policy", "aws_iam_group_inline_policy", "aws_account_admin",
    ],
    "compute": [
        "aws_ec2_instance", "aws_lambda_function", "aws_ecs_cluster", "aws_ecs_service",
        "aws_ecs_task", "aws_ecs_task_definition", "aws_ecs_container_instance",
        "aws_eks_cluster", "aws_eks_nodegroup", "aws_autoscaling_group", "aws_ami",
    ],
    "storage": [
        "aws_s3_bucket", "aws_ebs_volume", "aws_ebs_snapshot", "aws_rds_instance",
        "aws_rds_cluster", "aws_rds_db_snapshot", "aws_dynamodb", "aws_redshift_cluster",
        "aws_docdb_cluster", "aws_efs_file_system", "aws_ecr_repository",
    ],
    "network": [
        "aws_vpc", "aws_subnet", "aws_eni", "aws_elastic_ip", "aws_route_table",
        "aws_vpc_endpoint", "aws_vpc_internet_gateway", "aws_vpc_nat_gateway",
        "aws_elb_load_balancer", "aws_elbv2_load_balancer", "aws_elbv2_target_group",
        "aws_network_acl", "aws_cloudfront_distribution", "aws_apigateway_api",
        "aws_apigatewayv2_api", "aws_sqs_queue",
    ],
    "security": [
        "aws_security_group", "aws_security_group_rule", "aws_kms", "aws_kms_alias",
        "aws_secretsmanager_secret",
    ],
}
DOMAIN = {coll: dom for dom, colls in DOMAIN_OF.items() for coll in colls}

ICON = {
    "aws_iam_user": "user", "aws_iam_role": "user-shield", "aws_iam_group": "users",
    "aws_iam_instance_profile": "id-badge", "aws_iam_policy": "scroll",
    "aws_iam_aws_managed_policy": "scroll", "aws_iam_user_inline_policy": "file-lines",
    "aws_iam_role_inline_policy": "file-lines", "aws_iam_group_inline_policy": "file-lines",
    "aws_account_admin": "crown",
    "aws_ec2_instance": "server", "aws_lambda_function": "bolt",
    "aws_ecs_cluster": "cubes", "aws_ecs_service": "gears", "aws_ecs_task": "cube",
    "aws_ecs_task_definition": "file-code", "aws_ecs_container_instance": "box",
    "aws_eks_cluster": "circle-nodes", "aws_eks_nodegroup": "sitemap",
    "aws_autoscaling_group": "arrows-rotate", "aws_ami": "compact-disc",
    "aws_s3_bucket": "bucket", "aws_ebs_volume": "hard-drive",
    "aws_ebs_snapshot": "camera", "aws_rds_instance": "database",
    "aws_rds_cluster": "database", "aws_rds_db_snapshot": "camera",
    "aws_dynamodb": "table", "aws_redshift_cluster": "warehouse",
    "aws_docdb_cluster": "database", "aws_efs_file_system": "folder-tree",
    "aws_ecr_repository": "box-archive",
    "aws_vpc": "cloud", "aws_subnet": "network-wired", "aws_eni": "ethernet",
    "aws_elastic_ip": "map-pin", "aws_route_table": "route",
    "aws_vpc_endpoint": "plug", "aws_vpc_internet_gateway": "globe",
    "aws_vpc_nat_gateway": "right-left", "aws_elb_load_balancer": "scale-balanced",
    "aws_elbv2_load_balancer": "scale-balanced", "aws_elbv2_target_group": "bullseye",
    "aws_network_acl": "list-check", "aws_cloudfront_distribution": "globe",
    "aws_apigateway_api": "diagram-project", "aws_apigatewayv2_api": "diagram-project",
    "aws_sqs_queue": "inbox",
    "aws_security_group": "shield-halved", "aws_security_group_rule": "list-check",
    "aws_kms": "key", "aws_kms_alias": "tags", "aws_secretsmanager_secret": "user-secret",
}

EDGE_COLOR = {
    # access rights — Arango brand green family
    "HAS_ACCESS": "#007339", "MAY_READ": "#007339", "MAY_WRITE": "#007339",
    "MANAGES_PERMISSIONS": "#007339",
    # trust / assumption — orange, the paths attackers walk
    "MAY_ASSUME": "#d97706", "ACTS_AS": "#d97706", "TRUSTS": "#d97706",
    "FRONTED_BY": "#d97706",
    # structure — muted gray
    "CONTAINS": "#9a9a9a", "BOUND_TO": "#9a9a9a", "LINKED_TO": "#9a9a9a",
    "OWNS": "#9a9a9a", "USES": "#9a9a9a", "RUNS_ON": "#9a9a9a",
    # network — purple
    "ROUTES_TO": "#6b46c1", "BALANCES": "#6b46c1", "GOVERNS": "#6b46c1",
    "LOGS_TO": "#6b46c1",
    # encryption — teal
    "SEALS": "#319795", "SEALED_BY": "#319795",
}
THICK_EDGES = {"MAY_ASSUME", "HAS_ACCESS"}  # the demo's headline relationships


@dataclass(frozen=True)
class Style:
    """What the theme needs to know about one graph's collections and attributes."""
    domain: dict            # vertex collection -> key of COLORS
    icon: dict              # vertex collection -> fa6-solid icon name
    edge_color: dict        # edge collection -> hex colour
    thick_edges: frozenset
    label_attribute: str
    hover_attributes: tuple


PG_STYLE = Style(DOMAIN, ICON, EDGE_COLOR, frozenset(THICK_EDGES), "name",
                 ("name", "resource_uid", "region"))


def mapped_style(mapping: Mapping | None = None) -> Style:
    """PG_STYLE restated for the mapped graph (IAM_AWS) through ontology/aws-mapping/.

    A class takes the domain and icon of the collection(s) it comes from, a
    property the colour of its source edge(s), an attribute its mapped name.
    Raises MappingError if two sources of one class or property disagree, so a
    mapping change cannot silently pick one of two looks.
    """
    plan = Plan(mapping or load())

    def carry(target: dict, key: str, value: str, what: str) -> None:
        if target.setdefault(key, value) != value:
            raise MappingError(f"{what} {key} would get two different styles: "
                               f"{target[key]!r} and {value!r}")

    domain: dict = {}
    icon: dict = {}
    for coll, cls in plan.collection_of.items():
        carry(domain, cls, DOMAIN.get(coll, "other"), "class")
        carry(icon, cls, ICON.get(coll, DEFAULT_ICON), "class")
    edge_color: dict = {}
    thick = set()
    for (edge, _, _), (prop, _) in plan.relationship.items():
        carry(edge_color, prop, EDGE_COLOR.get(edge, DEFAULT_EDGE_COLOR), "property")
        if edge in THICK_EDGES:
            thick.add(prop)
    names = plan.field_names["vertex"]
    return Style(domain, icon, edge_color, frozenset(thick), names[PG_STYLE.label_attribute],
                 tuple(names[a] for a in PG_STYLE.hover_attributes))


def style_for(suite_name: str) -> Style:
    return mapped_style() if suite_name == "aws" else PG_STYLE


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def ensure_link(edge_col, from_id: str, to_id: str) -> None:
    if not list(edge_col.find({"_from": from_id, "_to": to_id})):
        edge_col.insert({"_from": from_id, "_to": to_id,
                         "createdAt": now_iso(), "updatedAt": now_iso()})


# ---------------------------------------------------------------- theme
def build_theme(vertex_colls: set, edge_colls: set, style: Style = PG_STYLE,
                graph: str = GRAPH) -> dict:
    node_cfg = {}
    for coll in sorted(vertex_colls):
        dom = style.domain.get(coll, "other")
        node_cfg[coll] = {
            "background": {
                "color": COLORS[dom],
                "iconName": f"fa6-solid:{style.icon.get(coll, DEFAULT_ICON)}",
            },
            "labelAttribute": style.label_attribute,
            "hoverInfoAttributes": list(style.hover_attributes),
            "rules": [],
        }
    edge_cfg = {}
    for coll in sorted(edge_colls):
        edge_cfg[coll] = {
            "lineStyle": {
                "color": style.edge_color.get(coll, DEFAULT_EDGE_COLOR),
                "thickness": 2.0 if coll in style.thick_edges else 1.2,
            },
            "arrowStyle": {"sourceArrowShape": "none", "targetArrowShape": "triangle"},
            "labelStyle": {"color": "#282828"},
            "hoverInfoAttributes": [],
            "rules": [],
        }
    return {
        "graphId": graph,
        "name": "IAM Security",
        "description": "Security-domain palette: identity=Arango green, compute=blue, "
                       "storage=amber, network=purple, security controls=teal. "
                       "Trust edges orange, access edges green.",
        "isDefault": False,
        "nodeConfigMap": node_cfg,
        "edgeConfigMap": edge_cfg,
    }


# ---------------------------------------------------------------- canvas actions
def build_actions(with_clause: str, suite_name: str = "pg") -> list:
    """The four canvas actions, in the vocabulary of the suite's graph."""
    if suite_name == "aws":
        return build_aws_actions(with_clause)
    return [
        {
            "name": "Blast radius: reachable EC2s",
            "description": "From a selected IAM role/user: every EC2 instance reachable "
                           "via chained role assumptions (MAY_ASSUME*0..3 then HAS_ACCESS).",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR role, re, rp IN 0..3 OUTBOUND node MAY_ASSUME
    FOR ec2, e, p IN 1..1 OUTBOUND role HAS_ACCESS
      FILTER e.target_kind == "aws_ec2_instance"
      LIMIT 250
      FOR edge IN APPEND(rp.edges, [e])
        RETURN DISTINCT edge""",
        },
        {
            "name": "Who can access this?",
            "description": "From a selected resource: principals with direct access plus "
                           "everyone who can reach them via chained role assumptions.",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR principal, ae, ap IN 1..1 INBOUND node HAS_ACCESS
    FOR v, e, p IN 0..3 INBOUND principal MAY_ASSUME
      LIMIT 250
      FOR edge IN APPEND(ap.edges, p.edges)
        RETURN DISTINCT edge""",
        },
        {
            "name": "Privilege escalation to admin",
            "description": "From a selected user/role: MAY_ASSUME chains that terminate "
                           "in an administrator role.",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR v, e, p IN 1..3 OUTBOUND node MAY_ASSUME
    FILTER v.is_administrator == true
    LIMIT 250
    RETURN p""",
        },
        {
            "name": "Expand all relationships (1 hop)",
            "description": "Show every direct relationship of the selected node(s).",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR v, e, p IN 1..1 ANY node GRAPH "{GRAPH}"
    LIMIT 100
    RETURN p""",
        },
    ]


def build_aws_actions(with_clause: str) -> list:
    """build_actions() for graph IAM_AWS: same names, same shapes, ontology vocabulary."""
    graph = SUITES["aws"].graph
    return [
        {
            "name": "Blast radius: reachable EC2s",
            "description": "From a selected IAM role/user: every EC2 instance reachable "
                           "via chained role assumptions (canAssumeRole*0..3 then hasEffectiveAccess).",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR role, re, rp IN 0..3 OUTBOUND node canAssumeRole
    FOR ec2, e, p IN 1..1 OUTBOUND role hasEffectiveAccess
      FILTER e.destinationClass == "EC2Instance"
      LIMIT 250
      FOR edge IN APPEND(rp.edges, [e])
        RETURN DISTINCT edge""",
        },
        {
            "name": "Who can access this?",
            "description": "From a selected resource: principals with direct access plus "
                           "everyone who can reach them via chained role assumptions.",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR principal, ae, ap IN 1..1 INBOUND node hasEffectiveAccess
    FOR v, e, p IN 0..3 INBOUND principal canAssumeRole
      LIMIT 250
      FOR edge IN APPEND(ap.edges, p.edges)
        RETURN DISTINCT edge""",
        },
        {
            "name": "Privilege escalation to admin",
            "description": "From a selected user/role: canAssumeRole chains that terminate "
                           "in an administrator role.",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR v, e, p IN 1..3 OUTBOUND node canAssumeRole
    FILTER v.isAdministrator == true
    LIMIT 250
    RETURN p""",
        },
        {
            "name": "Expand all relationships (1 hop)",
            "description": "Show every direct relationship of the selected node(s).",
            "queryText": f"""{with_clause}
FOR node IN @nodes
  FOR v, e, p IN 1..1 ANY node GRAPH "{graph}"
    LIMIT 100
    RETURN p""",
        },
    ]


def action_key(graph: str, base_name: str) -> str:
    """Stable `_canvasActions` key: derived from the graph and the action's base name."""
    return slugify(f"{graph}_{base_name}")


def main() -> None:
    ap = parser(__doc__)
    suite_argument(ap)
    suite = SUITES[ap.parse_args().suite]
    graph = suite.graph
    env = load_env()
    db = connect(env, suite.database(env))

    # --- schema introspection (SDK only — see skill re: edge_definitions keys)
    g = db.graph(graph)
    vertex_colls = set(g.vertex_collections())
    edge_colls = {ed["edge_collection"] for ed in g.edge_definitions()}
    with_clause = "WITH " + ", ".join(sorted(vertex_colls))

    for name, edge in [("_graphThemeStore", False), ("_viewpointQueries", True),
                       ("_viewpointActions", True), ("_canvasActions", False),
                       ("_queries", False), ("_viewpoints", False)]:
        ensure_collection(db, name, edge=edge)

    # --- viewpoint
    vp_id = ensure_viewpoint(db, graph)
    print(f"viewpoint: {vp_id}")

    # --- theme (never touch the built-in Default / isDefault flags)
    theme = build_theme(vertex_colls, edge_colls, style_for(suite.name), graph)
    theme_id = upsert_by_fields(db.collection("_graphThemeStore"),
                                {"graphId": graph, "name": theme["name"]}, theme)
    defaults = [t["name"] for t in db.collection("_graphThemeStore").find({"graphId": graph, "isDefault": True})]
    print(f"theme: {theme_id} ({len(theme['nodeConfigMap'])} node / "
          f"{len(theme['edgeConfigMap'])} edge configs); defaults present: {defaults or 'none'}")

    # --- link ALL IAM — Q* saved queries to the viewpoint so they show in the
    #     Queries panel. Their panel copies are made canvas-renderable by
    #     save_queries.py (VISUAL_OVERRIDES/VISUAL_REPLACEMENTS), which subsumed
    #     the former iam_q13v visual variant.
    q_col = db.collection("_queries")
    vq_col = db.collection("_viewpointQueries")
    linked = 0
    for q in q_col.find({"graphId": graph}):
        if re.match(r"^IAM — Q\d", q.get("name", "")):
            ensure_link(vq_col, vp_id, q["_id"])
            linked += 1
    print(f"viewpoint query links ensured: {linked}")

    # --- canvas actions
    ca_col = db.collection("_canvasActions")
    va_col = db.collection("_viewpointActions")
    for action in build_actions(with_clause, suite.name):
        base = action["name"]
        doc = {
            # key derived from the base name (stable across display-name changes);
            # display name namespaced per NFR-6.
            "_key": action_key(graph, base),
            "graphId": graph,
            "name": f"IAM — {base}",
            "description": action["description"],
            "queryText": action["queryText"],
            "bindVariables": {"nodes": []},
        }
        # stable-key upsert; dedupe any same-name orphans with different keys
        for orphan in ca_col.find({"name": doc["name"], "graphId": graph}):
            if orphan["_key"] != doc["_key"]:
                for e in va_col.find({"_to": orphan["_id"]}):
                    va_col.delete(e["_key"])
                ca_col.delete(orphan["_key"])
        now = now_iso()
        if ca_col.has(doc["_key"]):
            existing = ca_col.get(doc["_key"])
            ca_col.replace({**doc, "createdAt": existing.get("createdAt", now),
                            "updatedAt": now}, check_rev=False)
        else:
            ca_col.insert({**doc, "createdAt": now, "updatedAt": now})
        ensure_link(va_col, vp_id, f"_canvasActions/{doc['_key']}")
        print(f"canvas action: {doc['_key']}")

    print("done — refresh the Visualizer (Legend for theme; Queries panel; right-click for actions)")


if __name__ == "__main__":
    sys.exit(main())
