"""Unit tests for the recorded IAM_DEMO schema (no database)."""

import _schema as schema


def test_edge_pairs_ShouldFlattenEveryRecordedEndpoint():
    for edge, by_source in schema.EDGE_ENDPOINTS.items():
        flat = [(frm, to) for frm, tos in by_source.items() for to in tos]
        assert sorted(flat) == schema.EDGE_PAIRS[edge]
        assert len(flat) == len(set(flat)), f"duplicate pair in {edge}"


def test_edge_endpoints_ShouldHaveNoEmptySourceOrTargetList():
    for edge, by_source in schema.EDGE_ENDPOINTS.items():
        assert by_source, edge
        for frm, tos in by_source.items():
            assert tos, (edge, frm)


def test_edge_defs_ShouldBeTheProjectionsOfThePairsPlusTheDeclaredOnlyTargets():
    for edge, (frm, to) in schema.EDGE_DEFS.items():
        extra = schema.DECLARED_ONLY_TARGETS.get(edge, [])
        assert frm == sorted({f for f, _ in schema.EDGE_PAIRS[edge]})
        assert to == sorted([*{t for _, t in schema.EDGE_PAIRS[edge]}, *extra])


def test_edge_defs_ShouldKeepTheTargetTheOriginalDeclaresButNoEdgeUses():
    """Regression: definitions built from the pairs alone lost MAY_WRITE -> aws_sqs_queue."""
    assert schema.DECLARED_ONLY_TARGETS == {"MAY_WRITE": ["aws_sqs_queue"]}
    assert "aws_sqs_queue" in schema.EDGE_DEFS["MAY_WRITE"][1]
    assert "aws_sqs_queue" not in {to for _, to in schema.EDGE_PAIRS["MAY_WRITE"]}


def test_schema_ShouldMatchTheOriginalGraphsSize():
    assert len(schema.VERTEX_COLLECTIONS) == 50
    assert len(schema.EDGE_DEFS) == 20
    assert schema.PAIR_COUNT == 171
    # What an edge definition's from/to lists allow when read as "every combination".
    assert schema.DECLARED_COMBINATIONS == 436


def test_edge_pairs_ShouldBeAStrictSubsetOfTheDeclaredCombinationsWhereLoose():
    loose = {e for e, (frm, to) in schema.EDGE_DEFS.items()
             if len(schema.EDGE_PAIRS[e]) < len(frm) * len(to)}
    assert loose == {"LINKED_TO", "BOUND_TO", "HAS_ACCESS", "MANAGES_PERMISSIONS",
                     "MAY_READ", "MAY_WRITE", "CONTAINS", "BALANCES", "OWNS"}
    assert len(schema.EDGE_PAIRS["LINKED_TO"]) == 15
