# Synthetic data generator

The demo runs entirely on generated data. `scripts/generate_synthetic_data.py`
builds the `IAM_DEMO` graph from scratch, so the repo needs no data download and
contains no real account IDs, ARNs, names, or tags.

## What it does

`scripts/generate_synthetic_data.py` builds the exact `IAM_DEMO` schema — the
same 50 vertex collections / 20 edge collections as the original graph, connected
along the same 171 from→to pairs (recorded in `scripts/_schema.py`, see
`docs/schema-analysis.md`) — populated with
**entirely fictitious** data: a placeholder AWS account (`100000000002`, org
"acme"), generated names, and randomized flags. No real data is read or
required to run it.

Deterministic: reads `SYNTHETIC_SEED` from `.env` (default 42) and drives
everything from one seeded `random.Random`, so re-running produces
byte-identical output. Demo-scale on purpose — real data was production-scale; this
generates ~800 vertices / ~600 edges, so `generate → query` takes seconds, not
a restore job.

Two layers:
1. **General population** — every collection gets a modest number of documents
   with realistic-shaped common attributes (`tenant_id`, `resource_uid`,
   `record_state`, `is_retired`, `create_time`/`update_time`, `tags`), and
   edges are wired only along the recorded from→to pairs: every pair at least
   once, the rest in proportion to the size of the collections it connects.
   (Until 2026-12-19 both endpoints were drawn independently from the edge
   definition's lists, which produced pairs the original data doesn't have.)
   The source system's bookkeeping (per-attribute provenance fields and opaque
   ids) is **not** reproduced (see "Attributes the queries don't use" in
   [`schema-analysis.md`](schema-analysis.md)). This ships the demo-relevant
   attribute set only.
2. **Planted scenarios** — deterministic, fixed-key entities/edges that
   *guarantee* each of the 13 restored queries (`queries/pg/*.aql`) returns a
   non-empty, structurally correct result, rather than relying on random
   density. Verified 2026-07-21: all 13 queries return non-empty, correct-shape
   results against a freshly generated database (test database created,
   verified, and torn down — no changes to the shared `IAM` demo cluster).

## Usage

```bash
python scripts/generate_synthetic_data.py            # populates the DB in .env (creates it if missing)
python scripts/generate_synthetic_data.py --reset     # drops + regenerates
python scripts/teardown_synthetic_data.py             # drops the graph + collections
```

Refuses to run (without `--reset`) if the `IAM_DEMO` graph already exists in
the target database, so it never silently double-inserts or clobbers.

Besides data, it creates the **baseline secondary indexes** the original
database had: `tenant_id`/`resource_uid` per collection, vertex-centric
`[_from, target_kind]` / `[_to, source_kind]` indexes on the
high-degree edge collections, and a few flag indexes. They were transcribed from
the original index definitions, so explain plans on the synthetic graph match
`docs/indexing-evaluation.md`, including the one q02 full scan that
`scripts/install_indexes.py` exists to fix.

## Fictitious seed identifiers

Three restored queries (Q6, Q7, Q8) filter on a specific `resource_uid` (ARN) to
demonstrate blast-radius/reachability from a *named* starting point. The
generator plants these exact values, and `queries/pg/q06/q07/q08*.aql` +
`scripts/save_queries.py` (both the bind-variable defaults and the visualizer
panel-copy query text) are kept in sync with them:

| Scenario | Fictitious value |
|---|---|
| Q6 seed role | `arn:aws:iam::100000000002:role/acme-assume-seed` |
| Q7 seed bucket | `arn:aws:s3:::acme-audit-logs-demo` |
| Q8 seed user | `arn:aws:iam::100000000002:user/acme-edge-svc-demo` |
| Q8 seed bucket | `arn:aws:s3:::acme-public-assets-demo` |

If these scenario names ever change in the generator, the three query files
and `save_queries.py`'s `PARAMETERIZE`/`VISUAL_OVERRIDES` dicts must be updated
to match. There's no dynamic lookup between them, on purpose: the queries
are the FR-1.5 regression baseline and must stay plain, readable AQL.
`scripts/test_generate_synthetic_data.py` fails if they drift apart.

## Verification (automated)

- `scripts/test_generate_synthetic_data.py` (no database): same seed gives
  byte-identical data and a different seed gives different data; every
  collection is populated; keys are unique; every edge respects its collection's
  domain/range; the edges cover exactly the 171 recorded pairs, for several
  seeds; every ARN uses the fictitious account; the planted ARNs match the
  query files.
- `tests/e2e/test_demo_roundtrip.py` (opt-in, runs in CI against ArangoDB 3.12):
  generates into a throwaway database and asserts every query's exact row count
  (see `queries/pg/RESULTS.md`), that a scan of the generated edges finds exactly
  the recorded pairs, the explain-plan full scans before and after
  `install_indexes.py`, every installer, and that every teardown leaves nothing
  behind.
- `tests/test_repo_hygiene.py`: no ARN in any tracked file uses an account
  other than the fictitious one.

## What this does NOT cover

- The visualizer scaffold collections (`_queries`, `_viewpoints`,
  `_canvasActions`, …) are a separate concern (FR-2/FR-3,
  `scripts/install_visualizer.py`) — the generator only owns the application
  graph data.
- The schema notes and ontology were derived from the original dataset. The
  ontology's classes and properties are schema-level, so they apply equally to
  the synthetic graph. Its sampled datatype properties include a few attributes
  the generator doesn't reproduce.
