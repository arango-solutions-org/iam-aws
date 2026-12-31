# PG query suite — results (FR-1)

Row counts on the synthetic dataset this repo generates.

## 1. Synthetic dataset (what you get from this repo)

Produced by `scripts/generate_synthetic_data.py` with the default
`SYNTHETIC_SEED=42` (~800 vertices / ~600 edges). The generator is deterministic,
so these row counts are exact. `tests/e2e/test_demo_roundtrip.py` asserts them on
every CI run. Execution times at this scale are a few milliseconds and carry no
performance signal, so they are omitted.

Reproduce with `python scripts/eval_indexes.py` (explain plan + row count per query).

| # | File | Description | Synthetic rows |
|---|------|-------------|---------------:|
| 1 | q01_s3_kms_encryption.aql | S3 buckets with customer-managed KMS key | 8 |
| 2 | q02_unencrypted_ebs_on_instances.aql | Instances with unencrypted EBS volumes | 3 |
| 3 | q03_public_ec2_sensitive_s3.aql | Public EC2 → sensitive S3 (3-hop) | 1 |
| 4 | q04_public_ec2_admin_roles.aql | Public EC2 with admin roles (2-hop) | 1 |
| 5 | q05_public_lambda_admin_roles.aql | Public Lambda with admin roles | 1 |
| 6 | q06_blast_radius_role_to_ec2.aql | Blast radius: role → EC2 (indirect assume) | 1 |
| 7 | q07_reverse_blast_radius_s3.aql | Reverse blast radius: roles → S3 bucket | 1 |
| 8 | q08_reachability_user_to_s3.aql | K_PATHS user → bucket | 1 |
| 9 | q09_all_principals_to_s3.aql | All principals → S3 (bounded) | 91 |
| 10 | q10_nonadmin_write_chain.aql | Non-admin 5-hop write/read chain | 1 |
| 11 | q11_tagged_lambda_role_sensitive_s3.aql | prod-tagged Lambda → role → sensitive S3 | 1 |
| 12 | q12_privilege_escalation.aql | Privilege escalation to admin roles | 6 |
| 13 | q13_circular_trust.aql | Circular trust (3-cycles of MAY_ASSUME) | 1 |

Each query is guaranteed a hit by a planted scenario in the generator (for
example a MAY_ASSUME triangle for q13). See `docs/synthetic-data.md`.

## 2. Production scale

The suite was first restored against a production-scale graph of the same shape
on an ArangoDB 3.12 cluster. That dataset is not part of this repo, and its
results are not published. Two findings from it carry over and are written into
the query files: the correctness fixes listed below, and the traversal options
on q10, which made its 5-hop traversal about 20% faster there. The same options
gave no measurable benefit on q06/q07 and were not applied. See
docs/indexing-evaluation.md, "Traversal OPTIONS evaluation".

## Port adaptations

1. Named graph `IAM_DEMO`.
2. Cluster-safe `WITH` clauses covering every vertex collection reachable per the
   `IAM_DEMO` edge definitions (cluster error 1521 otherwise).
3. Correctness fixes noted per file in the header comments (Q2 PRUNE→FILTER, Q6
   single-edge `[*]` no-op).
4. Literal bind values (ARNs, `tenant_id == 2`, `tags.account == "prod"`) point at
   entities the synthetic generator plants.
   `scripts/test_generate_synthetic_data.py` keeps them in sync.
