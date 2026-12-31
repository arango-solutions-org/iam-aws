"""End-to-end: build the AWS-vocabulary graph beside the source graph and compare them.

Opt-in (`ARANGO_E2E=1`) and isolated like test_demo_roundtrip.py: settings come
only from the process environment, and everything happens in two uniquely named
throwaway databases that are dropped afterwards.
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from arango import ArangoClient

import _aws_mapping as am
from build_aws_extension import AWS_TTL
from generate_aws_graph import Plan

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("ARANGO_E2E") != "1" or not os.environ.get("ARANGO_ENDPOINT"),
                       reason="set ARANGO_E2E=1 and ARANGO_ENDPOINT to run end-to-end tests"),
]

PG_QUERIES = REPO / "queries" / "pg"
AWS_QUERIES = REPO / "queries" / "aws"

PAIRS = """FOR e IN @@c
  COLLECT f = PARSE_IDENTIFIER(e._from).collection, t = PARSE_IDENTIFIER(e._to).collection
  RETURN [f, t]"""


@pytest.fixture(scope="module")
def target():
    suffix = uuid.uuid4().hex[:8]
    env = {
        **os.environ,
        "ARANGO_USER": os.environ.get("ARANGO_USER") or "root",
        "ARANGO_PASSWORD": os.environ.get("ARANGO_PASSWORD", ""),
        "ARANGO_DATABASE": f"iam_e2e_{suffix}",
        "ARANGO_AWS_DATABASE": f"iam_e2e_{suffix}_aws",
        "SYNTHETIC_SEED": "42",
    }
    client = ArangoClient(hosts=env["ARANGO_ENDPOINT"])
    creds = {"username": env["ARANGO_USER"], "password": env["ARANGO_PASSWORD"]}
    sys_db = client.db("_system", **creds)
    try:
        yield env, client, creds
    finally:
        for name in (env["ARANGO_DATABASE"], env["ARANGO_AWS_DATABASE"]):
            if sys_db.has_database(name):
                sys_db.delete_database(name)


def run(env, script, *args, ok=True):
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=env, cwd=REPO,
                          capture_output=True, text=True, timeout=600)
    if ok:
        assert proc.returncode == 0, f"{script} {args} failed:\n{proc.stdout}\n{proc.stderr}"
    return proc


def user_collections(db) -> dict:
    return {c["name"]: db.collection(c["name"]).properties()["edge"]
            for c in db.collections() if not c["system"]}


def facts(row, vertex_id, edge_id):
    """A query row reduced to the ids it is made of, so rows from the two graphs compare."""
    if isinstance(row, dict) and "vertices" in row:
        return (tuple(vertex_id(v["_id"]) for v in row["vertices"]),
                tuple(edge_id(e) for e in row["edges"]))
    if isinstance(row, dict) and "_from" in row:
        return edge_id(row)
    if isinstance(row, dict):
        return vertex_id(row["_id"])
    return tuple(vertex_id(i) for i in row)


Q09_VPC_PATH = "e2e_q09_vpc_path"


def assert_q09_follows_vpc_membership(src, aws, plan: Plan) -> None:
    """VPC -> EKS cluster -> execution role -> bucket: a path q09 must find in both graphs.

    The generator never plants one, so without this the belongsToVPC step of the
    ported q09 could be dropped and every other check would still pass. The one
    missing edge is added to both graphs and removed again.
    """
    translate = Translation(plan)
    source_text, ported_text = ((d / "q09_all_principals_to_s3.aql").read_text() for d in (PG_QUERIES, AWS_QUERIES))
    before = len(list(aws.aql.execute(ported_text)))
    role = next(src.aql.execute("""FOR e IN HAS_ACCESS
        FILTER e.source_kind == "aws_iam_role" AND e.target_kind == "aws_s3_bucket"
        LET r = DOCUMENT(e._from) LET b = DOCUMENT(e._to)
        FILTER r.tenant_id == 2 AND r.is_retired == false AND b.tenant_id == 2 AND b.is_retired == false
        SORT e._key LIMIT 1 RETURN e._from"""))
    cluster = next(src.aql.execute("""FOR e IN CONTAINS
        FILTER e.source_kind == "aws_vpc" AND e.target_kind == "aws_eks_cluster"
        SORT e._key LIMIT 1 RETURN e._to"""))
    edge = {"_key": Q09_VPC_PATH, "_from": cluster, "_to": role, "tenant_id": 2, "is_retired": False,
            "source_kind": "aws_eks_cluster", "target_kind": "aws_iam_role"}
    prop, mapped = plan.edge("LINKED_TO", edge)
    src.collection("LINKED_TO").insert(edge)
    aws.collection(prop).insert(mapped)
    try:
        ported = list(aws.aql.execute(ported_text))
        assert translate.mapped_rows(ported) == translate.source_rows(src.aql.execute(source_text))
        assert len(ported) > before
        through_vpc = [row for row in ported if any(e["_id"].startswith("belongsToVPC/") for e in row["edges"])]
        assert through_vpc, "q09 does not reach the VPC of a cluster"
    finally:
        src.collection("LINKED_TO").delete(Q09_VPC_PATH)
        aws.collection(prop).delete(mapped["_key"])


class Translation:
    """Rows of the source graph restated through the mapping, so they compare with the mapped graph's.

    Collection -> class, edge -> property (and new key), turned round where the
    mapping says so.
    """

    def __init__(self, plan: Plan):
        self.plan = plan

    def vertex(self, doc_id: str) -> str:
        coll, key = doc_id.split("/", 1)
        return f"{self.plan.collection_of[coll]}/{key}"

    def edge(self, edge: dict) -> str:
        prop, doc = self.plan.edge(edge["_id"].split("/", 1)[0],
                                   {"_key": edge["_key"], "_from": edge["_from"], "_to": edge["_to"]})
        return f"{prop}/{doc['_key']}"

    def source_rows(self, cursor) -> list:
        return sorted(facts(r, self.vertex, self.edge) for r in cursor)

    @staticmethod
    def mapped_rows(cursor) -> list:
        return sorted(facts(r, lambda i: i, lambda e: e["_id"]) for r in cursor)


def assert_queries_agree(src, aws, plan: Plan) -> dict:
    """Each of the 13 queries returns, fact for fact, what its source query returns."""
    translate = Translation(plan)
    counts = {}
    for path in sorted(PG_QUERIES.glob("q*.aql")):
        source_rows = translate.source_rows(src.aql.execute(path.read_text(), ttl=300))
        ported_rows = translate.mapped_rows(aws.aql.execute((AWS_QUERIES / path.name).read_text(), ttl=300))
        assert ported_rows == source_rows, path.name
        assert ported_rows, f"{path.name} returned nothing"
        counts[path.name[:3]] = len(ported_rows)
    return counts


def assert_visualizer_assets_agree(src, aws, plan: Plan) -> None:
    """Saved queries, canvas actions and theme of IAM_AWS mirror the ones of IAM_DEMO."""
    translate = Translation(plan)

    # --- saved queries: 13 panel copies, linked to the viewpoint, drawing the same edges and paths
    for n in range(1, 14):
        source, ported = src.collection("_queries").get(f"iam_q{n:02d}"), aws.collection("_queries").get(f"iam_aws_q{n:02d}")
        # same numbered entry in the panel; the text after it names the properties of its own graph
        assert ported["graphId"] == "IAM_AWS"
        assert ported["name"][:10] == source["name"][:10] == f"IAM — Q{n:02d} "
        source_rows = translate.source_rows(src.aql.execute(source["queryText"], bind_vars=source["bindVariables"]))
        ported_rows = translate.mapped_rows(aws.aql.execute(ported["queryText"], bind_vars=ported["bindVariables"]))
        assert ported_rows == source_rows, ported["_key"]
        assert ported_rows, f"{ported['_key']} draws nothing"
    viewpoints = list(aws.collection("_viewpoints").find({"graphId": "IAM_AWS"}))
    assert len(viewpoints) == 1
    linked = set(aws.aql.execute("FOR e IN _viewpointQueries FILTER e._from == @vp RETURN e._to",
                                 bind_vars={"vp": viewpoints[0]["_id"]}))
    assert linked == {f"_queries/iam_aws_q{n:02d}" for n in range(1, 14)}

    # --- canvas actions: the same four, returning the same edges and paths from the same nodes
    escalating = list(src.aql.execute(
        "FOR e IN MAY_ASSUME FILTER DOCUMENT(e._to).is_administrator == true SORT e._key LIMIT 1 RETURN e._from"))
    start_nodes = {
        "IAM — Blast radius: reachable EC2s": ["aws_iam_role/acme_seed_q6_role0"],
        "IAM — Who can access this?": ["aws_s3_bucket/acme_seed_q7_bucket"],
        "IAM — Privilege escalation to admin": escalating,
        "IAM — Expand all relationships (1 hop)": ["aws_iam_role/acme_seed_q34_role"],
    }
    source_actions = {a["name"]: a for a in src.collection("_canvasActions").find({"graphId": "IAM_DEMO"})}
    ported_actions = {a["name"]: a for a in aws.collection("_canvasActions").find({"graphId": "IAM_AWS"})}
    assert set(ported_actions) == set(source_actions) == set(start_nodes)
    for name, nodes in start_nodes.items():
        source_rows = translate.source_rows(
            src.aql.execute(source_actions[name]["queryText"], bind_vars={"nodes": nodes}))
        ported_rows = translate.mapped_rows(
            aws.aql.execute(ported_actions[name]["queryText"],
                            bind_vars={"nodes": [translate.vertex(n) for n in nodes]}))
        assert ported_rows == source_rows, name
        assert ported_rows, f"{name} draws nothing"
    assert set(aws.aql.execute("FOR e IN _viewpointActions FILTER e._from == @vp RETURN e._to",
                               bind_vars={"vp": viewpoints[0]["_id"]})) == \
        {a["_id"] for a in ported_actions.values()}
    assert all(a["_key"].startswith("iam_aws_") for a in ported_actions.values())

    # --- theme: one config per class and per property, styled like its source, labelled by a real attribute
    (source_theme,) = src.collection("_graphThemeStore").find({"graphId": "IAM_DEMO", "name": "IAM Security"})
    (theme,) = aws.collection("_graphThemeStore").find({"graphId": "IAM_AWS", "name": "IAM Security"})
    assert theme["isDefault"] is False
    assert set(theme["nodeConfigMap"]) == set(plan.vertex_collections)
    assert set(theme["edgeConfigMap"]) == set(plan.edge_defs)
    for coll, cls in plan.collection_of.items():
        assert theme["nodeConfigMap"][cls]["background"] == source_theme["nodeConfigMap"][coll]["background"], cls
    for (edge, _, _), (prop, _) in plan.relationship.items():
        assert theme["edgeConfigMap"][prop]["lineStyle"] == source_theme["edgeConfigMap"][edge]["lineStyle"], prop
    label = theme["nodeConfigMap"]["IAMRole"]["labelAttribute"]
    assert aws.collection("IAMRole").get("acme_seed_q6_role0")[label] == "acme-assume-seed"


VISUALIZER_LEFTOVERS = {
    "_queries": "FOR d IN _queries FILTER STARTS_WITH(d._key, 'iam_') RETURN d._key",
    "_canvasActions": "FOR d IN _canvasActions FILTER STARTS_WITH(d._key, 'iam_') RETURN d._key",
    "_graphThemeStore": "FOR d IN _graphThemeStore FILTER d.name == 'IAM Security' RETURN d.graphId",
    "_viewpointQueries": "FOR d IN _viewpointQueries RETURN d._key",
    "_viewpointActions": "FOR d IN _viewpointActions RETURN d._key",
}


def visualizer_leftovers(db) -> dict:
    return {name: list(db.aql.execute(aql)) for name, aql in VISUALIZER_LEFTOVERS.items()
            if db.has_collection(name)}


def role_classes(db, doc_id: str) -> list:
    return next(db.aql.execute("RETURN DOCUMENT(@id).classes", bind_vars={"id": doc_id}))


def test_aws_graph_WhenGenerated_ShouldHoldTheSameDataInTheOntologysShape(target, tmp_path):
    env, client, creds = target
    run(env, "generate_synthetic_data.py")
    out = run(env, "generate_aws_graph.py").stdout
    assert "loaded graph 'IAM_AWS': 784 vertices across 50 collections, 579 edges across 30 collections" in out

    src = client.db(env["ARANGO_DATABASE"], **creds)
    aws = client.db(env["ARANGO_AWS_DATABASE"], **creds)
    mapping = am.load()

    # --- the source database is untouched; the new one holds only the new graph
    assert not src.has_graph("IAM_AWS") and aws.has_graph("IAM_AWS") and not aws.has_graph("IAM_DEMO")
    classes = {am.local(r["class"]) for r in mapping.classes}
    properties = {am.local(r["property"]) for r in mapping.relationships}
    colls = user_collections(aws)
    assert {c for c, edge in colls.items() if not edge} == classes
    assert {c for c, edge in colls.items() if edge} == properties   # real edge collections

    # --- a scan of the stored edges finds exactly the pairs the mapping promises
    expected = {am.local(prop): sorted([am.local(s), am.local(o)] for s, o in pairs)
                for prop, pairs in am.target_schema(mapping).items()}
    observed = {prop: sorted(aws.aql.execute(PAIRS, bind_vars={"@c": prop})) for prop in properties}
    assert observed == expected
    assert sum(len(p) for p in observed.values()) == 171

    # --- the same facts, asked in each vocabulary, give the same answers
    def keys(db, query):
        return sorted(map(tuple, db.aql.execute(query)))

    # public Lambda with an admin execution role (the q05 scenario)
    assert keys(aws, """FOR l IN LambdaFunction FILTER l.isPubliclyAccessible == true AND l.tenantId == 2
                          FOR r IN 1..1 OUTBOUND l hasExecutionRole
                            FILTER r.isAdministrator == true RETURN [l._key, r._key]""") == \
        keys(src, """FOR l IN aws_lambda_function FILTER l.is_publicly_accessible == true AND l.tenant_id == 2
                       FOR r, e IN 1..1 OUTBOUND l LINKED_TO
                         FILTER e.target_kind == "aws_iam_role" AND r.is_administrator == true
                         RETURN [l._key, r._key]""") != []
    # public EC2 -> instance profile -> role -> sensitive bucket (the q03 scenario), through the named graph
    assert keys(aws, """WITH EC2Instance, IAMInstanceProfile, IAMRole, S3Bucket
                        FOR i IN EC2Instance FILTER i.isPubliclyAccessible == true
                          FOR p IN 1..1 OUTBOUND i hasInstanceProfile
                            FOR r IN 1..1 OUTBOUND p hasRole
                              FOR b, e IN 1..1 OUTBOUND r GRAPH "IAM_AWS"
                                FILTER IS_SAME_COLLECTION("hasEffectiveAccess", e)
                                   AND e.destinationClass == "S3Bucket" AND b.sensitiveData == true
                                RETURN DISTINCT [i._key, b._key]""") == \
        keys(src, """WITH aws_ec2_instance, aws_iam_instance_profile, aws_iam_role, aws_s3_bucket
                     FOR i IN aws_ec2_instance FILTER i.is_publicly_accessible == true
                       FOR p, e1 IN 1..1 OUTBOUND i LINKED_TO FILTER e1.target_kind == "aws_iam_instance_profile"
                         FOR r IN 1..1 OUTBOUND p ACTS_AS
                           FOR b, e IN 1..1 OUTBOUND r HAS_ACCESS
                             FILTER e.target_kind == "aws_s3_bucket" AND b.sensitive_data == true
                             RETURN DISTINCT [i._key, b._key]""") != []
    # an edge the ontology states the other way round: key SEALS resource == resource encryptedWith key
    assert keys(aws, "FOR e IN encryptedWith RETURN [PARSE_IDENTIFIER(e._to).key, PARSE_IDENTIFIER(e._from).key]") == \
        keys(src, """FOR e IN UNION(
                       (FOR e IN SEALS RETURN [PARSE_IDENTIFIER(e._from).key, PARSE_IDENTIFIER(e._to).key]),
                       (FOR e IN SEALED_BY RETURN [PARSE_IDENTIFIER(e._to).key, PARSE_IDENTIFIER(e._from).key]))
                       RETURN e""") != []

    # --- the 13 queries: every ported query returns the same facts as its source query
    counts = assert_queries_agree(src, aws, Plan(mapping))   # also proves the mapping can build a Plan
    assert len(counts) == 13
    # q09 is the one query that follows turned-round properties; make sure the data exercises them
    q09 = list(aws.aql.execute((AWS_QUERIES / "q09_all_principals_to_s3.aql").read_text()))
    assert any(e["_id"].startswith("hasPolicyAttachment/") for row in q09 for e in row["edges"])
    # ... which plain INBOUND on the named graph would lose (the figures quoted in queries/aws/RESULTS.md)
    second_leg = re.compile(r"INBOUND role\n.*?OUTBOUND hasPolicyAttachment\n", re.S)
    plain = second_leg.sub("INBOUND role GRAPH 'IAM_AWS'\n",
                           (AWS_QUERIES / "q09_all_principals_to_s3.aql").read_text(), count=1)
    assert "GRAPH 'IAM_AWS'" in plain
    assert (len(q09), len(list(aws.aql.execute(plain)))) == (91, 82)
    assert_q09_follows_vpc_membership(src, aws, Plan(mapping))
    # ... and the read-only evaluation runs the suite against the mapped database with the same counts
    report = json.loads(run(env, "eval_indexes.py", "--suite", "aws").stdout)
    assert all("explain_error" not in q and "exec_error" not in q for q in report["queries"])
    assert {q["file"][:3]: q["rows"] for q in report["queries"]} == counts
    # same two scans as the source suite: q02 (no index on encrypted) and q13 (edge join)
    assert {q["file"][:3]: q["full_scans"] for q in report["queries"] if q["full_scans"]} == \
        {"q02": ["EBSVolume"], "q13": ["canAssumeRole"]}
    assert set(report["collections"]) >= {"IAMRole", "hasEffectiveAccess", "attachedTo"}

    # --- Visualizer assets: installed for both graphs, each in its own database, and the same to look at
    plan = Plan(mapping)
    run(env, "save_queries.py")
    run(env, "install_visualizer.py")
    assert visualizer_leftovers(aws) == {}            # installing for IAM_DEMO touched nothing here
    run(env, "save_queries.py", "--suite", "aws")
    installed = run(env, "install_visualizer.py", "--suite", "aws").stdout
    assert "(50 node / 30 edge configs)" in installed and "viewpoint query links ensured: 13" in installed
    assert_visualizer_assets_agree(src, aws, plan)
    # idempotent: a second run creates nothing new
    before = visualizer_leftovers(aws)
    assert "updated:" in run(env, "save_queries.py", "--suite", "aws").stdout
    run(env, "install_visualizer.py", "--suite", "aws")
    assert visualizer_leftovers(aws) == before
    assert len(before["_queries"]) == 13 and len(before["_canvasActions"]) == 4
    # each teardown removes its own suite's assets and nothing of the other's
    source_assets = visualizer_leftovers(src)
    run(env, "teardown_visualizer.py", "--suite", "aws")
    run(env, "teardown_queries.py", "--suite", "aws")
    assert visualizer_leftovers(aws) == {name: [] for name in before}
    assert visualizer_leftovers(src) == source_assets
    run(env, "teardown_visualizer.py")
    run(env, "teardown_queries.py")
    assert visualizer_leftovers(src) == {name: [] for name in source_assets}

    # --- class hierarchy: every vertex says what it is, up to the ontology's root
    assert role_classes(aws, "IAMRole/acme_seed_q6_role0") == \
        ["IAMRole", "IAMEntity", "IAMIdentity", "IdentityResource", "Principal", "AWSResource"]
    for coll, chain in plan.classes_of.items():
        assert list(aws.aql.execute("FOR d IN @@c COLLECT classes = d.classes RETURN classes",
                                    bind_vars={"@c": coll})) == [chain], coll
    # a superclass replaces a list of collections: what the q6 seed role can reach that is a compute resource
    by_superclass = sorted(aws.aql.execute(
        """WITH DynamoDBTable, EC2Instance, IAMGroup, IAMInstanceProfile, IAMRole, IAMUser, LambdaFunction,
                NetworkInterface, RDSCluster, RDSInstance, RedshiftCluster, S3Bucket
           FOR role IN 1..3 OUTBOUND "IAMRole/acme_seed_q6_role0" canAssumeRole
             FOR v IN 1..1 OUTBOUND role hasEffectiveAccess
               FILTER "ComputeResource" IN v.classes
               RETURN DISTINCT v._id"""))
    by_collection = sorted(aws.aql.execute(
        """WITH DynamoDBTable, EC2Instance, IAMGroup, IAMInstanceProfile, IAMRole, IAMUser, LambdaFunction,
                NetworkInterface, RDSCluster, RDSInstance, RedshiftCluster, S3Bucket
           FOR role IN 1..3 OUTBOUND "IAMRole/acme_seed_q6_role0" canAssumeRole
             FOR v, e IN 1..1 OUTBOUND role hasEffectiveAccess
               FILTER e.destinationClass IN @compute
               RETURN DISTINCT v._id""",
        bind_vars={"compute": [c for c, chain in plan.classes_of.items() if "ComputeResource" in chain]}))
    assert by_superclass == by_collection and "EC2Instance/acme_seed_q6_ec2" in by_superclass

    # --- the schema analyzer reads back what the ontology says, apart from the differences it explains
    #     (needs the optional analyzer and a checkout of the AWS ontology; CI has no checkout)
    if AWS_TTL.is_file() and importlib.util.find_spec("schema_analyzer"):
        report = tmp_path / "comparison.md"
        compared = run(env, "compare_schema_analysis.py", "--out", str(report))
        assert " 0 unexpected" in compared.stderr, compared.stderr
        text = report.read_text()
        assert "The database and the ontology agree. Every difference below is expected." in text
        assert "| Classes with data | 50 | 50 entities | 50 match by name |" in text
        assert "stored on 50 of 50 classes" in text
        assert "| Properties (relationships) | 30 | 30 relationships | 30 match by edge collection |" in text
        assert "| `canAssumeRole` | Any → IAMRole | IAMEntity (2 classes) → IAMRole | IAMEntity → IAMRole |" in text
        # and it notices when the stored hierarchy is wrong
        aws.aql.execute("FOR d IN KMSKey UPDATE d WITH {classes: ['KMSKey']} IN KMSKey")
        broken = run(env, "compare_schema_analysis.py", ok=False)
        assert broken.returncode == 1
        assert "unexpected: class KMSKey: vertices carry classes = [['KMSKey']]" in broken.stderr
        aws.aql.execute("FOR d IN KMSKey UPDATE d WITH {classes: @chain} IN KMSKey",
                        bind_vars={"chain": plan.classes_of["KMSKey"]})

    # --- attributes: ontology names, real dates, no source-system names left
    role = aws.collection("IAMRole").get("acme_seed_q6_role0")
    assert role["arn"] == "arn:aws:iam::100000000002:role/acme-assume-seed"
    assert {"resourceName", "tenantId", "creationDate", "lastModifiedDate"} <= set(role)
    assert not {"resource_uid", "name", "tenant_id", "create_time", "type", "owner"} & set(role)
    # the ISO string is the same instant as the source's epoch milliseconds
    assert list(aws.aql.execute("RETURN DATE_TIMESTAMP(DOCUMENT('IAMRole/acme_seed_q6_role0').creationDate)")) == \
        [src.collection("aws_iam_role").get("acme_seed_q6_role0")["create_time"]]

    # --- baseline indexes followed the data
    def index_fields(coll):
        return sorted(i["fields"] for i in aws.collection(coll).indexes() if i["type"] == "persistent")
    assert ["_from", "destinationClass"] in index_fields("hasEffectiveAccess")
    assert ["_to", "sourceClass"] in index_fields("hasEffectiveAccess")
    assert index_fields("EBSVolume") == [["arn"]]

    # --- refuses to clobber, regenerates on --reset, and tears down to nothing
    again = run(env, "generate_aws_graph.py", ok=False)
    assert again.returncode != 0 and "already exists" in again.stdout
    run(env, "generate_aws_graph.py", "--reset")
    assert aws.collection("IAMRole").count() == src.collection("aws_iam_role").count()
    run(env, "teardown_aws_graph.py")
    assert user_collections(aws) == {} and not aws.has_graph("IAM_AWS")
    assert "nothing to do" in run(env, "teardown_aws_graph.py").stdout
    assert src.has_graph("IAM_DEMO") and src.collection("aws_iam_role").count() > 0
