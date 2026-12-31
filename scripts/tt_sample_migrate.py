#!/usr/bin/env python3
"""FR-5 — build a runnable bi-temporal (valid-time) demo on a SAMPLE.

Creates namespaced sample collections (NFR-6: additive, reversible via
scripts/teardown_tt_sample.py — never touches the production graph):
  iam_tt_role        (vertex sample of aws_iam_role)
  iam_tt_can_assume  (edge sample of MAY_ASSUME among those roles)

Adds valid-time intervals per the ArangoDB time-travel blueprint:
  valid_from  (epoch ms) — vertices: create_time; edges: update_time
                (edges lack create_time — CAVEAT, see docs/time-travel-analysis.md)
  valid_until (epoch ms) — OPEN sentinel = 4102444800000 (2100-01-01)

To make point-in-time queries actually differ over time, ONE edge is given a
CLOSED interval (valid_until in the past) and a superseding edge is added — so a
PIT query before vs after the cutover returns a different graph (US-4/US-5).

Then builds an mdi index on (valid_from, valid_until) and runs PIT demo queries.

Idempotent. Usage: python scripts/tt_sample_migrate.py [--sample 400]
"""

import argparse

from _common import connect, load_env, parser

OPEN_TS = 4102444800000            # 2100-01-01, "still valid" sentinel
CUTOVER = 1704067200000            # 2024-01-01, synthetic supersede point
DEFAULT_SAMPLE = 400


def positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {n}")
    return n


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--sample", type=positive_int, default=DEFAULT_SAMPLE,
                    help=f"aws_iam_role documents to sample (default {DEFAULT_SAMPLE})")
    sample = ap.parse_args().sample
    env = load_env()
    db = connect(env)

    for name, edge in [("iam_tt_role", False), ("iam_tt_can_assume", True)]:
        if not db.has_collection(name):
            db.create_collection(name, edge=edge)

    # 1. Sample edges + endpoint roles, project valid-time intervals.
    db.aql.execute("""
      LET edges = (FOR e IN MAY_ASSUME LIMIT @n RETURN e)
      LET roleIds = UNIQUE(FLATTEN(FOR e IN edges RETURN [e._from, e._to]))
      FOR rid IN roleIds
        LET r = DOCUMENT(rid)
        FILTER r != null
        INSERT MERGE(UNSET(r, "_rev"), {
          _key: r._key,
          valid_from: r.create_time != null ? r.create_time : (r.update_time != null ? r.update_time : 0),
          valid_until: @open
        }) INTO iam_tt_role OPTIONS { overwrite: true }
    """, bind_vars={"n": sample, "open": OPEN_TS})

    db.aql.execute("""
      FOR e IN MAY_ASSUME LIMIT @n
        FILTER DOCUMENT(CONCAT("iam_tt_role/", PARSE_IDENTIFIER(e._from).key)) != null
           AND DOCUMENT(CONCAT("iam_tt_role/", PARSE_IDENTIFIER(e._to).key)) != null
        INSERT {
          _key: e._key,
          _from: CONCAT("iam_tt_role/", PARSE_IDENTIFIER(e._from).key),
          _to:   CONCAT("iam_tt_role/", PARSE_IDENTIFIER(e._to).key),
          valid_from: e.update_time != null ? e.update_time : 0,   /* CAVEAT: edges lack create_time */
          valid_until: @open,
          src_edge: e._id
        } INTO iam_tt_can_assume OPTIONS { overwrite: true }
    """, bind_vars={"n": sample, "open": OPEN_TS})

    # 2. Synthesize one temporal change: close the first edge at CUTOVER, add a
    #    superseding edge valid from CUTOVER (different _to). Done as separate
    #    statements — AQL forbids read-after-modify on one collection (ERR 1579).
    seed = list(db.aql.execute("""
      FOR e IN iam_tt_can_assume FILTER e.supersedes == null SORT e._key LIMIT 1
        LET other = FIRST(FOR r IN iam_tt_role FILTER r._id != e._from AND r._id != e._to LIMIT 1 RETURN r._id)
        RETURN { key: e._key, from: e._from, orig_to: e._to, other: other }
    """))[0]
    EARLY = 1577836800000  # 2020-01-01 — so the original edge is valid BEFORE cutover
    db.collection("iam_tt_can_assume").update(
        {"_key": seed["key"], "valid_from": EARLY, "valid_until": CUTOVER})
    db.collection("iam_tt_can_assume").insert(
        {"_key": seed["key"] + "_v2", "_from": seed["from"], "_to": seed["other"],
         "valid_from": CUTOVER, "valid_until": OPEN_TS, "supersedes": seed["key"]},
        overwrite=True)
    ch = {"closed": seed["key"], "from": seed["from"], "orig_to": seed["orig_to"], "added": 1}

    # 3. mdi index on the validity interval (blueprint: multi-dimensional).
    ec = db.collection("iam_tt_can_assume")
    if not any(ix.get("name") == "iam_tt_validity" for ix in ec.indexes()):
        ec.add_index({"type": "mdi", "fields": ["valid_from", "valid_until"],
                      "fieldValueTypes": "double", "name": "iam_tt_validity",
                      "inBackground": True})

    vcount = db.collection("iam_tt_role").count()
    ecount = ec.count()
    print(f"sample built: {vcount} roles, {ecount} edges (source sample {sample})")
    print(f"synthetic change: closed edge {ch['closed']} at CUTOVER, added 1 superseding edge")

    # 4. PIT demo — the changed node's out-edges valid at two different instants.
    pit = """
      LET node = @from
      FOR e IN iam_tt_can_assume
        FILTER e._from == node AND e.valid_from <= @t AND e.valid_until > @t
        RETURN { to: e._to, valid_from: e.valid_from, valid_until: e.valid_until }
    """
    for label, t in [("BEFORE cutover (2023-06-01)", 1685577600000),
                     ("AFTER  cutover (2024-06-01)", 1717200000000)]:
        rows = list(db.aql.execute(pit, bind_vars={"from": ch["from"], "t": t}))
        print(f"\nPIT {label}: role {ch['from']} can-assume {len(rows)} target(s)")
        for r in rows:
            print(f"    -> {r['to']}  [{r['valid_from']} .. {r['valid_until']}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
