"""Unit tests for the AWS-vocabulary graph build (pure; no database, no ontology checkout)."""

import copy
import json

import pytest

import _aws_mapping as am
import generate_aws_graph as gag
import generate_synthetic_data as gsd


@pytest.fixture(scope="module")
def source():
    return gsd.build_dataset(42)


@pytest.fixture(scope="module")
def built():
    return gag.build_aws_dataset(42)


@pytest.fixture
def draft():
    """A private copy of the mapping a test may break."""
    return copy.deepcopy(am.load())


def by_key(docs_by_collection) -> dict:
    return {d["_key"]: (coll, d) for coll, docs in docs_by_collection.items() for d in docs}


def endpoint_pairs(docs) -> set:
    return {(d["_from"].split("/")[0], d["_to"].split("/")[0]) for d in docs}


# ---- shape ---------------------------------------------------------------------

def test_build_ShouldBeDeterministicAndDifferBySeed(built):
    dump = lambda b: json.dumps(b[:3], sort_keys=True)   # noqa: E731
    assert dump(gag.build_aws_dataset(42)) == dump(built)
    assert dump(gag.build_aws_dataset(43)) != dump(built)


def test_build_ShouldKeepEveryVertexAndEdgeOfTheSourceGraph(source, built):
    src_v, src_e, src_arns = source
    vertices, edges, arns, _ = built
    assert sum(map(len, vertices.values())) == sum(map(len, src_v.values()))
    assert sum(map(len, edges.values())) == sum(map(len, src_e.values()))
    assert arns == src_arns
    assert set(by_key(vertices)) == set(by_key(src_v))


def test_build_ShouldUseOneCollectionPerClassAndPerProperty(built):
    vertices, edges, _, plan = built
    mapping = am.load()
    assert set(vertices) == {am.local(r["class"]) for r in mapping.classes}
    assert set(edges) == {am.local(r["property"]) for r in mapping.relationships}
    assert len(vertices) == 50 and len(edges) == 30
    assert all(vertices.values()) and all(edges.values())
    assert not set(vertices) & set(edges)
    assert set(plan.edge_defs) == set(edges)


def test_build_ShouldPutEachVertexInItsMappedClassCollection(source, built):
    src_v, _, _ = source
    vertices, _, _, plan = built
    placed = by_key(vertices)
    for coll, docs in src_v.items():
        for d in docs:
            assert placed[d["_key"]][0] == plan.collection_of[coll], d["_key"]
    # each kind of inline policy has its own class, and all are found through their superclass
    for kind in ("Group", "Role", "User"):
        assert vertices[f"{kind}InlinePolicy"], kind
        assert all(d["classes"][:2] == [f"{kind}InlinePolicy", "InlinePolicy"]
                   for d in vertices[f"{kind}InlinePolicy"]), kind


def test_build_EdgesShouldCoverExactlyTheMappedPairs(built):
    """The mapped graph has the pairs the tables promise: no more, none missing."""
    _, edges, _, _ = built
    expected = {am.local(prop): {(am.local(s), am.local(o)) for s, o in pairs}
                for prop, pairs in am.target_schema(am.load()).items()}
    assert {prop: endpoint_pairs(docs) for prop, docs in edges.items()} == expected
    assert sum(len(p) for p in expected.values()) == 171


def test_build_EdgesShouldPointAtRealVerticesInsideTheirEdgeDefinition(built):
    vertices, edges, _, plan = built
    ids = {f"{coll}/{d['_key']}" for coll, docs in vertices.items() for d in docs}
    for prop, docs in edges.items():
        frm, to = plan.edge_defs[prop]
        for d in docs:
            assert d["_from"] in ids and d["_to"] in ids, (prop, d["_key"])
            assert d["_from"].split("/")[0] in frm and d["_to"].split("/")[0] in to, (prop, d["_key"])


def test_build_WhenTheOntologyStatesTheFactTheOtherWay_ShouldTurnTheEdgeRound(source, built):
    """SEALS runs key -> resource in the source; encryptedWith runs resource -> key."""
    _, src_e, _ = source
    _, edges, _, _ = built
    src = src_e["SEALS"][0]
    key_id, resource_id = src["_from"].split("/")[1], src["_to"].split("/")[1]
    turned = next(d for d in edges["encryptedWith"] if d["_from"].endswith("/" + resource_id)
                  and d["_to"] == f"KMSKey/{key_id}")
    assert turned["destinationClass"] == "KMSKey"
    assert turned["sourceClass"] == turned["_from"].split("/")[0]
    assert all(d["_to"].startswith("KMSKey/") for d in edges["encryptedWith"])
    # CONTAINS runs VPC -> member; belongsToVPC runs member -> VPC, like the source's route tables already did
    contained = next(d for d in src_e["CONTAINS"] if d["_from"].startswith("aws_vpc/"))
    assert any(d["_from"].endswith("/" + contained["_to"].split("/")[1])
               and d["_to"] == "VPC/" + contained["_from"].split("/")[1] for d in edges["belongsToVPC"])
    assert all(d["_to"].startswith("VPC/") for d in edges["belongsToVPC"])
    assert not [d for d in edges["contains"] if d["_from"].startswith("VPC/")]
    # ...and a forward mapping keeps its direction
    fwd = src_e["MAY_ASSUME"][0]
    assert any(d["_from"].endswith("/" + fwd["_from"].split("/")[1])
               and d["_to"].endswith("/" + fwd["_to"].split("/")[1]) for d in edges["canAssumeRole"])


def test_build_ShouldDenormalizeEndpointClassesOntoEveryEdge(built):
    _, edges, _, _ = built
    for prop, docs in edges.items():
        for d in docs:
            assert (d["sourceClass"], d["destinationClass"]) == \
                (d["_from"].split("/")[0], d["_to"].split("/")[0]), (prop, d["_key"])


# ---- attributes ----------------------------------------------------------------

def test_build_ShouldRenameAttributesToTheOntologysNamesAndDropBookkeeping(source, built):
    src_v, _, _ = source
    vertices, _, _, _ = built
    src = next(d for d in src_v["aws_s3_bucket"] if d["_key"] == "acme_seed_q34_bucket")
    out = by_key(vertices)["acme_seed_q34_bucket"][1]
    assert out["arn"] == src["resource_uid"]
    assert out["resourceName"] == src["name"]
    assert out["sensitiveData"] is True and out["tenantId"] == src["tenant_id"]
    assert out["tags"] == src["tags"] and out["region"] == src["region"]
    assert out["recordState"] == 1 and out["isRetired"] is False
    source_names = {r["attribute"] for r in am.load().attributes}
    target_names = {r["target_name"] for r in am.load().attributes}
    for coll, docs in vertices.items():
        for d in docs:
            leftover = (set(d) & source_names) - target_names
            assert not leftover, (coll, d["_key"], leftover)
            assert "_collection" not in d


def test_build_ShouldConvertEpochMillisecondsToDateTimes(source, built):
    src_v, src_e, _ = source
    vertices, edges, _, _ = built
    src = src_v["aws_iam_role"][0]
    out = by_key(vertices)[src["_key"]][1]
    assert out["creationDate"] == gag.epoch_ms_to_datetime(src["create_time"])
    assert out["creationDate"].endswith("Z") and "T" in out["creationDate"]
    assert all(d["lastModifiedDate"].endswith("Z") for docs in edges.values() for d in docs)


def test_epoch_ms_to_datetime_ShouldBeIso8601UtcWithMilliseconds():
    assert gag.epoch_ms_to_datetime(0) == "1970-01-01T00:00:00.000Z"
    assert gag.epoch_ms_to_datetime(1700000000123) == "2023-11-14T22:13:20.123Z"


# ---- indexes -------------------------------------------------------------------

def test_index_specs_ShouldCarryTheBaselineOntoMappedCollectionsAndFields(built):
    _, edges, _, plan = built
    specs = plan.index_specs(gsd.baseline_indexes())
    by_coll = {}
    for coll, spec in specs:
        by_coll.setdefault(coll, {})[spec["name"]] = spec["fields"]
        assert coll in plan.vertex_collections or coll in edges
        assert not spec["name"].startswith("iam_")   # owned by install/teardown_indexes.py
    assert len(specs) == len({(c, s["name"]) for c, s in specs})
    # HAS_ACCESS carried both vertex-centric indexes; they follow it to hasEffectiveAccess.
    assert by_coll["hasEffectiveAccess"]["idx_from_destinationClass"] == ["_from", "destinationClass"]
    assert by_coll["hasEffectiveAccess"]["idx_to_sourceClass"] == ["_to", "sourceClass"]
    assert by_coll["S3Bucket"]["idx_sensitiveData"] == ["sensitiveData"]
    assert by_coll["LambdaFunction"]["idx_tags_account"] == ["tags.account"]
    assert all(by_coll[c]["idx_arn"] == ["arn"] for c in plan.vertex_collections)
    # The q02 gap is kept: no baseline index covers the volume's encrypted / tenantId filter.
    assert by_coll["EBSVolume"] == {"idx_arn": ["arn"]}


def test_index_specs_WhenAnIndexedAttributeIsUnmapped_ShouldRaise(built):
    _, _, _, plan = built
    with pytest.raises(gag.MappingError, match="indexed vertex attribute 'nope'"):
        plan.index_specs([("aws_vpc", {"type": "persistent", "name": "x", "fields": ["nope"]})])


def test_index_specs_WhenAnIndexedAttributeIsDropped_ShouldSkipTheIndex(built):
    _, _, _, plan = built
    assert plan.index_specs([("aws_vpc", {"type": "persistent", "name": "x", "fields": ["owner"]})]) == []


# ---- the tables must be able to say no -----------------------------------------

def test_build_WhenTheTablesAreInconsistent_ShouldRefuse(draft):
    draft.relationships.pop()
    with pytest.raises(gag.MappingError, match="mapping tables are inconsistent"):
        gag.build_aws_dataset(42, draft)


def test_build_WhenAVertexAttributeHasNoRow_ShouldNameIt(draft):
    draft.attributes = [r for r in draft.attributes
                        if not (r["attribute"] == "is_publicly_accessible" and r["on"] == "vertex")]
    with pytest.raises(gag.MappingError, match="attribute 'is_publicly_accessible' has no row"):
        gag.build_aws_dataset(42, draft)


def test_build_WhenAnAttributeIsNotDeclaredForACollectionThatHasIt_ShouldNameIt(draft):
    next(r for r in draft.attributes if r["attribute"] == "encrypted")["holders"] = "aws_ebs_snapshot"
    with pytest.raises(gag.MappingError, match="'encrypted' has no row in attributes.csv that covers aws_ebs_volume"):
        gag.build_aws_dataset(42, draft)


def test_build_WhenAnEdgeAttributeHasNoRow_ShouldNameIt(draft):
    draft.attributes = [r for r in draft.attributes
                        if not (r["attribute"] == "is_retired" and r["on"] == "edge")]
    with pytest.raises(gag.MappingError, match="edge attribute 'is_retired' has no row"):
        gag.build_aws_dataset(42, draft)


def test_build_WhenAnAttributeIsMarkedDropped_ShouldLeaveItOut(draft):
    row = next(r for r in draft.attributes if r["attribute"] == "region")
    row.update(status="drop", term="", target_name="")
    vertices, _, _, _ = gag.build_aws_dataset(42, draft)
    assert all("region" not in d for docs in vertices.values() for d in docs)


def test_plan_edge_WhenThePairIsNotInTheTables_ShouldRaise(built):
    _, _, _, plan = built
    stray = {"_key": "k", "_from": "aws_vpc/a", "_to": "aws_ami/b"}
    with pytest.raises(gag.MappingError, match="USES aws_vpc -> aws_ami has no row"):
        plan.edge("USES", stray)


# ---- class hierarchy -------------------------------------------------------------

def test_build_ShouldStoreOnEveryVertexItsClassAndThatClasssAncestors(built):
    vertices, _, _, plan = built
    chains = am.lineage(am.load())
    for coll, docs in vertices.items():
        expected = plan.classes_of[coll]
        assert expected[0] == coll and expected[-1] == "AWSResource", coll
        assert [f"{t.split(':')[1]}" for t in next(c for k, c in chains.items() if am.local(k) == coll)] == expected
        for d in docs:
            assert d["classes"] == expected, (coll, d["_key"])
    assert by_key(vertices)["acme_seed_q34_bucket"][1]["classes"] == ["S3Bucket", "StorageResource", "AWSResource"]
    assert by_key(vertices)["acme_seed_q6_role0"][1]["classes"] == \
        ["IAMRole", "IAMEntity", "IAMIdentity", "IdentityResource", "Principal", "AWSResource"]
    # a superclass is what vertices of different collections have in common
    storage = {coll for coll, docs in vertices.items() if "StorageResource" in docs[0]["classes"]}
    assert {"S3Bucket", "EBSVolume", "EFSFileSystem"} <= storage and "IAMRole" not in storage


def test_build_ShouldGiveEachVertexItsOwnListOfClasses(built):
    vertices, _, _, plan = built
    first, second = vertices["S3Bucket"][0], vertices["S3Bucket"][1]
    assert first["classes"] == second["classes"] and first["classes"] is not second["classes"]
    assert first["classes"] is not plan.classes_of["S3Bucket"]

