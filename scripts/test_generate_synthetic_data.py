"""Unit tests for the synthetic data generator's pure build step (no database)."""

import json
import re
from pathlib import Path

import pytest

import generate_synthetic_data as gsd

REPO = Path(__file__).resolve().parent.parent
QUERY_DIR = REPO / "queries" / "pg"


@pytest.fixture(scope="module")
def dataset():
    return gsd.build_dataset(42)


def dump(dataset) -> str:
    return json.dumps(dataset, sort_keys=True)


def test_build_dataset_WhenSameSeed_ShouldBeByteIdentical(dataset):
    assert dump(gsd.build_dataset(42)) == dump(dataset)


def test_build_dataset_WhenDifferentSeed_ShouldDiffer(dataset):
    assert dump(gsd.build_dataset(43)) != dump(dataset)


def test_build_dataset_ShouldPopulateEveryCollectionOfTheSchema(dataset):
    vertices, edges, _ = dataset
    assert set(vertices) == set(gsd.VERTEX_COLLECTIONS)
    assert set(edges) == set(gsd.EDGE_DEFS)
    assert all(vertices[c] for c in gsd.VERTEX_COLLECTIONS)
    assert all(edges[e] for e in gsd.EDGE_DEFS)


def test_build_dataset_ShouldHaveUniqueKeysPerCollection(dataset):
    vertices, edges, _ = dataset
    for coll, docs in {**vertices, **edges}.items():
        keys = [d["_key"] for d in docs]
        assert len(keys) == len(set(keys)), f"duplicate _key in {coll}"


def test_build_dataset_EdgesShouldRespectDomainRangeAndPointAtRealVertices(dataset):
    vertices, edges, _ = dataset
    ids = {f"{c}/{d['_key']}" for c, docs in vertices.items() for d in docs}
    for name, docs in edges.items():
        frm_colls, to_colls = gsd.EDGE_DEFS[name]
        for d in docs:
            assert d["_from"] in ids and d["_to"] in ids, (name, d["_key"])
            assert d["_from"].split("/")[0] in frm_colls, (name, d["_from"])
            assert d["_to"].split("/")[0] in to_colls, (name, d["_to"])


def endpoint_pairs(docs) -> set:
    return {(d["_from"].split("/")[0], d["_to"].split("/")[0]) for d in docs}


def test_build_dataset_ShouldHoldExactlyTheRecordedEndpointPairs(dataset):
    """Regression: endpoints were drawn independently from the from/to lists, which
    planted pairs the original data lacks (37 LINKED_TO pairs where 15 are real).
    Covers the planted scenarios too, since they share the edge lists."""
    _, edges, _ = dataset
    for name, docs in edges.items():
        assert endpoint_pairs(docs) == set(gsd.EDGE_PAIRS[name]), name


@pytest.mark.parametrize("seed", [1, 7, 43])
def test_build_dataset_WhenSeedChanges_ShouldStillHoldExactlyTheRecordedPairs(seed):
    _, edges, _ = gsd.build_dataset(seed)
    assert {n: endpoint_pairs(d) for n, d in edges.items()} == \
        {n: set(p) for n, p in gsd.EDGE_PAIRS.items()}


def test_build_dataset_ShouldDenormalizeEndpointCollectionsOntoEveryEdge(dataset):
    """docs/schema-analysis.md: source/target_kind must equal the endpoint collections."""
    _, edges, _ = dataset
    for name, docs in edges.items():
        for d in docs:
            assert (d["source_kind"], d["target_kind"]) == \
                (d["_from"].split("/")[0], d["_to"].split("/")[0]), (name, d["_key"])


def test_wire_general_edges_WhenAPairCannotBeWired_ShouldFailLoudly():
    """A self-pair over a single document can never yield an edge: say so, don't drop it."""
    gen = gsd.Gen(42)
    vertices = gsd.generate_population(gen)
    vertices["aws_sqs_queue"] = vertices["aws_sqs_queue"][:1]   # LINKED_TO: sqs_queue -> sqs_queue
    with pytest.raises(RuntimeError, match="LINKED_TO aws_sqs_queue -> aws_sqs_queue"):
        gsd.wire_general_edges(gen, vertices)


def test_wire_general_edges_ShouldReachEachTargetCount():
    gen = gsd.Gen(42)
    edges = gsd.wire_general_edges(gen, gsd.generate_population(gen))
    for name, docs in edges.items():
        assert len(docs) == max(gsd.EDGE_TARGET_COUNT[name], len(gsd.EDGE_PAIRS[name])), name


def test_build_dataset_ShouldOnlyUseTheFictitiousAccount(dataset):
    accounts = set(re.findall(r"arn:aws:[a-z0-9-]*:[a-z0-9-]*:(\d{12}):", dump(dataset)))
    assert accounts == {gsd.ACCOUNT_ID}


def test_seed_arns_ShouldMatchLiteralsInQueryFilesAndSavedQueries(dataset):
    """q06-q08 and save_queries.py hardcode the planted ARNs; they must stay in sync."""
    _, _, seed_arns = dataset
    q6, q7, q8 = (next(QUERY_DIR.glob(f"q0{n}_*.aql")).read_text() for n in (6, 7, 8))
    saved = (REPO / "scripts" / "save_queries.py").read_text()
    assert seed_arns["q6_role_arn"] in q6
    assert seed_arns["q7_bucket_arn"] in q7
    assert seed_arns["q8_user_arn"] in q8 and seed_arns["q8_bucket_arn"] in q8
    for arn in seed_arns.values():
        assert arn in saved


def test_baseline_indexes_ShouldCoverDocumentedIndexesAndLeaveTheQ02Gap():
    specs = gsd.baseline_indexes()
    by_coll = {}
    for coll, spec in specs:
        by_coll.setdefault(coll, []).append(spec)
        assert coll in gsd.VERTEX_COLLECTIONS or coll in gsd.EDGE_DEFS
        assert not spec["name"].startswith("iam_")   # owned by install/teardown_indexes.py
    for coll in gsd.VCI_BOTH:
        assert {"vci_from_target_kind", "vci_to_source_kind"} <= \
            {s["name"] for s in by_coll[coll]}
    for coll in gsd.VERTEX_COLLECTIONS:
        assert ["resource_uid"] in [s["fields"] for s in by_coll[coll]]
    # q02 filters aws_ebs_volume on (encrypted, tenant_id): no baseline index may cover it.
    assert [s["fields"] for s in by_coll["aws_ebs_volume"]] == [["resource_uid"]]
    names = [(c, s["name"]) for c, s in specs]
    assert len(names) == len(set(names))
