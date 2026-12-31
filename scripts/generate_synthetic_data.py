#!/usr/bin/env python3
"""Generate a synthetic IAM_DEMO graph so the repo can be reconstructed from
scratch with entirely fictitious data (see docs/synthetic-data.md).

Builds the exact schema of the original demo — the 50 vertex collections / 20
edge collections of `IAM_DEMO` and the 171 from->to pairs its edges really use
(recorded in `scripts/_schema.py`) — populated with **fictitious**
data: synthetic ARNs under a placeholder AWS account (`100000000002`, org "acme"),
generated names, and randomized flags. Deterministic: reads `SYNTHETIC_SEED` from
`.env` (default 42) and uses a single seeded `random.Random`, so re-running
produces byte-identical output.

Two layers:
  1. General population — every collection gets a modest number of documents
     (demo-scale: tens, not millions) with realistic-shaped common attributes,
     and edges are wired only along the recorded from->to pairs, every pair at
     least once.
  2. Planted scenarios — deterministic, fixed-key entities and edges that
     GUARANTEE each of the 13 restored queries (`queries/pg/*.aql`) returns a
     non-empty, structurally correct result, rather than relying on random
     density. Each scenario is commented with which query(ies) it serves.

Per docs/schema-analysis.md ("Attributes the queries don't use"), the source
system's bookkeeping (per-attribute provenance fields and opaque ids) is NOT
reproduced — this generator ships the demo-relevant attribute set only (a
single `update_time`/`create_time` per document).

Usage:
  python scripts/generate_synthetic_data.py [--reset]

--reset drops any existing IAM_DEMO graph + its 50/20 collections in the target
database first (refuses to touch anything else). Without --reset, aborts if the
graph already exists (safety: never silently double-insert or clobber).

Teardown: scripts/teardown_synthetic_data.py (drops exactly what this creates).
Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD/DATABASE).
"""

import random
import sys

from arango.exceptions import DatabaseCreateError, DatabaseListError

from _common import connect, database_name, load_env, parser
from _schema import EDGE_DEFS, EDGE_PAIRS, VERTEX_COLLECTIONS

GRAPH = "IAM_DEMO"
ACCOUNT_ID = "100000000002"   # fictitious AWS account — obviously-synthetic pattern
TENANT_ID = 2                    # single-tenant dataset (matches every query literal)
BASE_TS = 1700000000000       # fixed epoch ms base (2023-11-14) — NOT time.time(), for determinism

# --------------------------------------------------------------------------
# Schema — recorded in scripts/_schema.py (the 171 from->to pairs the original
# dataset really uses; EDGE_DEFS and VERTEX_COLLECTIONS are derived from them).
# --------------------------------------------------------------------------

# Demo-scale document counts (real data was production-scale; this is small on purpose —
# clone-and-run should take seconds). Collections not listed get DEFAULT_COUNT.
DEFAULT_COUNT = 12
VERTEX_COUNTS = {
    "aws_iam_role": 45, "aws_iam_user": 18, "aws_iam_group": 8,
    "aws_iam_instance_profile": 20, "aws_ec2_instance": 70, "aws_s3_bucket": 35,
    "aws_lambda_function": 25, "aws_ebs_volume": 30, "aws_account_admin": 5,
}
WIRE_ATTEMPTS_PER_EDGE = 20   # random draws allowed per wanted edge before giving up
EDGE_TARGET_COUNT = {
    "LINKED_TO": 60, "ACTS_AS": 18, "BOUND_TO": 40, "HAS_ACCESS": 80,
    "MAY_ASSUME": 60, "MANAGES_PERMISSIONS": 20, "MAY_READ": 40,
    "MAY_WRITE": 40, "CONTAINS": 60, "GOVERNS": 20, "SEALED_BY": 5,
    "SEALS": 15, "RUNS_ON": 10, "BALANCES": 10, "LOGS_TO": 5,
    "ROUTES_TO": 15, "OWNS": 20, "FRONTED_BY": 5, "TRUSTS": 10, "USES": 20,
}

# Baseline secondary indexes, transcribed from the original database's index
# definitions (field lists only) so explain plans on the synthetic graph match
# docs/indexing-evaluation.md. Rule: every collection has tenant_id, every vertex
# collection has resource_uid, high-degree edge collections carry vertex-centric
# indexes, plus the per-collection extras below. Two original exceptions are
# kept on purpose: aws_ebs_volume has no tenant_id/encrypted index (the q02
# full-scan gap scripts/install_indexes.py closes) and aws_ec2_instance has no
# tenant_id index. Names avoid the iam_ prefix install/teardown_indexes.py own.
VCI_BOTH = ["LINKED_TO", "ACTS_AS", "HAS_ACCESS", "MAY_ASSUME", "MAY_READ", "MAY_WRITE"]
VCI_FROM_ONLY = ["BOUND_TO"]
TARGET_KIND_INDEXED = ["LINKED_TO", "ACTS_AS", "HAS_ACCESS"]
NO_TENANT_ID_INDEX = {"aws_ebs_volume", "aws_ec2_instance"}
EXTRA_ATTRIBUTE_INDEXES = {
    "aws_ec2_instance": ["is_administrator", "is_publicly_accessible"],
    "aws_iam_instance_profile": ["is_publicly_accessible"],
    "aws_iam_role": ["is_administrator"],
    "aws_iam_user": ["is_administrator"],
    "aws_lambda_function": ["tags.account"],
    "aws_s3_bucket": ["sensitive_data", "default_encryption_type"],
}


def _persistent(name: str, fields: list) -> dict:
    return {"type": "persistent", "name": name, "fields": fields}


def baseline_indexes() -> list:
    """(collection, persistent-index definition) pairs for the baseline above."""
    specs = []
    for coll in EDGE_DEFS:
        specs.append((coll, _persistent("idx_tenant_id", ["tenant_id"])))
        if coll in VCI_BOTH or coll in VCI_FROM_ONLY:
            specs.append((coll, _persistent("vci_from_target_kind",
                                            ["_from", "target_kind"])))
        if coll in VCI_BOTH:
            specs.append((coll, _persistent("vci_to_source_kind", ["_to", "source_kind"])))
        if coll in TARGET_KIND_INDEXED:
            specs.append((coll, _persistent("idx_target_kind", ["target_kind"])))
    for coll in VERTEX_COLLECTIONS:
        fields = ([] if coll in NO_TENANT_ID_INDEX else ["tenant_id"]) + ["resource_uid"]
        for field in fields + EXTRA_ATTRIBUTE_INDEXES.get(coll, []):
            specs.append((coll, _persistent(f"idx_{field.replace('.', '_')}", [field])))
    return specs


AWS_REGIONS = ["us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1",
               "ap-southeast-1", "ap-northeast-1"]


def short_service(coll: str) -> str:
    return coll[len("aws_"):] if coll.startswith("aws_") else coll


def build_arn(coll: str, name: str, region: str) -> str:
    svc = short_service(coll)
    if coll == "aws_s3_bucket":
        return f"arn:aws:s3:::{name}"
    if coll in ("aws_iam_role", "aws_iam_user", "aws_iam_group"):
        kind = {"aws_iam_role": "role", "aws_iam_user": "user", "aws_iam_group": "group"}[coll]
        return f"arn:aws:iam::{ACCOUNT_ID}:{kind}/{name}"
    return f"arn:aws:{svc}:{region}:{ACCOUNT_ID}:resource/{name}"


class Gen:
    """Deterministic document/edge builder threaded through one seeded RNG."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self._ts_counter = 0

    def ts(self) -> int:
        # Monotonically increasing, deterministic — never wall-clock (Date.now()
        # would break reproducibility).
        self._ts_counter += 1
        return BASE_TS + self._ts_counter * 3600_000

    def build_vertex(self, coll: str, idx: int, key: str | None = None,
                      name: str | None = None, **overrides) -> dict:
        key = key or f"{coll}_{idx:04d}"
        name = name or f"acme-{short_service(coll)}-{idx:04d}"
        region = self.rng.choice(AWS_REGIONS)
        create = self.ts()
        doc = {
            "_key": key,
            "name": name,
            "resource_uid": build_arn(coll, name, region),
            "region": region,
            "tenant_id": TENANT_ID,
            "record_state": 1,
            "is_retired": False,
            "create_time": create,
            "update_time": create + self.rng.randint(0, 500_000),
            "tags": {"account": "prod", "name": name},
        }
        doc.update(overrides)
        return doc

    def build_edge(self, coll: str, frm_id: str, to_id: str, key: str | None = None,
                   **overrides) -> dict:
        source_kind = frm_id.split("/", 1)[0]
        target_kind = to_id.split("/", 1)[0]
        key = key or f"{coll}_{frm_id.split('/',1)[1]}_{to_id.split('/',1)[1]}"
        doc = {
            "_key": key,
            "_from": frm_id,
            "_to": to_id,
            "source_kind": source_kind,
            "target_kind": target_kind,
            "tenant_id": TENANT_ID,
            "is_retired": False,
            "update_time": self.ts(),
        }
        doc.update(overrides)
        return doc


# --------------------------------------------------------------------------
# Layer 1 — general population
# --------------------------------------------------------------------------
def generate_population(gen: Gen) -> dict:
    vertices = {c: [] for c in VERTEX_COLLECTIONS}
    for coll in VERTEX_COLLECTIONS:
        n = VERTEX_COUNTS.get(coll, DEFAULT_COUNT)
        for i in range(n):
            overrides = {}
            if coll == "aws_s3_bucket":
                is_kms = gen.rng.random() < 0.2
                overrides = {
                    "default_encryption_type": "aws:kms" if is_kms else "AES256",
                    "kms_master_key_id": f"arn:aws:kms:us-east-1:{ACCOUNT_ID}:key/demo-{i:04d}" if is_kms else "none",
                    "sensitive_data": gen.rng.random() < 0.15,
                    "is_publicly_accessible": gen.rng.random() < 0.05,
                }
            elif coll == "aws_ec2_instance":
                overrides = {"is_publicly_accessible": gen.rng.random() < 0.08}
            elif coll == "aws_lambda_function":
                overrides = {
                    "is_publicly_accessible": gen.rng.random() < 0.08,
                    "tags": {"account": gen.rng.choice(["prod", "dev", "staging"]),
                              "name": f"acme-lambda-{i:04d}"},
                }
            elif coll == "aws_iam_role":
                overrides = {"is_administrator": gen.rng.random() < 0.15}
            elif coll == "aws_ebs_volume":
                overrides = {"encrypted": gen.rng.random() >= 0.2}
            vertices[coll].append(gen.build_vertex(coll, i, **overrides))
    return vertices


def wire_general_edges(gen: Gen, vertices: dict) -> dict:
    """Wire each edge collection only along its recorded (from, to) pairs.

    An edge definition's from/to lists allow every combination, most of which
    never occur (LINKED_TO: 120 allowed, 15 real). Drawing both endpoints
    independently from those lists planted pairs the original data doesn't have,
    such as an autoscaling group LINKED_TO an EBS volume. Every recorded pair
    gets one edge first, so the graph holds exactly the recorded pairs; the
    remainder up to the target count is spread over the pairs in proportion to
    how many documents each connects, so the large collections stay the busy ones.
    """
    edges = {c: [] for c in EDGE_PAIRS}
    for edge_name, pairs in EDGE_PAIRS.items():
        target = max(EDGE_TARGET_COUNT.get(edge_name, 10), len(pairs))
        seen = set()

        def add(from_coll: str, to_coll: str) -> bool:
            fdoc, tdoc = gen.rng.choice(vertices[from_coll]), gen.rng.choice(vertices[to_coll])
            frm_id, to_id = f"{from_coll}/{fdoc['_key']}", f"{to_coll}/{tdoc['_key']}"
            if frm_id == to_id or (frm_id, to_id) in seen:
                return False
            seen.add((frm_id, to_id))
            edges[edge_name].append(gen.build_edge(edge_name, frm_id, to_id))
            return True

        for from_coll, to_coll in pairs:
            # A self-pair (role -> role) can draw the same document twice; retry.
            if not any(add(from_coll, to_coll) for _ in range(WIRE_ATTEMPTS_PER_EDGE)):
                raise RuntimeError(f"could not wire {edge_name} {from_coll} -> {to_coll}: "
                                   f"too few distinct documents")
        weights = [len(vertices[frm]) * len(vertices[to]) for frm, to in pairs]
        attempts = 0
        while len(edges[edge_name]) < target and attempts < target * WIRE_ATTEMPTS_PER_EDGE:
            attempts += 1
            add(*gen.rng.choices(pairs, weights=weights)[0])
    return edges


def tag_collection(vertices: dict) -> None:
    """Stamp each vertex doc with its own collection name (used to build _from/_to
    without threading the collection name through every call site)."""
    for coll, docs in vertices.items():
        for d in docs:
            d["_collection"] = coll


# --------------------------------------------------------------------------
# Layer 2 — planted scenarios (deterministic keys; guarantee each query hits)
# --------------------------------------------------------------------------
def plant_scenarios(gen: Gen, vertices: dict, edges: dict) -> dict:
    """Add fixed-key entities/edges so every one of the 13 restored queries
    (queries/pg/*.aql) returns a non-empty, structurally correct result.
    Returns the fictitious seed ARNs so callers (e.g. save_queries.py) can be
    kept in sync — see docs/synthetic-data.md."""

    def v(coll, key, name=None, **kw):
        # Default name is a readable hyphenation of the key; callers that need a
        # PREDICTABLE cross-file ARN (q6/q7/q8 — referenced in other tracked
        # files) pass an explicit `name` instead of relying on this default.
        name = name or key.replace("acme_", "acme-").replace("_", "-")
        d = gen.build_vertex(coll, 0, key=key, name=name, **kw)
        d["_collection"] = coll
        vertices[coll].append(d)
        return d

    def e(coll, frm, to, **kw):
        d = gen.build_edge(coll, f"{frm['_collection']}/{frm['_key']}",
                            f"{to['_collection']}/{to['_key']}", **kw)
        edges[coll].append(d)
        return d

    seed_arns = {}

    # Q1 — KMS-encrypted bucket WITH modeled access (so the visualizer panel copy
    # — which filters to buckets with access — has something to draw).
    q1_bucket = v("aws_s3_bucket", "acme_seed_q1_bucket",
                  default_encryption_type="aws:kms", kms_master_key_id=f"arn:aws:kms:us-east-1:{ACCOUNT_ID}:key/seed-q1",
                  sensitive_data=False, is_publicly_accessible=False)
    q1_role = v("aws_iam_role", "acme_seed_q1_role", is_administrator=False)
    e("HAS_ACCESS", q1_role, q1_bucket)

    # Q2 — unencrypted EBS volume attached to an EC2 instance.
    q2_ec2 = v("aws_ec2_instance", "acme_seed_q2_ec2", is_publicly_accessible=False)
    q2_vol = v("aws_ebs_volume", "acme_seed_q2_volume", encrypted=False)
    e("BOUND_TO", q2_vol, q2_ec2)

    # Q3/Q4 — public EC2 -> LINKED_TO -> instance profile -> ACTS_AS -> admin
    # role -> HAS_ACCESS -> sensitive S3 bucket. Serves both Q3 (sensitive bucket
    # reachability) and Q4 (admin-role reachability) from the same chain.
    q34_ec2 = v("aws_ec2_instance", "acme_seed_q34_ec2", is_publicly_accessible=True)
    q34_profile = v("aws_iam_instance_profile", "acme_seed_q34_profile")
    q34_role = v("aws_iam_role", "acme_seed_q34_role", is_administrator=True)
    q34_bucket = v("aws_s3_bucket", "acme_seed_q34_bucket", sensitive_data=True,
                   default_encryption_type="AES256", kms_master_key_id="none")
    e("LINKED_TO", q34_ec2, q34_profile)
    e("ACTS_AS", q34_profile, q34_role)
    e("HAS_ACCESS", q34_role, q34_bucket)

    # Q5 — public Lambda -> LINKED_TO -> admin role.
    q5_lambda = v("aws_lambda_function", "acme_seed_q5_lambda", is_publicly_accessible=True)
    q5_role = v("aws_iam_role", "acme_seed_q5_role", is_administrator=True)
    e("LINKED_TO", q5_lambda, q5_role)

    # Q6 — named role -> MAY_ASSUME (2-hop, role-to-role) -> HAS_ACCESS -> EC2.
    q6_role0 = v("aws_iam_role", "acme_seed_q6_role0", name="acme-assume-seed")
    q6_role1 = v("aws_iam_role", "acme_seed_q6_role1")
    q6_role2 = v("aws_iam_role", "acme_seed_q6_role2")
    q6_ec2 = v("aws_ec2_instance", "acme_seed_q6_ec2")
    e("MAY_ASSUME", q6_role0, q6_role1)
    e("MAY_ASSUME", q6_role1, q6_role2)
    e("HAS_ACCESS", q6_role2, q6_ec2)
    seed_arns["q6_role_arn"] = q6_role0["resource_uid"]

    # Q7 — named bucket <- HAS_ACCESS <- roleA <- MAY_ASSUME(x3) <- roleB,C,D.
    # The query's depth filter (p.edges[2]...) only matches EXACTLY 3-hop
    # MAY_ASSUME chains, so this must be a chain of 3, not fewer.
    q7_bucket = v("aws_s3_bucket", "acme_seed_q7_bucket", name="acme-audit-logs-demo", sensitive_data=False)
    q7_roleA = v("aws_iam_role", "acme_seed_q7_roleA")
    q7_roleB = v("aws_iam_role", "acme_seed_q7_roleB")
    q7_roleC = v("aws_iam_role", "acme_seed_q7_roleC")
    q7_roleD = v("aws_iam_role", "acme_seed_q7_roleD")
    e("HAS_ACCESS", q7_roleA, q7_bucket)
    e("MAY_ASSUME", q7_roleB, q7_roleA)
    e("MAY_ASSUME", q7_roleC, q7_roleB)
    e("MAY_ASSUME", q7_roleD, q7_roleC)
    seed_arns["q7_bucket_arn"] = q7_bucket["resource_uid"]

    # Q8 — named user -> MAY_ASSUME -> role -> HAS_ACCESS -> named bucket
    # (depth 2, within the K_PATHS 1..2 bound).
    q8_user = v("aws_iam_user", "acme_seed_q8_user", name="acme-edge-svc-demo")
    q8_role = v("aws_iam_role", "acme_seed_q8_role")
    q8_bucket = v("aws_s3_bucket", "acme_seed_q8_bucket", name="acme-public-assets-demo")
    e("MAY_ASSUME", q8_user, q8_role)
    e("HAS_ACCESS", q8_role, q8_bucket)
    seed_arns["q8_user_arn"] = q8_user["resource_uid"]
    seed_arns["q8_bucket_arn"] = q8_bucket["resource_uid"]

    # Q9 — general "all principals -> S3" density; served by Q1/Q3/Q4/Q7's
    # HAS_ACCESS edges plus the general population's HAS_ACCESS wiring. No
    # separate planting needed (verified non-empty in end-to-end test).

    # Q10 — exact 5-hop chain: role -MAY_ASSUME-> role -MAY_WRITE-> ec2
    # -LINKED_TO-> profile -ACTS_AS-> role -MAY_READ-> bucket.
    q10_r0 = v("aws_iam_role", "acme_seed_q10_r0", is_administrator=False)
    q10_r1 = v("aws_iam_role", "acme_seed_q10_r1")
    q10_ec2 = v("aws_ec2_instance", "acme_seed_q10_ec2")
    q10_profile = v("aws_iam_instance_profile", "acme_seed_q10_profile")
    q10_r2 = v("aws_iam_role", "acme_seed_q10_r2")
    q10_bucket = v("aws_s3_bucket", "acme_seed_q10_bucket")
    e("MAY_ASSUME", q10_r0, q10_r1)
    e("MAY_WRITE", q10_r1, q10_ec2)
    e("LINKED_TO", q10_ec2, q10_profile)
    e("ACTS_AS", q10_profile, q10_r2)
    e("MAY_READ", q10_r2, q10_bucket)

    # Q11 — Lambda tagged account:prod -> LINKED_TO -> role -> HAS_ACCESS ->
    # sensitive S3 bucket.
    q11_lambda = v("aws_lambda_function", "acme_seed_q11_lambda",
                   tags={"account": "prod", "name": "acme-seed-q11-lambda"})
    q11_role = v("aws_iam_role", "acme_seed_q11_role")
    q11_bucket = v("aws_s3_bucket", "acme_seed_q11_bucket", sensitive_data=True)
    e("LINKED_TO", q11_lambda, q11_role)
    e("HAS_ACCESS", q11_role, q11_bucket)

    # Q12 — privilege escalation: an admin role that is itself MAY_ASSUME'd by
    # another admin role (0-hop closure of the query's neighbor-then-r pattern).
    q12_adminA = v("aws_iam_role", "acme_seed_q12_adminA", is_administrator=True)
    q12_adminB = v("aws_iam_role", "acme_seed_q12_adminB", is_administrator=True)
    e("MAY_ASSUME", q12_adminB, q12_adminA)

    # Q13 — circular trust: A -> B -> C -> A via MAY_ASSUME, with key ordering
    # chosen so the query's `_from < _to` / `_to < _to` lexicographic filters
    # are satisfied (A < B and C < B, by construction of the key suffixes).
    q13_a = v("aws_iam_role", "acme_circuit_0")
    q13_b = v("aws_iam_role", "acme_circuit_2")
    q13_c = v("aws_iam_role", "acme_circuit_1")
    e("MAY_ASSUME", q13_a, q13_b)
    e("MAY_ASSUME", q13_b, q13_c)
    e("MAY_ASSUME", q13_c, q13_a)

    return seed_arns


def build_dataset(seed: int) -> tuple:
    """Pure, deterministic build: (vertices by collection, edges by collection, seed ARNs)."""
    gen = Gen(seed)
    vertices = generate_population(gen)
    tag_collection(vertices)
    edges = wire_general_edges(gen, vertices)
    seed_arns = plant_scenarios(gen, vertices, edges)
    return vertices, edges, seed_arns


# --------------------------------------------------------------------------
# Load into ArangoDB
# --------------------------------------------------------------------------
def ensure_database(env: dict, name: str | None = None) -> None:
    """Create database `name` (default: ARANGO_DATABASE) on a fresh server so
    clone -> generate just works.

    Needs _system access; when the account can't list databases (common on managed
    deployments) the database is assumed to exist and the normal connect reports it
    if it doesn't.
    """
    name = name or database_name(env)
    sys_db = connect(env, "_system")
    try:
        if sys_db.has_database(name):
            return
    except DatabaseListError as exc:
        print(f"note: cannot list databases ({exc.error_message}); assuming '{name}' exists")
        return
    try:
        sys_db.create_database(name)
    except DatabaseCreateError as exc:
        raise SystemExit(f"database '{name}' does not exist and could not be created "
                         f"({exc.error_message}). Create it, or set ARANGO_DATABASE to an "
                         f"existing empty database.") from None
    print(f"created database '{name}'")


def load_graph(env: dict, db_name: str, graph: str, edge_defs: dict, vertices: dict,
               edges: dict, index_specs: list, reset: bool) -> None:
    """Create `graph` in database `db_name` and fill it.

    `edge_defs` maps each edge collection to its (from collections, to
    collections); `vertices` / `edges` map collection -> documents; `index_specs`
    is a list of (collection, persistent-index definition). Refuses to touch an
    existing graph unless `reset`, which drops it with its collections first.
    """
    ensure_database(env, db_name)
    db = connect(env, db_name)

    graph_exists = db.has_graph(graph)
    if graph_exists and not reset:
        print(f"ABORT: graph '{graph}' already exists in database '{db_name}'. Pass --reset to "
              f"drop and regenerate, or point at an empty database.")
        sys.exit(1)
    if graph_exists and reset:
        print(f"--reset: dropping existing graph '{graph}' and its collections")
        db.delete_graph(graph, drop_collections=True)

    vertex_collections = sorted({c for frm, to in edge_defs.values() for c in frm + to})
    for coll in vertex_collections:
        if not db.has_collection(coll):
            db.create_collection(coll)
    for edge_name in edge_defs:
        if not db.has_collection(edge_name):
            db.create_collection(edge_name, edge=True)

    db.create_graph(graph, edge_definitions=[
        {"edge_collection": name, "from_vertex_collections": frm, "to_vertex_collections": to}
        for name, (frm, to) in edge_defs.items()
    ])

    for coll, docs in {**vertices, **edges}.items():
        if docs:
            db.collection(coll).insert_many(docs, overwrite=True)
    for coll, spec in index_specs:
        db.collection(coll).add_index(spec)

    total_v = sum(len(d) for d in vertices.values())
    total_e = sum(len(d) for d in edges.values())
    print(f"loaded graph '{graph}': {total_v} vertices across "
          f"{len(vertex_collections)} collections, {total_e} edges across "
          f"{len(edge_defs)} collections; {len(index_specs)} baseline indexes")


def load_into_arango(env: dict, vertices: dict, edges: dict, reset: bool) -> None:
    clean = {coll: [{k: v for k, v in d.items() if k != "_collection"} for d in docs]
             for coll, docs in vertices.items()}
    load_graph(env, database_name(env), GRAPH, EDGE_DEFS, clean, edges, baseline_indexes(), reset)


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--reset", action="store_true",
                    help=f"drop an existing '{GRAPH}' graph and its collections first")
    reset = ap.parse_args().reset
    env = load_env()
    seed = int(env.get("SYNTHETIC_SEED", "42"))

    vertices, edges, seed_arns = build_dataset(seed)

    load_into_arango(env, vertices, edges, reset)

    print(f"\nseed={seed} (SYNTHETIC_SEED) — deterministic, rerun reproduces identical data")
    print("planted seed ARNs (for queries/pg/q06-q08.aql bind variables):")
    for k, arn in seed_arns.items():
        print(f"  {k}: {arn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
