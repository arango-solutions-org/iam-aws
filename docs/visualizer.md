# Visualizer customization (FR-3)

Installed by `scripts/install_visualizer.py` (idempotent; safe to rerun). Assets
live in the configured database (`ARANGO_DATABASE`, default `IAM`), scoped to the
graph `IAM_DEMO` and its Default viewpoint. On a fresh server, where the web UI
hasn't created the Visualizer's system collections or viewpoint yet, the installer
creates them.

## Theme — "IAM Security" (`_graphThemeStore`, isDefault:false)

Opt-in via the Legend (the built-in `Default` remains the only `isDefault:true`:
a custom theme stored as the default can't be edited in the UI). 50 vertex +
20 edge collections styled.

Security-domain palette (anchored on the Arango brand palette):

| Domain | Color | Members (examples) |
|--------|-------|--------------------|
| Identity | `#006532` Arango green | iam_user, iam_role, iam_group, iam_policy, account_admin |
| Compute | `#2b6cb0` blue | ec2_instance, lambda_function, ecs_*, eks_* |
| Storage | `#d69e2e` amber | s3_bucket, ebs_volume, rds_*, dynamodb, redshift |
| Network | `#6b46c1` purple | vpc, subnet, eni, route_table, elb*, gateways |
| Security controls | `#319795` teal | security_group, kms, secretsmanager_secret |

Icons: FA6 solid, per collection (`fa6-solid:user-shield` for roles,
`fa6-solid:bucket` for S3, `fa6-solid:key` for KMS, …). Node label = `name`;
hover shows `name`, `resource_uid`, `region`.

Edge styling by relationship semantics: access rights (HAS_ACCESS/READ/WRITE/
MANAGE) green, trust/assumption (MAY_ASSUME/ACTS_AS/TRUSTS) orange, structure
(CONTAINS/BOUND_TO/LINKED_TO/OWNS) gray, network purple, encryption teal.
MAY_ASSUME and HAS_ACCESS drawn thicker (the demo's headline relationships).

> Attribute-based styling rules (e.g. colour admin roles red) were intentionally
> deferred: only `number`/`string` singleValue rules have been verified against
> the Visualizer's stored format, and the
> demo's risk flags (`is_administrator`, `is_publicly_accessible`,
> `sensitive_data`) are booleans. Author one boolean rule in the UI, read it back
> from `_graphThemeStore`, then script it — do not guess the schema.

## Saved queries in the Queries panel (`_queries` + `_viewpointQueries`)

All 13 restored FR-1 queries (from `scripts/save_queries.py`) are linked to the
viewpoint so they appear in the Visualizer Queries panel. The panel copies are
**visualizer-safe variants** of the analytic suite (which stays byte-identical
in `queries/pg/*.aql` as the FR-1.5 regression baseline):

These variants were designed at production scale, where the analytic forms
return far more rows than a canvas can draw. On the synthetic graph every panel
copy returns far fewer rows (compare
[`queries/pg/RESULTS.md`](../queries/pg/RESULTS.md)).

- **Q1** — the analytic form is a compliance list (vertices only), and most
  buckets carry no modeled access edges, so the canvas drew a field of orphans.
  The panel copy shows only KMS buckets *with* modeled access, drawn with the
  IAM roles that reach them.
- **Q6 / Q9 / Q12** — the analytic forms return hand-built `{vertices, edges}`
  objects that the canvas cannot render. Panel copies return
  real path objects or plain edges (the Visualizer resolves edge endpoints).
- **Q7** — the analytic form returns only the MAY_ASSUME role-chain path `p`,
  so the target bucket (the outer-loop seed) and the role→bucket HAS_ACCESS
  edge never appeared on the canvas. Panel copy flattens `canAccess` + the path
  edges so the bucket renders as an endpoint of the reachability fan. It also
  broadens the analytic's depth-3-**only** filter (`p.edges[2]...`, which
  required a 3-hop assumer and so hid direct and 1–2-hop accessors) to the full
  1–3-hop reverse reachability the name promises, and emits `canAccess` per
  intermediate role so every direct accessor shows, not only those at depth 3
  (fixed/broadened 2026-07-14). The analytic `.aql` keeps the original
  depth-3 filter (FR-1.5 baseline unchanged).
- **Q13** — the analytic form returns id-triples (not renderable). The panel
  copy returns the MAY_ASSUME edges of each 3-cycle so the circle draws; this
  subsumed the former separate `iam_q13v` doc (removed 2026-07-13).
- **All queries** — capped at `LIMIT 250` for canvas legibility (at production
  scale the analytic forms return tens of thousands of rows).

The transforms live in `scripts/save_queries.py` (`VISUAL_OVERRIDES` /
`VISUAL_REPLACEMENTS`); every panel copy was executed server-side and returns
non-empty, renderable results (2026-07-13). Q6/Q7/Q8/Q11 carry stored
`bindVariables` defaults — if the panel errors on those four specifically,
the Visualizer build isn't passing stored binds; inline the literals then.

## Canvas actions (`_canvasActions` + `_viewpointActions`)

Right-click one or more selected nodes → Canvas Actions:

| Action | Operates on | Returns |
|--------|-------------|---------|
| Blast radius: reachable EC2s | role/user | paths to every reachable EC2 via MAY_ASSUME*0..3 → HAS_ACCESS |
| Who can access this? | any resource | principals with access + who can reach them |
| Privilege escalation to admin | user/role | MAY_ASSUME chains ending at an admin role |
| Expand all relationships (1 hop) | any node | every direct neighbour |

All actions use `@nodes` binding, cluster-safe `WITH` clause (built from live
schema), and `RETURN p`/`RETURN e` (never `RETURN v`).

## Verification

- Theme present, `isDefault:false`, exactly one `Default` remains default; zero
  unintended gray-fallback collections (every collection matched a domain).
- On a fresh server: 13 viewpoint→query links and 4 viewpoint→action links.
- Reran installer — no duplicates created (idempotent).
- `tests/e2e/test_demo_roundtrip.py` re-checks install and teardown on the
  synthetic graph.

## The same assets for `IAM_AWS` (AWS-ontology vocabulary)

The graph `IAM_AWS` ([`aws-ontology-mapping.md`](aws-ontology-mapping.md)) gets
the same theme, saved queries and canvas actions from the same scripts:

```bash
python scripts/save_queries.py --suite aws          # 13 saved queries from queries/aws/
python scripts/install_visualizer.py --suite aws    # theme, viewpoint links, 4 canvas actions
python scripts/teardown_visualizer.py --suite aws
python scripts/teardown_queries.py --suite aws
```

They go into `ARANGO_AWS_DATABASE` (default `IAM_AWS`), scoped to the graph
`IAM_AWS`. Run `save_queries.py` first: the installer links the saved queries
it finds.

| Asset | For `IAM_DEMO` | For `IAM_AWS` |
|-------|----------------|---------------|
| Theme "IAM Security" | 50 vertex + 20 edge collections | 50 classes + 30 properties |
| Node label / hover | `name` / `name`, `resource_uid`, `region` | `resourceName` / `resourceName`, `arn`, `region` |
| Saved queries | keys `iam_q01`..`iam_q13` | keys `iam_aws_q01`..`iam_aws_q13` |
| Canvas actions | keys `iam_demo_*` | keys `iam_aws_*` |

- **Theme.** There is no second set of colour and icon tables. A class takes
  the domain colour and icon of the collection it comes from, and a property
  the colour of its source edge, through `ontology/aws-mapping/`
  (`mapped_style()` in `install_visualizer.py`). `S3Bucket` looks like
  `aws_s3_bucket`; `hasRole` is orange like `ACTS_AS`; `canAssumeRole` and
  `hasEffectiveAccess` are the thick edges. `LINKED_TO` was gray, so the 12
  properties it split into are gray as well. The installer stops if two
  sources of one class or property would give it different looks.
- **Saved queries.** The panel copies are the ones described above, rewritten
  for `queries/aws/`: the same queries are transformed, in the same way, with
  the same `LIMIT 250` caps and the same bind variables. Q9 is made by
  substitution, so the property list of
  `queries/aws/q09_all_principals_to_s3.aql` is not written twice.
- **Canvas actions.** The same four, with `canAssumeRole` /
  `hasEffectiveAccess` in place of `MAY_ASSUME` / `HAS_ACCESS`.

Verified by `tests/e2e/test_aws_graph.py`, which installs both sets side by
side and checks that every saved query and every canvas action returns the same
edges and paths as its `IAM_DEMO` counterpart (translated through the mapping),
that the theme styles each class and property like its source, that a rerun
creates nothing new, and that each teardown removes its own suite's assets and
nothing of the other's. `scripts/test_aws_queries.py` checks the query text of
the panel copies and actions against the mapping without a database.
