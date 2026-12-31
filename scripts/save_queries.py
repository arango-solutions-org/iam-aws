#!/usr/bin/env python3
"""Persist a query suite into the visualizer's _queries collection.

Reads the suite's query files, parameterizes dataset-specific literals as bind
variables, and UPSERTs each into _queries under a stable key (idempotent - FR-2).

  --suite pg   queries/pg/*.aql  for graph IAM_DEMO in ARANGO_DATABASE (default)
  --suite aws  queries/aws/*.aql for graph IAM_AWS in ARANGO_AWS_DATABASE

Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD/DATABASE).
"""

import re
import sys
from pathlib import Path

from _common import SUITES, Suite, connect, load_env, parser, suite_argument
from _visualizer import ensure_collection, now_iso

QUERY_DIR = SUITES["pg"].query_dir   # the application graph's suite, the default
GRAPH_ID = SUITES["pg"].graph

# FR-3.2: the Graph Visualizer canvas only renders vertices, edges, or path
# objects, and degrades on very large result sets. The analytic suite in
# queries/pg/*.aql is the FR-1.5 regression baseline and stays byte-identical;
# the transforms below adjust only the PANEL COPY stored in `_queries`:
#   - VISUAL_OVERRIDES replaces queryText wholesale where the analytic form is
#     not renderable (id-arrays, hand-built {vertices, edges} objects).
#   - VISUAL_REPLACEMENTS applies literal substitutions (LIMIT caps) where the
#     analytic form renders but returns too many rows for a canvas.
# Both run BEFORE PARAMETERIZE so literal->bind substitution still applies.
VISUAL_LIMIT = 250

VISUAL_OVERRIDES = {
    # Analytic form is a compliance list (vertices only) and most KMS buckets
    # have no modeled access edges — the canvas showed a field of orphans.
    # Panel copy: only buckets WITH modeled access, drawn with the roles that
    # can reach them (verified 2026-07-13).
    "q01_s3_kms_encryption.aql": """\
WITH aws_iam_role
FOR n_0 IN aws_s3_bucket
  FILTER n_0.tenant_id == 2 AND n_0.default_encryption_type == "aws:kms"
  LET access = (FOR v, e IN 1..1 INBOUND n_0 HAS_ACCESS, MAY_READ, MAY_WRITE LIMIT 25 RETURN e)
  FILTER LENGTH(access) > 0
  LIMIT 50
  FOR e IN access
    RETURN e""",
    # Analytic form returns {vertices: APPEND(...), edges: APPEND(...)} objects,
    # which the visualizer does not render. Return the path edges instead — the
    # canvas resolves their endpoint vertices automatically.
    "q06_blast_radius_role_to_ec2.aql": """\
WITH aws_dynamodb, aws_ec2_instance, aws_eni, aws_iam_group,
     aws_iam_instance_profile, aws_iam_role, aws_iam_user, aws_lambda_function,
     aws_rds_cluster, aws_rds_instance, aws_redshift_cluster, aws_s3_bucket
FOR r IN aws_iam_role
  FILTER r.resource_uid == 'arn:aws:iam::100000000002:role/acme-assume-seed'
  FOR role, roleEdge, rolePath IN 1..3 OUTBOUND r MAY_ASSUME
    FILTER rolePath.edges[*].target_kind ALL == 'aws_iam_role'
    FOR ec2, ec2Edge IN 1..1 OUTBOUND role HAS_ACCESS
      FILTER ec2Edge.target_kind == 'aws_ec2_instance'
      LIMIT 250
      FOR edge IN APPEND(rolePath.edges, [ec2Edge])
        RETURN edge""",
    # Analytic form returns only the MAY_ASSUME path `p`, so the target bucket
    # (outer-loop seed) and the role->bucket HAS_ACCESS edge never render. Panel
    # copy flattens canAccess + the path edges so the bucket appears as an endpoint.
    # Also broadens the analytic's depth-3-ONLY filter (`p.edges[2]...`, which
    # required a 3-hop assumer and hid direct/short-chain accessors) to the full
    # 1..3-hop reverse reachability the query name promises, with canAccess emitted
    # per intermediate role so all direct accessors show, not only depth-3 ones.
    "q07_reverse_blast_radius_s3.aql": """\
WITH aws_iam_role, aws_iam_user, aws_s3_bucket
FOR s3 IN aws_s3_bucket
  FILTER s3.resource_uid == 'arn:aws:s3:::acme-audit-logs-demo' AND s3.is_retired == false
  FOR intermediateRole, canAccess IN 1 INBOUND s3 HAS_ACCESS
    FILTER canAccess.source_kind == "aws_iam_role"
    LET chain = (
      FOR v, e, p IN 1..3 INBOUND intermediateRole MAY_ASSUME
        FILTER p.edges[*].source_kind ALL == "aws_iam_role"
        FILTER v.is_retired == false
        FOR edge IN p.edges RETURN edge)
    FOR edge IN APPEND([canAccess], chain)
      RETURN DISTINCT edge""",
    "q09_all_principals_to_s3.aql": """\
WITH aws_iam_role, aws_iam_user
FOR s3 IN aws_s3_bucket
  FILTER s3.tenant_id == 2 AND s3.is_retired == false
  FOR role, canAccess, canAccessPath IN 1 INBOUND s3 HAS_ACCESS
    FILTER role.tenant_id == 2 AND
      role.is_retired == false AND
      canAccess.source_kind == "aws_iam_role"
    FOR node, edge, p IN 1..2 INBOUND role GRAPH 'IAM_DEMO'
      LIMIT 250
      FOR out IN APPEND([canAccess], p.edges)
        RETURN out""",
    # Analytic form dedups via COLLECT and returns {vertices, edges} objects
    # (too many to draw). Panel copy: plain escalation paths into admin roles, capped.
    "q12_privilege_escalation.aql": """\
WITH aws_iam_role, aws_iam_user
FOR admin IN aws_iam_role
  FILTER admin.is_administrator == true
  FILTER admin.tenant_id == 2
  FILTER admin.is_retired == false
  FILTER admin.record_state == 1
  FOR v, e, p IN 1..3 INBOUND admin MAY_ASSUME
    FILTER p.edges[*].source_kind ALL IN ["aws_iam_role", "aws_iam_user"]
    LIMIT 250
    RETURN p""",
    # Analytic form returns [_id, _id, _id] arrays — not renderable. Return the
    # three cycle edges (subsumes the former iam_q13v visual variant).
    "q13_circular_trust.aql": """\
FOR a_to_b IN MAY_ASSUME
  FILTER a_to_b._from < a_to_b._to
  FOR b_to_c IN MAY_ASSUME
    FILTER b_to_c._from == a_to_b._to
    FILTER b_to_c._to < a_to_b._to
    FOR c_to_a IN MAY_ASSUME
      FILTER c_to_a._to == a_to_b._from
        AND c_to_a._from == b_to_c._to
      FOR e IN [a_to_b, b_to_c, c_to_a]
        RETURN e""",
}

# Panel-copy description overrides where the visual variant's semantics differ
# from the analytic query's header description.
VISUAL_DESCRIPTIONS = {
    "q01_s3_kms_encryption.aql": (
        "KMS-encrypted S3 buckets that have modeled access, drawn with the IAM "
        "roles that can reach them (HAS_ACCESS / MAY_READ / MAY_WRITE). Buckets "
        "with no modeled access relationships are omitted."
    ),
}

VISUAL_REPLACEMENTS = {
    # many paths -> cap.
    "q02_unencrypted_ebs_on_instances.aql": [
        ("    RETURN p", f"    LIMIT {VISUAL_LIMIT}\n    RETURN p")],
    # many K_PATHS paths -> cap.
    "q08_reachability_user_to_s3.aql": [
        ("      RETURN p", f"      LIMIT {VISUAL_LIMIT}\n      RETURN p")],
    # Analytic LIMIT 5000 -> canvas cap.
    "q10_nonadmin_write_chain.aql": [
        ("LIMIT 5000", f"LIMIT {VISUAL_LIMIT}")],
    # many paths -> cap.
    "q11_tagged_lambda_role_sensitive_s3.aql": [
        ("    RETURN p", f"    LIMIT {VISUAL_LIMIT}\n    RETURN p")],
}

# ---------------------------------------------------------------- AWS-ontology suite
# The same panel copies for queries/aws/*.aql (graph IAM_AWS). Each mirrors the
# entry above it is named after; tests/e2e/test_aws_graph.py checks that the two
# return the same edges and paths.
AWS_VISUAL_OVERRIDES = {
    "q01_s3_kms_encryption.aql": """\
WITH IAMRole, IAMUser
FOR bucket IN S3Bucket
  FILTER bucket.tenantId == 2 AND bucket.defaultEncryptionType == "aws:kms"
  LET access = (FOR v, e IN 1..1 INBOUND bucket hasEffectiveAccess, canRead, canWrite LIMIT 25 RETURN e)
  FILTER LENGTH(access) > 0
  LIMIT 50
  FOR e IN access
    RETURN e""",
    "q06_blast_radius_role_to_ec2.aql": """\
WITH DynamoDBTable, EC2Instance, IAMGroup, IAMInstanceProfile, IAMRole, IAMUser,
     LambdaFunction, NetworkInterface, RDSCluster, RDSInstance, RedshiftCluster,
     S3Bucket
FOR r IN IAMRole
  FILTER r.arn == 'arn:aws:iam::100000000002:role/acme-assume-seed'
  FOR role, roleEdge, rolePath IN 1..3 OUTBOUND r canAssumeRole
    FOR ec2, ec2Edge IN 1..1 OUTBOUND role hasEffectiveAccess
      FILTER ec2Edge.destinationClass == 'EC2Instance'
      LIMIT 250
      FOR edge IN APPEND(rolePath.edges, [ec2Edge])
        RETURN edge""",
    "q07_reverse_blast_radius_s3.aql": """\
WITH IAMRole, IAMUser
FOR s3 IN S3Bucket
  FILTER s3.arn == 'arn:aws:s3:::acme-audit-logs-demo' AND s3.isRetired == false
  FOR intermediateRole, canAccess IN 1 INBOUND s3 hasEffectiveAccess
    FILTER canAccess.sourceClass == "IAMRole"
    LET chain = (
      FOR v, e, p IN 1..3 INBOUND intermediateRole canAssumeRole
        FILTER p.edges[*].sourceClass ALL == "IAMRole"
        FILTER v.isRetired == false
        FOR edge IN p.edges RETURN edge)
    FOR edge IN APPEND([canAccess], chain)
      RETURN DISTINCT edge""",
    "q12_privilege_escalation.aql": """\
WITH IAMRole, IAMUser
FOR admin IN IAMRole
  FILTER admin.isAdministrator == true
  FILTER admin.tenantId == 2
  FILTER admin.isRetired == false
  FILTER admin.recordState == 1
  FOR v, e, p IN 1..3 INBOUND admin canAssumeRole
    LIMIT 250
    RETURN p""",
    "q13_circular_trust.aql": """\
FOR a_to_b IN canAssumeRole
  FILTER a_to_b._from < a_to_b._to
  FOR b_to_c IN canAssumeRole
    FILTER b_to_c._from == a_to_b._to
    FILTER b_to_c._to < a_to_b._to
    FOR c_to_a IN canAssumeRole
      FILTER c_to_a._to == a_to_b._from
        AND c_to_a._from == b_to_c._to
      FOR e IN [a_to_b, b_to_c, c_to_a]
        RETURN e""",
}

AWS_VISUAL_DESCRIPTIONS = {
    "q01_s3_kms_encryption.aql": (
        "KMS-encrypted S3 buckets that have modeled access, drawn with the IAM "
        "principals that can reach them (hasEffectiveAccess / canRead / canWrite). "
        "Buckets with no modeled access relationships are omitted."
    ),
}

AWS_VISUAL_REPLACEMENTS = {
    **VISUAL_REPLACEMENTS,   # the same four LIMIT caps: the ported files keep those lines
    # The analytic form returns {vertices, edges} objects. Same panel copy as the
    # q09 override above, made by substitution so the property list of
    # queries/aws/q09 (derived from the mapping) is not written out a second time.
    "q09_all_principals_to_s3.aql": [
        ("""      LIMIT 5000
      RETURN {vertices: APPEND(canAccessPath.vertices, p.vertices),
              edges: APPEND(canAccessPath.edges, p.edges)}""",
         f"""      LIMIT {VISUAL_LIMIT}
      FOR out IN APPEND([canAccess], p.edges)
        RETURN out""")],
}

# suite name -> (overrides, description overrides, replacements)
PANEL_COPY = {
    "pg": (VISUAL_OVERRIDES, VISUAL_DESCRIPTIONS, VISUAL_REPLACEMENTS),
    "aws": (AWS_VISUAL_OVERRIDES, AWS_VISUAL_DESCRIPTIONS, AWS_VISUAL_REPLACEMENTS),
}

# Literal -> bind-variable substitutions per query file (FR-2.1). Both suites
# use the same literals, so one table serves both.
# ARNs are the FICTITIOUS seed identifiers planted by
# scripts/generate_synthetic_data.py (see docs/synthetic-data.md) — keep in sync
# if the generator's scenario names ever change.
PARAMETERIZE = {
    "q06_blast_radius_role_to_ec2.aql": {
        "'arn:aws:iam::100000000002:role/acme-assume-seed'": (
            "@roleArn",
            {"roleArn": "arn:aws:iam::100000000002:role/acme-assume-seed"},
        ),
    },
    "q07_reverse_blast_radius_s3.aql": {
        "'arn:aws:s3:::acme-audit-logs-demo'": (
            "@bucketArn",
            {"bucketArn": "arn:aws:s3:::acme-audit-logs-demo"},
        ),
    },
    "q08_reachability_user_to_s3.aql": {
        '"arn:aws:iam::100000000002:user/acme-edge-svc-demo"': (
            "@userArn",
            {"userArn": "arn:aws:iam::100000000002:user/acme-edge-svc-demo"},
        ),
        '"arn:aws:s3:::acme-public-assets-demo"': ("@bucketArn", {"bucketArn": "arn:aws:s3:::acme-public-assets-demo"}),
    },
    "q11_tagged_lambda_role_sensitive_s3.aql": {
        '"prod"': ("@accountTag", {"accountTag": "prod"}),
    },
}


def parse_query_file(path: Path, suite: Suite = SUITES["pg"]) -> dict:
    """The Visualizer `_queries` document for one query file of `suite`."""
    overrides, descriptions, replacements = PANEL_COPY[suite.name]
    text = path.read_text()
    header = [l[2:].strip() for l in text.splitlines() if l.startswith("//")]
    # First header line: "Qn - <description>"
    m = re.match(r"Q(\d+)\s*-\s*(.*)", header[0])
    num, desc = int(m.group(1)), m.group(2).strip()
    # Continuation lines up to the "Port:" / "From queries/..." line belong to the description.
    for line in header[1:]:
        if line.startswith(("Source:", "Port:", "From queries/")):
            break
        desc += " " + line.strip()

    body = "\n".join(l for l in text.splitlines() if not l.startswith("//")).strip()
    # Visualizer-safe panel copy (FR-3.2) — see VISUAL_* docs above.
    if path.name in overrides:
        body = overrides[path.name]
    for old, new in replacements.get(path.name, []):
        if old not in body:
            raise ValueError(f"{path.name}: VISUAL_REPLACEMENTS anchor {old!r} not found")
        body = body.replace(old, new, 1)
    bind_vars: dict = {}
    for literal, (var, defaults) in PARAMETERIZE.get(path.name, {}).items():
        if literal in body:
            body = body.replace(literal, var)
            bind_vars.update(defaults)
    return {
        # NFR-6: namespace shared-DB visualizer objects; stable key for idempotent
        # upsert + precise teardown.
        "_key": f"{suite.key_prefix}_q{num:02d}",
        "name": f"IAM — Q{num:02d} {desc}",
        # User-facing description: the header text, or a panel-specific override.
        "description": descriptions.get(path.name, desc),
        "graphId": suite.graph,
        "queryText": body,
        "bindVariables": bind_vars,
    }


def main() -> None:
    ap = parser(__doc__)
    suite_argument(ap)
    suite = SUITES[ap.parse_args().suite]
    env = load_env()
    db = connect(env, suite.database(env))

    docs = [parse_query_file(p, suite) for p in sorted(suite.query_dir.glob("q*.aql"))]
    now = now_iso()
    ensure_collection(db, "_queries")  # absent until the web UI first opens it

    # One-time cleanup of legacy un-prefixed docs from an earlier run (names "Qnn …",
    # auto keys), superseded by the namespaced "IAM — Qnn …" docs with stable keys.
    removed = db.aql.execute(
        """FOR q IN _queries
             FILTER q.graphId == @g AND q.name =~ '^Q[0-9]' AND !STARTS_WITH(q._key, @prefix)
             REMOVE q IN _queries RETURN 1""",
        bind_vars={"g": suite.graph, "prefix": f"{suite.key_prefix}_q"},
    )
    n_removed = len(list(removed))
    if n_removed:
        print(f"cleaned up {n_removed} legacy un-prefixed docs")

    result = db.aql.execute(
        """
        FOR q IN @docs
          UPSERT { _key: q._key }
            INSERT MERGE(q, { createdAt: @now, updatedAt: @now })
            UPDATE MERGE(q, { updatedAt: @now })
            IN _queries
          RETURN { name: q.name, action: OLD ? "updated" : "created" }
        """,
        bind_vars={"docs": docs, "now": now},
    )
    for row in result:
        print(f"{row['action']}: {row['name']}")


if __name__ == "__main__":
    sys.exit(main())
