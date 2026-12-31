"""Unit tests for the ontology build's endpoint-pair handling (no database)."""

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS

import build_ontology as bo
from _schema import DECLARED_COMBINATIONS, DECLARED_ONLY_TARGETS, EDGE_DEFS, EDGE_PAIRS, PAIR_COUNT

# rdflib's RDF/XML writer warns once per owl:unionOf list, whether or not anything is dropped.
pytestmark = pytest.mark.filterwarnings("ignore:Assertions on .* other than RDF.first:UserWarning")

IMPL = bo.IAM["implementedByCollection"]
LIVE_DEFS = {edge: (sorted(frm), sorted(to)) for edge, (frm, to) in EDGE_DEFS.items()}


def built(edge_pairs) -> tuple:
    g = Graph()
    return g, bo.add_object_properties(g, edge_pairs, IMPL)


def roundtrip(g: Graph) -> Graph:
    """Through RDF/XML, the format the build writes: blank nodes must survive it."""
    return Graph().parse(data=g.serialize(format="pretty-xml"), format="xml")


def test_add_object_properties_WhenGivenTheRecord_ShouldReadBackExactlyThe171Pairs():
    g, _ = built(EDGE_PAIRS)
    back = bo.endpoint_pairs_from_ontology(roundtrip(g))
    assert back == EDGE_PAIRS
    assert sum(len(p) for p in back.values()) == PAIR_COUNT


def test_add_object_properties_ShouldTakeDomainAndRangeFromThePairs():
    """The edge definition, less a declared target that no edge reaches."""
    g, _ = built(EDGE_PAIRS)
    for edge, (frm, declared) in EDGE_DEFS.items():
        to = [t for t in declared if t not in DECLARED_ONLY_TARGETS.get(edge, [])]
        prop = URIRef(bo.IAM[edge])
        assert bo._member_collections(g, g.value(prop, RDFS.domain)) == frm
        assert bo._member_collections(g, g.value(prop, RDFS.range)) == to
    assert len(set(g.subjects(RDF.type, OWL.ObjectProperty))) == len(EDGE_DEFS)


def test_add_object_properties_WhenDomainAndRangeAreReadAlone_ShouldAllowEveryCombination():
    """The bug this guards: without the restrictions the file says 434, not 171."""
    g, _ = built(EDGE_PAIRS)
    for restriction in list(g.subjects(RDF.type, OWL.Restriction)):
        g.remove((None, RDFS.subClassOf, restriction))
    back = bo.endpoint_pairs_from_ontology(g)
    assert sum(len(p) for p in back.values()) == 434
    assert len(back["LINKED_TO"]) == 120


def test_add_object_properties_ShouldRestrictOnlySourcesNarrowerThanTheRange():
    pairs = {"REL": [("a", "x"), ("a", "y"), ("b", "x")], "EXACT": [("a", "x"), ("b", "x")]}
    g, count = built(pairs)
    assert count == 1   # b -> x only; a reaches the whole range, EXACT needs none
    restriction = next(g.subjects(RDF.type, OWL.Restriction))
    assert g.value(restriction, OWL.onProperty) == URIRef(bo.IAM["REL"])
    assert g.value(restriction, OWL.allValuesFrom) == bo.cls("x")
    assert list(g.subjects(RDFS.subClassOf, restriction)) == [bo.cls("b")]
    assert bo.endpoint_pairs_from_ontology(g) == pairs


def test_add_object_properties_WhenASourceHasSeveralTargets_ShouldRestrictToTheirUnion():
    pairs = {"REL": [("a", "x"), ("a", "y"), ("b", "z")]}
    g, count = built(pairs)
    assert count == 2
    assert bo.endpoint_pairs_from_ontology(roundtrip(g)) == pairs


def test_add_object_properties_WhenGivenEveryCombination_ShouldWriteNoRestrictions():
    g, count = built(bo.all_combinations(LIVE_DEFS))
    assert count == 0
    assert not list(g.subjects(RDF.type, OWL.Restriction))


def test_add_object_properties_WhenSelfPair_ShouldRoundTrip():
    pairs = {"TRUSTS": [("role", "role")], "MIX": [("role", "role"), ("user", "bucket")]}
    g, _ = built(pairs)
    assert bo.endpoint_pairs_from_ontology(g) == pairs


def test_add_object_properties_WhenAnEdgeCollectionHasNoPairs_ShouldRaise():
    with pytest.raises(ValueError, match="EMPTY: no endpoint pairs"):
        built({"EMPTY": []})


def test_endpoint_pairs_from_ontology_ShouldIgnorePropertiesOutsideTheIamNamespace():
    g, _ = built({"REL": [("a", "x")]})
    foreign = URIRef("https://example.org/other#rel")
    g.add((foreign, RDF.type, OWL.ObjectProperty))
    g.add((foreign, RDFS.domain, bo.cls("a")))
    g.add((foreign, RDFS.range, bo.cls("x")))
    assert bo.endpoint_pairs_from_ontology(g) == {"REL": [("a", "x")]}


def test_choose_edge_pairs_WhenLiveDefinitionsMatchTheRecord_ShouldUseTheRecord():
    pairs, source, notes = bo.choose_edge_pairs(LIVE_DEFS)
    assert (pairs, source, notes) == (EDGE_PAIRS, bo.PAIRS_RECORDED, [])


def test_choose_edge_pairs_WhenLiveLacksTheDeclaredOnlyTarget_ShouldStillUseTheRecord():
    """Graphs generated before the target was restored hold the same 171 pairs."""
    frm, to = LIVE_DEFS["MAY_WRITE"]
    narrower = {**LIVE_DEFS, "MAY_WRITE": (frm, [t for t in to if t != "aws_sqs_queue"])}
    assert bo.choose_edge_pairs(narrower) == (EDGE_PAIRS, bo.PAIRS_RECORDED, [])


@pytest.mark.parametrize("change", [
    {"MAY_WRITE": (["aws_iam_role"], LIVE_DEFS["MAY_WRITE"][1])},          # a recorded source is missing
    {"USES": (LIVE_DEFS["USES"][0], ["aws_ami", "aws_s3_bucket"])},        # a target the original lacks
    {"NEW_EDGE": (["aws_iam_role"], ["aws_iam_role"])},                    # an unknown edge collection
])
def test_choose_edge_pairs_WhenTheRecordDoesNotDescribeTheGraph_ShouldFallBack(change):
    assert bo.choose_edge_pairs({**LIVE_DEFS, **change})[1] == bo.PAIRS_DECLARED


def test_choose_edge_pairs_WhenAnEdgeCollectionIsMissing_ShouldFallBack():
    assert bo.choose_edge_pairs({e: d for e, d in LIVE_DEFS.items() if e != "USES"})[1] == bo.PAIRS_DECLARED


def test_choose_edge_pairs_WhenLiveDefinitionsDiffer_ShouldFallBackToEveryCombinationAndSaySo():
    other = {**LIVE_DEFS, "USES": (["aws_ec2_instance", "aws_lambda_function"], ["aws_ami"])}
    pairs, source, notes = bo.choose_edge_pairs(other)
    assert source == bo.PAIRS_DECLARED
    assert pairs == bo.all_combinations(other)
    assert len(notes) == 1 and "--observe-pairs" in notes[0]


def test_choose_edge_pairs_WhenObservedMatchesTheRecord_ShouldUseItWithoutNotes():
    pairs, source, notes = bo.choose_edge_pairs(LIVE_DEFS, observed=dict(EDGE_PAIRS))
    assert (pairs, source, notes) == (EDGE_PAIRS, bo.PAIRS_OBSERVED, [])


def test_choose_edge_pairs_WhenObservedDiffersFromTheRecord_ShouldUseObservedAndReportTheDiff():
    observed = {**EDGE_PAIRS, "OWNS": EDGE_PAIRS["OWNS"][:-1]}
    pairs, source, notes = bo.choose_edge_pairs(LIVE_DEFS, observed=observed)
    assert source == bo.PAIRS_OBSERVED and pairs["OWNS"] == observed["OWNS"]
    assert len(notes) == 1 and notes[0].startswith("OWNS: differs from the record")
    assert str(EDGE_PAIRS["OWNS"][-1]) in notes[0]


def test_choose_edge_pairs_WhenAnEdgeCollectionIsEmpty_ShouldKeepItsDeclaredCombinations():
    observed = {**EDGE_PAIRS, "LOGS_TO": []}
    pairs, _, notes = bo.choose_edge_pairs(LIVE_DEFS, observed=observed)
    assert pairs["LOGS_TO"] == bo.all_combinations(LIVE_DEFS)["LOGS_TO"]
    assert notes == ["LOGS_TO: no edges to observe; kept every declared combination"]


def test_choose_edge_pairs_WhenAnEdgeLiesOutsideItsDefinition_ShouldReportIt():
    stray = ("aws_s3_bucket", "aws_ami")
    observed = {**EDGE_PAIRS, "USES": [*EDGE_PAIRS["USES"], stray]}
    _, _, notes = bo.choose_edge_pairs(LIVE_DEFS, observed=observed)
    assert any(n.startswith("USES: edges outside the edge definition") and str(stray) in n
               for n in notes)


def test_all_combinations_ShouldBeTheCrossProductOfEachDefinition():
    assert bo.all_combinations({"R": (["a", "b"], ["x", "y"])}) == \
        {"R": [("a", "x"), ("a", "y"), ("b", "x"), ("b", "y")]}
    assert sum(len(p) for p in bo.all_combinations(LIVE_DEFS).values()) == DECLARED_COMBINATIONS


# ---- alignment to the AWS Resource Ontology --------------------------------------

@pytest.mark.parametrize("parents", ["aws:IdentityResource, aws:Principal", "aws:Principal, aws:IdentityResource"])
def test_align_WhenAClassHasSeveralParents_ShouldImportEveryBranchWhateverTheirOrder(tmp_path, monkeypatch, parents):
    """Following one parent would drop Principal, or cut the role off from AWSResource."""
    ttl = tmp_path / "aws.ttl"
    ttl.write_text(f"""
        @prefix aws: <{bo.AWS}> .
        @prefix owl: <{OWL}> .
        @prefix rdfs: <{RDFS}> .
        aws:AWSResource a owl:Class .
        aws:Principal a owl:Class .
        aws:IdentityResource a owl:Class ; rdfs:subClassOf aws:AWSResource .
        aws:IAMIdentity a owl:Class ; rdfs:subClassOf {parents} .
        aws:IAMRole a owl:Class ; rdfs:subClassOf aws:IAMIdentity .
    """)
    monkeypatch.setattr(bo, "AWS_TTL", ttl)
    g = Graph()
    result = bo.align_to_aws_ontology(g, ["aws_iam_role"])
    assert result == {"bridged": 1, "unmatched": [], "aws_classes": 5}
    ancestors = set(g.transitive_objects(bo.cls("aws_iam_role"), RDFS.subClassOf))
    assert {bo.AWS["IdentityResource"], bo.AWS["AWSResource"], bo.AWS["Principal"]} <= ancestors
    assert len(list(g.triples((None, RDFS.subClassOf, None)))) == 5


@pytest.mark.parametrize("attr, pattern, expected", [
    ("name", None, False),                       # no pattern: nothing is excluded
    ("audit_note", r".*_note", True),
    ("note", r".*_note", False),                 # whole-name match, not a search
    ("update_time", r"(?!update_time$).*_time", False),
    ("scan_time", r"(?!update_time$).*_time", True),
])
def test_attr_excluded_ShouldMatchTheWholeNameAgainstTheGivenPattern(attr, pattern, expected):
    exclude = bo.re.compile(pattern) if pattern else None
    assert bo._attr_excluded(attr, exclude) is expected


def test_main_WhenExcludeAttributesIsNotARegex_ShouldExitWithAUsageError():
    import subprocess
    import sys
    from pathlib import Path
    script = Path(bo.__file__)
    done = subprocess.run([sys.executable, str(script), "--exclude-attributes", "("],
                          capture_output=True, text=True, cwd=script.parent.parent)
    assert done.returncode == 2
    assert "not a valid regex" in done.stderr
