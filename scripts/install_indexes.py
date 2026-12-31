#!/usr/bin/env python3
"""FR-4 — create the persistent indexes the evaluation justified.

NFR-6 (mutation safety): additive only, idempotent, `inBackground: true`, and
reversible by scripts/teardown_indexes.py (removes exactly these named indexes).
Index names are `iam_`-prefixed so teardown is precise and pre-existing indexes
are never touched.

Evaluation basis (see docs/indexing-evaluation.md):
- Only ONE actionable gap: q02 full-scans aws_ebs_volume on
  `tenant_id == 2 && encrypted == false`. The dataset is single-tenant (one
  distinct tenant_id), so tenant_id is non-selective; `encrypted == false` selects a
  small minority. Index on (encrypted, tenant_id): selective field first, tenant_id second
  for future multi-tenant robustness and to fully cover the equality filter.
- Vertex-centric indexes (_from+target_kind, _to+source_kind) already
  exist on every high-degree edge collection (MAY_WRITE/ACCESS/READ/ASSUME/…) and
  explain plans confirm traversals use them — NO new VCIs needed (FR-4.1).

Connection settings come from .env.
"""


from _common import connect, load_env, parser

# (collection, {index definition}). type persistent, inBackground for cluster safety.
INDEXES = [
    ("aws_ebs_volume",
     {"type": "persistent", "fields": ["encrypted", "tenant_id"],
      "name": "iam_ebs_encrypted_tenant", "inBackground": True, "sparse": False}),
]


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db = connect(env)
    for coll_name, spec in INDEXES:
        coll = db.collection(coll_name)
        existing = {ix.get("name") for ix in coll.indexes()}
        if spec["name"] in existing:
            print(f"  {coll_name}.{spec['name']}: already present")
            continue
        coll.add_index(spec)
        print(f"  {coll_name}.{spec['name']}: created {spec['fields']} "
              f"(inBackground, {coll.count():,} docs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
