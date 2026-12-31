# Schema notes (FR-6)

Findings about the `IAM_DEMO` property-graph schema: one collection per vertex
type (50) and one per edge type (20). They come from an analysis of the
production-scale original dataset (2026-07-09). The original dataset isn't
distributed, but the synthetic generator reproduces the same schema, so every
point below also holds for the graph you build from this repo.

## Edge `kind` denormalization: keep it, and enforce the invariant

Every edge carries `source_kind` and `target_kind`, which duplicate
the collection names of its `_from` and `_to` endpoints. That looks redundant, but
the queries depend on it. `target_kind` is filtered in 7 of the 13
queries, and `source_kind` in 3, inside traversals. This lets a traversal prune
by endpoint type **without loading the endpoint vertex**, and the vertex-centric
indexes `[_from, target_kind]` / `[_to, source_kind]` are built on it
(see `docs/indexing-evaluation.md`).

**Recommendation:** keep it, and treat
`target_kind == PARSE_COLLECTION(_to)` (and likewise for `_from`) as an
invariant that ingestion validates. A drifted value silently breaks traversal
filters. `scripts/generate_synthetic_data.py` derives both fields from the
endpoint ids, so synthetic data satisfies the invariant by construction.

## Edge definitions allow more than the data uses

An ArangoDB edge definition gives each edge collection one "from" list and one
"to" list. It cannot say which source goes with which target, so anything that
reads the graph definition alone (a schema analyzer, a diagram, `rdfs:domain` /
`rdfs:range`) has to assume every combination. For `IAM_DEMO` that is **436
from→to combinations; the data uses 171**.

| Edge collection | Combinations allowed | Pairs in the data |
|---|---|---|
| `LINKED_TO` | 120 | 15 |
| `CONTAINS` | 96 | 22 |
| `BOUND_TO` | 81 | 15 |
| 6 others (`OWNS`, `MAY_READ`, `MAY_WRITE`, `HAS_ACCESS`, `MANAGES_PERMISSIONS`, `BALANCES`) | 113 | 93 |
| the remaining 11 | 26 | 26 |

No edge falls outside its definition, so the graph is valid; the definition is
just the loosest one that fits. It can't be tightened inside ArangoDB without
splitting edge collections, because an edge collection appears only once per graph.

The 171 pairs are recorded in `scripts/_schema.py` (collection names only, no
counts or data values), with one target the original definition of `MAY_WRITE`
lists but no edge reaches (`aws_sqs_queue`). Everything else is derived from them:

- `scripts/generate_synthetic_data.py` wires edges only along those pairs, each
  at least once, so the synthetic graph has exactly the same 171.
- `scripts/build_ontology.py` writes them into the ontology
  (see [`ontology.md`](ontology.md)).
- `python scripts/build_ontology.py --observe-pairs` scans a database for the
  pairs it really holds and reports any difference from the record.

**Recommendation:** when you derive a schema from an ArangoDB graph, read the
pairs from the data (group each edge collection by the collections of `_from` and
`_to`, or by the `source_kind` / `target_kind` fields above), not
from the edge definitions.

## Edges have no creation time

Edges carry only `update_time`: no `create_time` and no validity interval. That
rules out point-in-time access history. `docs/time-travel-analysis.md` analyzes
the gap and demonstrates an additive valid-time migration.

## Attributes the queries don't use

The original data carried extra per-document bookkeeping that none of the 13
queries read: opaque ids, an id duplicating `_id`, and per-attribute
provenance fields. The synthetic
generator deliberately leaves them out and keeps only the attributes the queries
and Visualizer assets use (`tenant_id`, `resource_uid`, the security flags, `tags`,
`create_time`/`update_time`). If you load real data with that kind of bookkeeping,
consider collapsing per-attribute provenance into one `provenance` sub-object.
