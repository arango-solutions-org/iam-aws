# Query suite in the AWS-ontology vocabulary — results

The 13 queries of [`queries/pg/`](../pg/) rewritten for the graph `IAM_AWS`
(`scripts/generate_aws_graph.py`): collections named after ontology classes, edge
collections named after ontology properties, attributes under the ontology's
names. Same file names, same questions, same answers.

## Results on the synthetic dataset

`IAM_AWS` holds the same documents as the synthetic `IAM_DEMO` graph (same
`SYNTHETIC_SEED`, same `_key`s), so each query returns the same rows as its
source query. `tests/e2e/test_aws_graph.py` checks that row by row: it runs both
suites, translates the source rows through the mapping, and compares vertices
and edges.

Reproduce with `python scripts/eval_indexes.py --suite aws` (explain plan + row
count per query, read-only).

| # | File | Synthetic rows | What changed from the source query |
|---|------|---------------:|------------------------------------|
| 1 | q01_s3_kms_encryption.aql | 8 | Names only |
| 2 | q02_unencrypted_ebs_on_instances.aql | 3 | `BOUND_TO` → `attachedTo`; class filter kept |
| 3 | q03_public_ec2_sensitive_s3.aql | 1 | `hasInstanceProfile`, `hasRole`, `hasEffectiveAccess`; first-hop class filter dropped |
| 4 | q04_public_ec2_admin_roles.aql | 1 | `hasInstanceProfile`, `hasRole`; both class filters dropped |
| 5 | q05_public_lambda_admin_roles.aql | 1 | `LINKED_TO` → `hasExecutionRole`; class filter dropped |
| 6 | q06_blast_radius_role_to_ec2.aql | 1 | `canAssumeRole`, `hasEffectiveAccess`; path-level class filter dropped |
| 7 | q07_reverse_blast_radius_s3.aql | 1 | Names only |
| 8 | q08_reachability_user_to_s3.aql | 1 | Names only |
| 9 | q09_all_principals_to_s3.aql | 91 | Named-graph traversal replaced by a property list with three properties followed `OUTBOUND` (see below) |
| 10 | q10_nonadmin_write_chain.aql | 1 | `LINKED_TO` → `hasInstanceProfile`, `ACTS_AS` → `hasRole`; two of five class filters dropped |
| 11 | q11_tagged_lambda_role_sensitive_s3.aql | 1 | `hasExecutionRole`, `hasEffectiveAccess`; edge-collection checks dropped |
| 12 | q12_privilege_escalation.aql | 6 | `MAY_ASSUME` → `canAssumeRole`; source-class filters dropped |
| 13 | q13_circular_trust.aql | 1 | Names only |

## What the vocabulary changes

1. **Names.** `aws_iam_role` → `IAMRole`, `HAS_ACCESS` → `hasEffectiveAccess`,
   `resource_uid` → `arn`, `tenant_id` → `tenantId`, and so on. The full tables are in
   [`ontology/aws-mapping/`](../../ontology/aws-mapping/).
2. **Fewer class filters.** The source graph has one `LINKED_TO` collection for
   15 different relationships, so its queries say which one they mean with
   `target_kind`. Here the property name says it: `hasInstanceProfile`
   only leads to an instance profile, `hasExecutionRole` only to a role. A
   filter on `destinationClass` / `sourceClass` remains only where a property
   has several target or source classes (`hasEffectiveAccess` → `S3Bucket`).
3. **`WITH` clauses** list the vertex collections each traversal can reach,
   taken from the `IAM_AWS` edge definitions (cluster error 1521 otherwise).
   `scripts/test_aws_queries.py` recomputes them from the mapping.
4. **Literal values** (ARNs, `tenantId == 2`, `tags.account == "prod"`) are the
   ones the source queries use; they point at the same planted entities.

## q09: three properties read the other way round

The source query follows every edge of the graph *into* a role
(`INBOUND role GRAPH 'IAM_DEMO'`). In the source graph a policy attached to a
role is an edge from the policy to the role, a node group points at its cluster,
and a VPC points at the clusters it contains. The ontology states all three the
other way round: `IAMRole hasPolicyAttachment Policy`, `EKSCluster hasNodeGroup
EKSNodeGroup` and `EKSCluster belongsToVPC VPC`.

`INBOUND role GRAPH 'IAM_AWS'` would therefore miss them: it returns 82 rows
instead of 91 on the synthetic data, the difference being the nine paths that
reach a role through an attached policy. The ported query names the properties
that can lie within two steps of a role and follows those three `OUTBOUND`. The synthetic data has no path to a role
through a VPC, so the end-to-end test adds one to both graphs and compares again.
`scripts/test_aws_queries.py` derives the list and the directions from the
mapping tables, and fails if a mapping change makes it stale.

## Not covered here

- Timings: at about 800 vertices they carry no signal.
- The Visualizer copies of these queries (`save_queries.py --suite aws`) are
  canvas-sized variants; see [`docs/visualizer.md`](../../docs/visualizer.md).
