# Indexing Evaluation (FR-4)

Evaluated on 2026-07-09 against a production-scale dataset of the same shape
(graph `IAM_DEMO`, tens of millions of edges on an ArangoDB 3.12 cluster; not
distributed). Its counts and timings are not published here; the findings below
are stated as plan shapes and relative changes. The **plan shapes** reproduce on
the synthetic graph from this repo (see
[Reproducibility](#reproducibility-nfr-3--nfr-6)). Method: `scripts/eval_indexes.py` explains every
`queries/pg/*.aql` (index usage + `EnumerateCollectionNode` full-scan evidence)
and times each. Mutations follow NFR-6 (additive, `inBackground`, reversible via
`scripts/teardown_indexes.py`).

## Summary

The `IAM` database arrived **already well-indexed**. Across the 13 PG queries,
explain plans show only **one** avoidable collection full scan; every high-degree
traversal already engages a vertex-centric index. Net change: **one** persistent
index added.

## FR-4.1 — Vertex-centric indexes (VCI): already present, no action

Every high-degree edge collection already carries both VCI directions, and plans
confirm the traversals use them:

| Edge collection | VCI present | Used by |
|---|---|---|
| `MAY_WRITE` | `[_from, target_kind]`, `[_to, source_kind]` | q10 |
| `HAS_ACCESS` | `[_from, target_kind]`, `[_to, source_kind]` | q03, q06, q07, q09, q11 |
| `MAY_READ` | `[_from, target_kind]`, `[_to, source_kind]` | q10 |
| `BOUND_TO` | `[_from, target_kind]` | q02 |
| `LINKED_TO` | `[_from, target_kind]`, `[_to, source_kind]` | q03–q05, q10, q11 |
| `MAY_ASSUME` | `[_from, target_kind]`, `[_to, source_kind]` | q06, q07, q09, q10, q12, q13 |
| `ACTS_AS` | `[_from, target_kind]`, `[_to, source_kind]` | q03, q04, q10 |

**Recommendation: create no new VCIs.** They exist and are engaged. Creating more
would add write-amplification on the largest edge collections for no query benefit.

## FR-4.4 — Persistent indexes on hot filter attributes: one gap

Most hot filter attributes are already indexed:
`aws_s3_bucket` → `tenant_id`, `default_encryption_type`, `sensitive_data`,
`resource_uid`; `aws_ec2_instance` → `is_publicly_accessible`, `is_administrator`,
`resource_uid`; `aws_iam_role` → `tenant_id`, `is_administrator`, `resource_uid`;
`aws_lambda_function` → `tenant_id`, `tags.account`, `resource_uid`.

**The one gap:** q02 (`Instances with unencrypted EBS volumes`) full-scans
`aws_ebs_volume` filtering `tenant_id == 2 && encrypted == false`.
`aws_ebs_volume` had only an `resource_uid` index.

Selectivity check (drove the index shape):
- `tenant_id` has a single distinct value in `aws_ebs_volume` → **non-selective**
  (this is a single-tenant dataset). An `(tenant_id, …)` lead column
  would index a constant.
- `encrypted == false` selects a small minority of volumes → the selective predicate.

**Action:** created persistent index `iam_ebs_encrypted_tenant` on
`aws_ebs_volume(encrypted, tenant_id)` — selective field first; `tenant_id` second to
fully cover the equality filter and stay correct if the data becomes multi-tenant.
`inBackground: true`.

### q02 before / after

| | Plan on `aws_ebs_volume` | Rows returned | Exec time |
|---|---|---|---|
| Before | `EnumerateCollectionNode` (full scan) | unchanged | baseline |
| After | `IndexNode` → `iam_ebs_encrypted_tenant` | unchanged | under 10% faster |

Result count unchanged (semantics preserved — FR-1.5 regression check passes).
**The win is structural, not headline latency:** the full scan is gone, but
end-to-end time barely moves because the query's cost is dominated by the
downstream `BOUND_TO` traversal from each unencrypted volume, not the initial
scan. Value: (1) removes an O(collection) scan that degrades linearly as EBS
volumes grow; (2) frees cluster scan work on a shared demo cluster. No other
query benefits from this index.

## FR-4.2 — Search (ArangoSearch / inverted): evaluated, not warranted (v1)

ARN/name lookups in the suite are **exact-match** and already served by persistent
`resource_uid` indexes on every resource collection. No query needs tokenized,
fuzzy, or prefix text search, and no demo story currently calls for it. An
ArangoSearch view over `resource_uid`/`name`/`tags.*` would add ingest and storage
cost for zero current query benefit. **Recommendation: defer** until a demo story
needs fuzzy/typeahead search; revisit then.

## FR-4.3 — Geospatial: audited, not warranted

`region` is a **symbolic** AWS region string (e.g. `us-east-1`), not lat/long
coordinates, and no collection carries GeoJSON or `[lat, lng]` fields. A geo index
requires coordinate data. **Recommendation: no geo index.** If a map visualization
is ever wanted, derive representative coordinates per region into a new attribute
first, then index that.

## Traversal OPTIONS evaluation (added 2026-07-13)

Evaluated `OPTIONS {uniqueVertices: "path"}` and `{parallelism: 4}` on the
suite's three heaviest traversals (best of 2, count-only subquery so wire
transfer doesn't pollute timings; row counts checked against the fixtures).
Changes are relative to the query without options:

| Query | uv:"path" | par:4 | both | rows |
|---|---|---|---|---|
| q06 blast radius (1..3 OUTBOUND) | noise | noise | noise | unchanged |
| q07 reverse blast radius (1..3 INBOUND) | noise | noise | about −6% | unchanged |
| q10 write/read chain (5 OUTBOUND) | noise | about −14% | **about −20%** | unchanged |

**Applied:** `uniqueVertices: "path", parallelism: 4` on q10's 5-hop traversal
(`queries/pg/q10_nonadmin_write_chain.aql` + panel copy) — consistent ~20% gain,
fixture count preserved.

**Not applied to q06/q07:** depth ≤ 3 over VCI-indexed `MAY_ASSUME` with a LIMIT
cap leaves too small a frontier for either option to matter (≤ 5% noise). Per
this document's discipline, no knobs without measured benefit.

Notes: `parallelism` is accepted by this cluster (3.12 Enterprise);
`uniqueVertices: "path"` can legitimately *reduce* row counts on cyclic data
(this dataset has planted MAY_ASSUME cycles) — always re-verify fixture counts
before adopting it, which is why q06/q07/q10 counts were re-checked above.

### Full-suite sweep (2026-07-13, same method)

The remaining traversal queries were measured with the same grid. **None
benefit; none were changed.** All counts matched fixtures in every variant.

| Query | uv:"path" | par:4 | both | verdict |
|---|---|---|---|---|
| q02 (1..1) | noise | noise | noise | noise |
| q03 (3 fixed) | noise | noise | noise | noise |
| q04 (2 fixed) | noise | noise | noise | noise |
| q05 (1..1) | noise | noise | noise | noise |
| q08 (K_PATHS 1..2) | noise | noise | noise | noise (OPTIONS accepted but inert) |
| q09 (1..2, nested) | noise | **6× slower** | **6× slower** | **parallelism REGRESSION** |
| q11 (2 fixed) | noise | noise | noise | noise |
| q12 (0..2 + PRUNE) | noise | noise | noise | noise |

Findings that generalize:
- **The win profile is narrow:** these options only paid off on q10 — a *fixed
  5-hop* traversal with a wide multi-collection frontier. Depth ≤ 3 over
  VCI-indexed edges is already too cheap to improve.
- **`parallelism` on a nested traversal is a trap:** q09's `1..2 INBOUND` runs
  once *per outer row*; paying parallel-worker setup thousands of times made it
  6× slower. Only parallelize a traversal that runs once over a large frontier.
- **Syntax:** on a traversal with `PRUNE`, `OPTIONS` must come *after* the
  PRUNE clause or the query fails to parse (ERR 1501).
- q13 has no traversal (edge join) and q01's panel copy is depth-1 — out of scope.

## q13 circular-trust cost analysis (2026-07-14, after demo feedback)

q13 (3-cycle detection) was reported slow in a live demo. Investigated; **the
query is already the optimal plan — left unchanged.** It is a 3-way self-join on
`MAY_ASSUME`. The plan seeds with an `EnumerateCollectionNode` (full scan)
because the canonicalizing filter `a_to_b._from < a_to_b._to` compares two
fields of the same document — no index can serve a self-comparison.

Measured alternatives (best of 3–5), all returning the same rows:

| Formulation | vs baseline |
|---|---|
| **baseline join (full scan seed)** | — |
| traversal `3..3 OUTBOUND` from roles, cycle back | 8–40× worse |
| force persistent `[_from, target_kind]` (`_from > ""`) | 2× worse |
| force edge `[_from,_to]` index (hint) | rejected ERR 1577 (can't serve `_from < _to`) |
| reorder joins (`ca._from` lead) | no change |

Why the full scan is right: every `MAY_ASSUME` edge has `target_kind ==
"aws_iam_role"` (zero selectivity), so no index prefix helps; a sequential scan
reading `_from`/`_to` beats an index scan that then fetches documents. Only the
matching triangles are materialized.

**Likely demo cause = transient, not the query:** a cold RocksDB block cache on
the shared cluster (a full edge-collection scan when the data isn't resident can
spike to seconds) or cluster contention during the live session. Safe mitigations:
1. **Warm it first** — run q13 once before presenting so the block cache is hot
   (re-runs were stable in testing).
2. **AQL query results cache** is `mode: off` cluster-wide; enabling it (`on`/
   `demand`) would make identical re-runs instant — but it is a **shared-cluster
   global setting (NFR-6): owner approval required**, not changed here.

No query file changed (every alternative is worse, equal, or unavailable — and
changing it would risk the FR-1.5 fixture for no gain).

## Reproducibility (NFR-3 / NFR-6)

- `scripts/install_indexes.py` — creates `iam_ebs_encrypted_tenant` (idempotent, `inBackground`).
- `scripts/teardown_indexes.py` — drops exactly that index; pre-existing indexes untouched.
- `scripts/eval_indexes.py` — re-runnable read-only evaluation (regenerates the plan evidence).

On the synthetic graph, `generate_synthetic_data.py` recreates the original
database's baseline indexes, transcribed from its index definitions, so the plans
reproduce, though the counts and timings don't. Before `install_indexes.py`,
the only full scans are q02 (`aws_ebs_volume`, the gap above) and q13 (the
deliberate `MAY_ASSUME` edge-join seed, see the q13 analysis). Afterwards, only
q13 remains. Traversals use the `vci_*` vertex-centric indexes.
`tests/e2e/test_demo_roundtrip.py` asserts exactly this on every CI run.
