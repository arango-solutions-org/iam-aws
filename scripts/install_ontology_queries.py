#!/usr/bin/env python3
"""Install Visualizer saved queries for the IAM_ONTOLOGY graph (FR-7 companion).

Targets the dedicated IAM_ONTOLOGY database. Installs, idempotently:
- 7 saved queries in `_queries` (keys iam_ont_q01..q07), all returning EDGES so
  the canvas renders them (the Visualizer resolves endpoint vertices).
- `_viewpointQueries` links to the graph's viewpoint so they appear in the
  Queries panel.

Query design notes (verified live 2026-07-13):
- unionOf edges run anonymous-union-class -> member-class, so "which properties
  reach class X" must check range/domain edges hitting X directly AND those
  hitting a union class that has a unionOf edge to X.
- Literals (aws_s3_bucket, aws_iam_role, MAY_ASSUME) are inlined, not bind
  variables — exemplars users can edit in the panel.
- subClassOf also attaches a class to its owl:Restriction nodes (the per-source
  endpoint pairs, see scripts/build_ontology.py). Those are anonymous and are
  not ancestors, so the hierarchy queries (q06, q07) leave them out.
- A restriction's targets can be a union class too, which no domain or range edge
  reaches. The full map (q02) draws only the unions that one does reach; the
  others would hang on the canvas attached to nothing.

Teardown: scripts/teardown_ontology_queries.py (NFR-6).
Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD).
"""

import sys

from _common import connect, load_env, ontology_database_name, parser
from _visualizer import ensure_collection, ensure_viewpoint, now_iso

GRAPH = "IAM_ONTOLOGY"

QUERIES = [
    {
        "_key": "iam_ont_q01",
        "name": "Ontology — Schema map (domain & range)",
        "description": "Every object property with its domain and range classes — "
                       "the whole IAM schema on one canvas (40 edges).",
        "queryText": """\
LET opClass = FIRST(FOR cl IN Class FILTER cl._label == "ObjectProperty" RETURN cl._id)
LET objProps = (FOR t IN type FILTER t._to == opClass RETURN t._from)
FOR e IN UNION((FOR d IN domain FILTER d._from IN objProps RETURN d),
               (FOR r IN range FILTER r._from IN objProps RETURN r))
  RETURN e""",
    },
    {
        "_key": "iam_ont_q02",
        "name": "Ontology — Full schema map (objects + attributes)",
        "description": "The entire ontology: every object AND datatype property's "
                       "domain and range, plus the members of each owl:unionOf "
                       "class they point at. Datatype "
                       "(literal) properties appear with their xsd type ranges "
                       "(string/integer/boolean); object properties link class to "
                       "class. 318 edges.",
        "queryText": """\
LET ends = UNION_DISTINCT((FOR d IN domain RETURN d._to), (FOR r IN range RETURN r._to))
FOR e IN UNION((FOR d IN domain RETURN d),
               (FOR r IN range RETURN r),
               (FOR u IN unionOf FILTER u._from IN ends RETURN u))
  RETURN e""",
    },
    {
        "_key": "iam_ont_q03",
        "name": "Ontology — Which properties can point at S3 buckets?",
        "description": "Object properties whose range includes aws_s3_bucket, "
                       "directly or via a union class. Edit the _label literal to "
                       "profile a different class.",
        "queryText": """\
FOR c IN Class
  FILTER c._label == "aws_s3_bucket"
  LET direct = (FOR r IN range FILTER r._to == c._id RETURN r)
  LET via_union = (
    FOR u IN unionOf FILTER u._to == c._id
      FOR r IN range FILTER r._to == u._from
        FOR e IN [u, r] RETURN e)
  FOR e IN UNION(direct, via_union)
    RETURN e""",
    },
    {
        "_key": "iam_ont_q04",
        "name": "Ontology — What can an IAM role do?",
        "description": "Object properties whose domain includes aws_iam_role, "
                       "directly or via a union class. Edit the _label literal to "
                       "profile a different class.",
        "queryText": """\
LET opClass = FIRST(FOR cl IN Class FILTER cl._label == "ObjectProperty" RETURN cl._id)
LET objProps = (FOR t IN type FILTER t._to == opClass RETURN t._from)
FOR c IN Class
  FILTER c._label == "aws_iam_role"
  LET direct = (FOR d IN domain FILTER d._to == c._id AND d._from IN objProps RETURN d)
  LET via_union = (
    FOR u IN unionOf FILTER u._to == c._id
      FOR d IN domain FILTER d._to == u._from AND d._from IN objProps
        FOR e IN [u, d] RETURN e)
  FOR e IN UNION(direct, via_union)
    RETURN e""",
    },
    {
        "_key": "iam_ont_q07",
        "name": "Ontology — Attributes of S3 buckets (incl. inherited)",
        "description": "Datatype properties applying to aws_s3_bucket: its own "
                       "attributes plus those inherited through the subClassOf "
                       "chain (e.g. tenant_id via AWSResource), with xsd ranges. "
                       "Edit the _label literal to profile a different class.",
        "queryText": """\
WITH Class, Property
LET dtpClass = FIRST(FOR cl IN Class FILTER cl._label == "DatatypeProperty" RETURN cl._id)
LET dtpProps = (FOR t IN type FILTER t._to == dtpClass RETURN t._from)
LET restrictionClass = FIRST(FOR cl IN Class FILTER cl._label == "Restriction" RETURN cl._id)
LET restrictions = (FOR t IN type FILTER t._to == restrictionClass RETURN t._from)
FOR c IN Class
  FILTER c._label == "aws_s3_bucket"
  LET ancestry = (FOR v, e, p IN 0..6 OUTBOUND c subClassOf
                    FILTER v._id NOT IN restrictions
                    RETURN {id: v._id, edge: e})
  LET ancestorIds = ancestry[*].id
  LET subEdges = (FOR a IN ancestry FILTER a.edge != null RETURN a.edge)
  LET unions = (FOR u IN unionOf FILTER u._to IN ancestorIds RETURN u)
  LET domEdges = (FOR d IN domain
                    FILTER d._from IN dtpProps
                    FILTER d._to IN APPEND(ancestorIds, unions[*]._from)
                    RETURN d)
  LET usedUnions = (FOR u IN unions FILTER u._from IN domEdges[*]._to RETURN u)
  LET rangeEdges = (FOR r IN range FILTER r._from IN domEdges[*]._from RETURN r)
  FOR e IN UNION(subEdges, domEdges, usedUnions, rangeEdges)
    RETURN e""",
    },
    {
        "_key": "iam_ont_q06",
        "name": "Ontology — Class hierarchy (subClassOf)",
        "description": "The full class taxonomy: IAM classes bridged into the AWS "
                       "Resource Ontology's category hierarchy (StorageResource, "
                       "ComputeResource, ...) via rdfs:subClassOf.",
        "queryText": """\
LET restrictionClass = FIRST(FOR cl IN Class FILTER cl._label == "Restriction" RETURN cl._id)
LET restrictions = (FOR t IN type FILTER t._to == restrictionClass RETURN t._from)
FOR e IN subClassOf
  FILTER e._to NOT IN restrictions
  RETURN e""",
    },
    {
        "_key": "iam_ont_q05",
        "name": "Ontology — Property profile: MAY_ASSUME",
        "description": "One property's domain and range, with union classes "
                       "expanded to their members. Edit the _label literal to "
                       "profile a different property.",
        "queryText": """\
FOR p IN Property
  FILTER p._label == "MAY_ASSUME"
  LET dr = (FOR e IN UNION((FOR d IN domain FILTER d._from == p._id RETURN d),
                           (FOR r IN range FILTER r._from == p._id RETURN r)) RETURN e)
  LET unions = (FOR e IN dr FOR u IN unionOf FILTER u._from == e._to RETURN u)
  FOR e IN UNION(dr, unions)
    RETURN e""",
    },
]


def main() -> None:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    db = connect(env, db_name)
    if not db.has_graph(GRAPH):
        sys.exit(f"graph {GRAPH!r} not found in {db_name!r} — run upload_ontology_pgt.py first")

    ensure_collection(db, "_queries")
    ensure_collection(db, "_viewpointQueries", edge=True)
    vp_id = ensure_viewpoint(db, GRAPH)

    # Verify each query executes and returns edge-shaped rows BEFORE saving it.
    for q in QUERIES:
        rows = list(db.aql.execute(q["queryText"]))
        if not rows or not all(r.get("_from") and r.get("_to") for r in rows):
            sys.exit(f"{q['_key']}: returned {len(rows)} rows, not all edge-shaped — not saved")
        print(f"verified {q['_key']}: {len(rows)} edges")

    now = now_iso()
    db.aql.execute(
        """
        FOR q IN @docs
          UPSERT { _key: q._key }
            INSERT MERGE(q, { createdAt: @now, updatedAt: @now })
            UPDATE MERGE(q, { updatedAt: @now })
            IN _queries
        """,
        bind_vars={"docs": [{**q, "graphId": GRAPH, "bindVariables": {}} for q in QUERIES],
                   "now": now})

    vq = db.collection("_viewpointQueries")
    linked = 0
    for q in QUERIES:
        to_id = f"_queries/{q['_key']}"
        if not list(vq.find({"_from": vp_id, "_to": to_id})):
            vq.insert({"_from": vp_id, "_to": to_id, "createdAt": now, "updatedAt": now})
        linked += 1
    print(f"saved {len(QUERIES)} queries; viewpoint links ensured: {linked}")


if __name__ == "__main__":
    sys.exit(main())
