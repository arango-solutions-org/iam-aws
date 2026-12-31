"""The IAM_DEMO schema: which vertex collections each edge collection really connects.

An ArangoDB edge definition holds one "from" list and one "to" list per edge
collection, so it cannot say which source goes with which target. Read naively,
the 20 definitions allow 436 from->to combinations; the original dataset uses
171 of them. `EDGE_ENDPOINTS` records those 171, `DECLARED_ONLY_TARGETS` the one
target the original definitions list but no edge reaches, and everything else
here is derived from the two:

- `EDGE_PAIRS`  the same pairs as flat (from, to) lists, per edge collection
- `EDGE_DEFS`   the (from list, to list) form a named graph needs; identical to
                the original graph's edge definitions
- `VERTEX_COLLECTIONS`  every collection that appears on either side

Provenance: observed 2026-12-19 on the original dataset by grouping every edge
collection on the collections of `_from` and `_to`; the declared-only target comes
from the original graph's edge definitions. Schema names only: no
counts and no data values. `build_ontology.py --observe-pairs` repeats the scan
against any database and reports where it differs from this record.

Consumers: `generate_synthetic_data.py` wires edges only along these pairs, and
`build_ontology.py` writes them into the ontology as per-class restrictions.
"""

# edge collection -> source collection -> target collections it really points at
EDGE_ENDPOINTS = {
    "LINKED_TO": {
        "aws_autoscaling_group": ["aws_elb_load_balancer", "aws_subnet"],
        "aws_ebs_snapshot": ["aws_ebs_volume"],
        "aws_ec2_instance": ["aws_iam_instance_profile"],
        "aws_ecs_container_instance": ["aws_ec2_instance"],
        "aws_ecs_service": ["aws_ecs_task_definition", "aws_iam_role"],
        "aws_ecs_task": ["aws_ecs_task_definition"],
        "aws_ecs_task_definition": ["aws_iam_role"],
        "aws_eks_cluster": ["aws_iam_role"],
        "aws_eks_nodegroup": ["aws_eks_cluster", "aws_iam_role"],
        "aws_kms_alias": ["aws_kms"],
        "aws_lambda_function": ["aws_iam_role"],
        "aws_sqs_queue": ["aws_sqs_queue"],
    },
    "ACTS_AS": {
        "aws_iam_instance_profile": ["aws_iam_role"],
    },
    "BOUND_TO": {
        "aws_ebs_volume": ["aws_ec2_instance"],
        "aws_elastic_ip": ["aws_ec2_instance"],
        "aws_eni": ["aws_ec2_instance", "aws_elastic_ip"],
        "aws_iam_aws_managed_policy": ["aws_iam_group", "aws_iam_role", "aws_iam_user"],
        "aws_iam_policy": ["aws_iam_group", "aws_iam_role", "aws_iam_user"],
        "aws_rds_db_snapshot": ["aws_rds_instance"],
        "aws_route_table": ["aws_vpc"],
        "aws_subnet": ["aws_elbv2_load_balancer", "aws_network_acl"],
        "aws_vpc_internet_gateway": ["aws_vpc"],
    },
    "HAS_ACCESS": {
        "aws_iam_role": [
            "aws_dynamodb", "aws_ec2_instance", "aws_eni", "aws_iam_group", "aws_iam_instance_profile",
            "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_cluster", "aws_rds_instance",
            "aws_s3_bucket",
        ],
        "aws_iam_user": [
            "aws_dynamodb", "aws_ec2_instance", "aws_eni", "aws_iam_group", "aws_iam_instance_profile",
            "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_instance",
            "aws_redshift_cluster", "aws_s3_bucket",
        ],
    },
    "MAY_ASSUME": {
        "aws_iam_role": ["aws_iam_role"],
        "aws_iam_user": ["aws_iam_role"],
    },
    "MANAGES_PERMISSIONS": {
        "aws_iam_role": [
            "aws_dynamodb", "aws_eni", "aws_iam_group", "aws_iam_policy", "aws_iam_role", "aws_iam_user",
            "aws_lambda_function", "aws_rds_instance", "aws_s3_bucket", "aws_vpc_endpoint",
        ],
        "aws_iam_user": [
            "aws_dynamodb", "aws_eni", "aws_iam_policy", "aws_iam_role", "aws_iam_user",
            "aws_lambda_function", "aws_rds_instance", "aws_redshift_cluster", "aws_s3_bucket",
            "aws_vpc_endpoint",
        ],
    },
    "MAY_READ": {
        "aws_iam_role": [
            "aws_dynamodb", "aws_ec2_instance", "aws_iam_group", "aws_iam_instance_profile",
            "aws_iam_policy", "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_cluster",
            "aws_rds_instance", "aws_s3_bucket",
        ],
        "aws_iam_user": [
            "aws_dynamodb", "aws_ec2_instance", "aws_iam_instance_profile", "aws_iam_policy",
            "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_instance",
            "aws_redshift_cluster", "aws_s3_bucket",
        ],
    },
    "MAY_WRITE": {
        "aws_iam_role": [
            "aws_dynamodb", "aws_ec2_instance", "aws_eni", "aws_iam_group", "aws_iam_instance_profile",
            "aws_iam_policy", "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_cluster",
            "aws_rds_instance", "aws_s3_bucket", "aws_vpc_endpoint",
        ],
        "aws_iam_user": [
            "aws_dynamodb", "aws_ec2_instance", "aws_eni", "aws_iam_instance_profile", "aws_iam_policy",
            "aws_iam_role", "aws_iam_user", "aws_lambda_function", "aws_rds_instance",
            "aws_redshift_cluster", "aws_s3_bucket", "aws_vpc_endpoint",
        ],
    },
    "CONTAINS": {
        "aws_autoscaling_group": ["aws_ec2_instance"],
        "aws_ecs_cluster": ["aws_ecs_container_instance", "aws_ecs_service", "aws_ecs_task"],
        "aws_rds_cluster": ["aws_rds_instance"],
        "aws_security_group": ["aws_security_group_rule"],
        "aws_subnet": [
            "aws_ec2_instance", "aws_elb_load_balancer", "aws_eni", "aws_vpc_endpoint",
            "aws_vpc_nat_gateway",
        ],
        "aws_vpc": [
            "aws_ec2_instance", "aws_eks_cluster", "aws_elb_load_balancer", "aws_elbv2_load_balancer",
            "aws_elbv2_target_group", "aws_eni", "aws_network_acl", "aws_redshift_cluster", "aws_subnet",
            "aws_vpc_endpoint", "aws_vpc_nat_gateway",
        ],
    },
    "GOVERNS": {
        "aws_security_group": [
            "aws_ec2_instance", "aws_elb_load_balancer", "aws_elbv2_load_balancer", "aws_eni",
        ],
    },
    "SEALED_BY": {
        "aws_secretsmanager_secret": ["aws_kms"],
    },
    "SEALS": {
        "aws_kms": [
            "aws_docdb_cluster", "aws_dynamodb", "aws_ebs_snapshot", "aws_ebs_volume", "aws_ecr_repository",
            "aws_efs_file_system", "aws_rds_db_snapshot",
        ],
    },
    "RUNS_ON": {
        "aws_ecs_task": ["aws_ecs_container_instance"],
    },
    "BALANCES": {
        "aws_elb_load_balancer": ["aws_ec2_instance"],
        "aws_elbv2_load_balancer": ["aws_elbv2_target_group"],
    },
    "LOGS_TO": {
        "aws_elbv2_load_balancer": ["aws_s3_bucket"],
    },
    "ROUTES_TO": {
        "aws_route_table": [
            "aws_ec2_instance", "aws_eni", "aws_subnet", "aws_vpc_endpoint", "aws_vpc_internet_gateway",
            "aws_vpc_nat_gateway",
        ],
    },
    "OWNS": {
        "aws_iam_group": ["aws_iam_group_inline_policy"],
        "aws_iam_role": ["aws_iam_role_inline_policy"],
        "aws_iam_user": ["aws_iam_user_inline_policy"],
    },
    "FRONTED_BY": {
        "aws_iam_role": ["aws_account_admin"],
    },
    "TRUSTS": {
        "aws_iam_role": ["aws_iam_role"],
    },
    "USES": {
        "aws_ec2_instance": ["aws_ami"],
    },
}

# edge collection -> targets its original edge definition lists though no edge points there
DECLARED_ONLY_TARGETS = {
    "MAY_WRITE": ["aws_sqs_queue"],
}

EDGE_PAIRS = {
    edge: [(frm, to) for frm, tos in sorted(by_source.items()) for to in sorted(tos)]
    for edge, by_source in EDGE_ENDPOINTS.items()
}
EDGE_DEFS = {
    edge: (sorted({frm for frm, _ in pairs}),
           sorted({to for _, to in pairs} | set(DECLARED_ONLY_TARGETS.get(edge, []))))
    for edge, pairs in EDGE_PAIRS.items()
}
VERTEX_COLLECTIONS = sorted({c for frm, to in EDGE_DEFS.values() for c in frm + to})
PAIR_COUNT = sum(len(pairs) for pairs in EDGE_PAIRS.values())
DECLARED_COMBINATIONS = sum(len(frm) * len(to) for frm, to in EDGE_DEFS.values())

assert len(VERTEX_COLLECTIONS) == 50, f"expected 50 vertex collections, got {len(VERTEX_COLLECTIONS)}"
assert len(EDGE_DEFS) == 20, f"expected 20 edge collections, got {len(EDGE_DEFS)}"
assert PAIR_COUNT == 171, f"expected 171 endpoint pairs, got {PAIR_COUNT}"
