# Time-Travel Gap Analysis & Migration Plan (FR-5)

Analyzed against the production-scale original dataset on 2026-07-09 (not
distributed). The synthetic graph from this repo has the same gap: vertices
carry `create_time` and `update_time`, edges `update_time` only. It leaves out
the original's `last_scanned_at` and per-attribute timestamps.
Use cases: review a *user's* access at a point in time or over a range, and
review a *system's* access over time, as needed for audits and insider-threat
investigations.

## FR-5.1 — Gap vs the ArangoDB time-travel blueprint

The blueprint models history as **valid-time intervals** on every node and edge
(`valid_from`/`valid_until`, epoch), indexed by a **multi-dimensional (mdi)** index
so a point-in-time (PIT) query is a single interval-containment lookup. `IAM` does
not follow it:

| Element | `IAM` today | Blueprint | Gap |
|---|---|---|---|
| Vertices | `create_time`, `update_time`, `last_scanned_at`, per-attribute `<attr>_update_time` | `valid_from`, `valid_until` | No validity interval; only last-write timestamps |
| **Edges** | **`update_time` only** | `valid_from`, `valid_until` | **No creation time and no interval** — the blocking gap |
| History | Overwrite-in-place (`is_retired` soft-delete flag) | Prior versions retained with closed intervals | Past states are **not recoverable** |
| Index | none on time | `mdi` on `(valid_from, valid_until)` | PIT queries would scan |

Confirmed empirically: `MAY_ASSUME`, `HAS_ACCESS`, `MAY_WRITE` all have
`update_time` on every edge and `create_time` on none. Because edges are
overwritten in place and carry a single timestamp, **the current schema cannot
answer "what could this principal access on date X" for any past X** — only "now".

## FR-5.2 — Migration proposal (with caveats)

Additive valid-time columns; no destructive change:

1. **Vertices:** `valid_from = create_time` (fallback `update_time`); `valid_until`
   = OPEN sentinel `4102444800000` (2100-01-01) for live rows. On future updates,
   close the old version (`valid_until = now`) and insert a new one — copy-on-write.
2. **Edges — the hard part.** Edges have no creation time. Backfill `valid_from`
   from the **best available proxy** with a documented caveat:
   - **Proxy chosen:** `edge.update_time` (the only per-edge timestamp). This is an
     *ingest/last-seen* watermark, **not** a true grant time — it overstates how
     recently access began and cannot reconstruct grants that predate the last
     sync. State this wherever historical edge timings are shown.
   - **Alternatives considered:** `min(create_time of endpoints)` (a *lower* bound —
     access can't predate both endpoints) — better as a floor but still an estimate;
     or an ingest-watermark constant. Recommend: `valid_from = MAX(update_time,
     min(endpoint create_time))` is unnecessary complexity for a demo — use
     `update_time`, caveated.
   - `valid_until` = OPEN for live edges; closed only for edges observed removed
     (where `is_retired == true`, set `valid_until = update_time`).
3. **Index:** `mdi` (multi-dimensional, `fieldValueTypes: "double"`) on
   `(valid_from, valid_until)` per collection, so interval-containment is indexed.
   (Blueprint's `mdi-prefixed` variant adds an entity-scope prefix field when
   queries are always scoped to one entity — optional refinement.)
4. **Full backfill of a production-scale graph is out of scope.** This delivers
   the gap analysis and a demo-scale migration.

## FR-5.3 — Runnable demo (executed on a migrated sample)

`scripts/tt_sample_migrate.py` builds namespaced, reversible sample collections
`iam_tt_role` / `iam_tt_can_assume` (NFR-6; teardown: `scripts/teardown_tt_sample.py`),
projects valid-time intervals, and synthesizes one temporal change to make PIT
queries differ: it closes one `MAY_ASSUME` edge at a 2024-01-01 cutover and adds a
superseding edge to a different target valid from that cutover.

**PIT query pattern** (interval containment; mdi-indexed):
```aql
FOR e IN iam_tt_can_assume
  FILTER e._from == @principal
     AND e.valid_from <= @t AND e.valid_until > @t
  RETURN e._to
```

**Actual output** on the synthetic graph (same query at two instants):
```
PIT BEFORE cutover (2023-06-01): role iam_tt_role/acme_circuit_0 can-assume 1 target(s)
    -> iam_tt_role/acme_circuit_2  [1577836800000 .. 1704067200000]   (original grant)

PIT AFTER  cutover (2024-06-01): role iam_tt_role/acme_circuit_0 can-assume 1 target(s)
    -> iam_tt_role/acme_circuit_1  [1704067200000 .. 4102444800000]   (superseding grant)
```
The access answer changes with the query timestamp — a range variant (`valid_from
< @t_end AND valid_until > @t_start`) returns *both* for an interval, answering
"what did this principal have access to during Q1 2024?"

Sample built on the synthetic graph (default `--sample 400`; the graph has
fewer roles than that): 68 roles, 72 edges, and an `mdi` index `iam_tt_validity`
on `(valid_from, valid_until)`.

## Recommendation / next step
Adopt the additive valid-time columns + `mdi` index; script the copy-on-write
close/insert into the ingestion path. Treat all pre-migration edge `valid_from`
as approximate (update_time proxy). Whole-graph backfill is a separate, funded
effort — the sample proves the pattern end-to-end.
