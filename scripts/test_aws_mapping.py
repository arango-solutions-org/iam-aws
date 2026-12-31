"""Tests for the IAM_DEMO -> AWS Resource Ontology mapping tables and their checks.

The structural tests need nothing but the repo. The ontology tests need a checkout
of the AWS Resource Ontology and are skipped without one (CI has none).
"""

import copy
import re

import pytest
from rdflib import Graph
from rdflib.compare import isomorphic
from rdflib.namespace import OWL, RDF, RDFS

import _aws_mapping as am
from _schema import PAIR_COUNT, VERTEX_COLLECTIONS
from build_aws_extension import AWS_TTL

needs_aws = pytest.mark.skipif(not AWS_TTL.is_file(), reason=f"no AWS Resource Ontology at {AWS_TTL}")


@pytest.fixture(scope="module")
def mapping():
    return am.load()


@pytest.fixture
def draft(mapping):
    """A private copy a test may break."""
    return copy.deepcopy(mapping)


@pytest.fixture(scope="module")
def aws():
    return Graph().parse(str(AWS_TTL))


def relationship(m, edge, frm, to):
    return next(r for r in m.relationships
                if (r["edge"], r["from_collection"], r["to_collection"]) == (edge, frm, to))


def merge_inline_policies(m):
    """Map the three inline-policy collections to one class, as a `merged` mapping does.

    No class of the committed tables is merged; the status stays supported and tested.
    """
    for row in m.classes:
        if row["collection"].endswith("_inline_policy"):
            row.update({"class": "aws:InlinePolicy", "status": "merged"})
    for row in m.relationships:
        if row["to_collection"].endswith("_inline_policy"):
            row["object_class"] = "aws:InlinePolicy"
    m.extension = [r for r in m.extension if r["parent"] != "aws:InlinePolicy"]
    m.hierarchy = [r for r in m.hierarchy if r["parent"] != "aws:InlinePolicy"]


# ---- the tables as committed -------------------------------------------------

def test_mapping_ShouldCoverTheWholeSchemaWithoutStructuralProblems(mapping):
    assert am.structural_problems(mapping) == []
    assert len(mapping.classes) == len(VERTEX_COLLECTIONS) == 50
    assert len(mapping.relationships) == PAIR_COUNT == 171


def test_target_schema_ShouldKeepEveryPairDistinct(mapping):
    """Two source pairs landing on one (subject, property, object) would lose an edge type."""
    schema = am.target_schema(mapping)
    assert sum(len(pairs) for pairs in schema.values()) == PAIR_COUNT


def test_mapping_ShouldOnlyDropAttributesNoQueryReads(mapping):
    """Regression: the first draft dropped record_state, which q04 and q12 filter on."""
    queries = "".join(p.read_text() for p in (am.REPO / "queries" / "pg").glob("q*.aql"))
    queries += (am.REPO / "scripts" / "save_queries.py").read_text()
    queries += (am.REPO / "scripts" / "install_visualizer.py").read_text()
    dropped = [row["attribute"] for row in mapping.attributes if row["status"] == "drop"]
    assert dropped, "expected some source bookkeeping to be dropped"
    for attribute in dropped:
        assert not re.search(rf"\.{re.escape(attribute)}\b", queries), attribute


@needs_aws
def test_mapping_ShouldFitTheAwsOntology(mapping, aws):
    assert am.ontology_problems(mapping, aws) == []


@needs_aws
def test_extension_file_ShouldBeWhatTheTablesProduce(mapping):
    on_disk = Graph().parse(str(am.EXTENSION_FILE))
    assert isomorphic(on_disk, am.extension_graph(mapping)), \
        "run python scripts/build_aws_extension.py"


def test_mapping_ShouldKeepWhichIdentityAnInlinePolicyIsWrittenOn(mapping):
    """An inline policy without an edge to its owner must still say whether it is a role's, a user's or a group's."""
    class_of = mapping.class_of()
    assert {c: class_of[f"aws_iam_{c}_inline_policy"] for c in ("group", "role", "user")} == {
        "group": "iamx:GroupInlinePolicy", "role": "iamx:RoleInlinePolicy", "user": "iamx:UserInlinePolicy"}
    chains = am.lineage(mapping)
    assert {cls for cls in chains if "aws:InlinePolicy" in chains[cls][1:]} == {
        "iamx:GroupInlinePolicy", "iamx:RoleInlinePolicy", "iamx:UserInlinePolicy"}


def test_mapping_ShouldStateVpcMembershipOneWay(mapping):
    """`X belongsToVPC VPC` for every member; no `VPC contains X` beside it."""
    touching = [r for r in mapping.relationships if "aws:VPC" in (r["subject_class"], r["object_class"])]
    assert not [r for r in touching if r["property"] == "aws:contains"]
    members = [r for r in touching if r["property"] == "aws:belongsToVPC"]
    assert len(members) == 12 and {r["object_class"] for r in members} == {"aws:VPC"}


# ---- the extension ontology --------------------------------------------------

def test_extension_graph_ShouldImportTheAwsOntologyAndStayInItsOwnNamespace(mapping):
    g = am.extension_graph(mapping)
    assert (am.IAMX_ONTOLOGY, OWL.imports, am.AWS_ONTOLOGY) in g
    declared = {s for kind in am.EXTENSION_KINDS.values() for s in g.subjects(RDF.type, kind)}
    assert len(declared) == len(mapping.extension)
    assert all(str(term).startswith(str(am.IAMX)) for term in declared)
    # It may point at AWS terms but must not say anything about them.
    assert not [s for s in set(g.subjects()) if str(s).startswith(str(am.AWS))]


def test_extension_graph_ShouldHangEveryClassOffAParent(mapping):
    g = am.extension_graph(mapping)
    for row in mapping.extension:
        if row["kind"] == "class":
            assert (am.iri(row["term"]), RDFS.subClassOf, am.iri(row["parent"])) in g


def test_iri_WhenTermHasNoKnownPrefix_ShouldRaise():
    assert am.iri("aws:S3Bucket") == am.AWS["S3Bucket"]
    for bad in ("S3Bucket", "foo:S3Bucket", "aws:", ""):
        with pytest.raises(ValueError, match="not a prefixed term"):
            am.iri(bad)


def test_holders_of_WhenStar_ShouldBeEveryVertexCollection():
    assert am.holders_of({"holders": "*"}) == list(VERTEX_COLLECTIONS)
    assert am.holders_of({"holders": "aws_vpc|aws_subnet"}) == ["aws_vpc", "aws_subnet"]


# ---- the structural checks must actually catch things ------------------------

def test_structural_problems_WhenAPairHasNoRow_ShouldNameIt(draft):
    draft.relationships.remove(relationship(draft, "TRUSTS", "aws_iam_role", "aws_iam_role"))
    assert "relationships.csv: no row for TRUSTS aws_iam_role -> aws_iam_role" in am.structural_problems(draft)


def test_structural_problems_WhenAPairIsListedTwiceOrInvented_ShouldReportBoth(draft):
    row = relationship(draft, "USES", "aws_ec2_instance", "aws_ami")
    draft.relationships.append(dict(row))
    draft.relationships.append({**row, "to_collection": "aws_vpc", "object_class": "aws:VPC"})
    problems = am.structural_problems(draft)
    assert "relationships.csv: USES aws_ec2_instance -> aws_ami is listed 2 times" in problems
    assert "relationships.csv: USES aws_ec2_instance -> aws_vpc is not a recorded pair" in problems


def test_structural_problems_WhenDirectionAndClassesDisagree_ShouldReport(draft):
    row = relationship(draft, "SEALS", "aws_kms", "aws_ebs_volume")
    assert row["direction"] == "inverse" and row["subject_class"] == "aws:EBSVolume"
    row["direction"] = "forward"   # classes still written for the inverse reading
    assert any("subject/object classes do not match classes.csv" in p for p in am.structural_problems(draft))


def test_structural_problems_WhenACollectionIsMissingOrUnknown_ShouldReport(draft):
    draft.classes[0]["collection"] = "aws_made_up"
    problems = am.structural_problems(draft)
    assert "classes.csv: aws_made_up is not a collection of the schema" in problems
    assert any(p.startswith("classes.csv: no row for ") for p in problems)


def test_structural_problems_WhenStatusContradictsTheNamespace_ShouldReport(draft):
    relationship(draft, "TRUSTS", "aws_iam_role", "aws_iam_role")["status"] = "mapped"
    assert any("status mapped does not fit iamx:trusts" in p for p in am.structural_problems(draft))


def test_structural_problems_WhenMergedMarkerIsWrong_ShouldReport(draft):
    message = "'merged' must mark exactly the classes shared by several"
    merge_inline_policies(draft)
    assert am.structural_problems(draft) == []       # a marked merge is a valid mapping
    row = next(r for r in draft.classes if r["collection"] == "aws_iam_role_inline_policy")
    row["status"] = "alias"
    assert any(message in p for p in am.structural_problems(draft))
    row["status"] = "merged"
    next(r for r in draft.classes if r["collection"] == "aws_kms")["status"] = "merged"   # shared with nothing
    assert any(message in p for p in am.structural_problems(draft))


def test_structural_problems_WhenAnExtensionTermIsUndefinedOrUnused_ShouldReport(draft):
    draft.extension = [r for r in draft.extension if r["term"] != "iamx:trusts"]
    draft.extension.append({"term": "iamx:orphan", "kind": "object", "parent": "",
                            "domain": "aws:AWSResource", "range": "aws:AWSResource", "comment": "x"})
    problems = am.structural_problems(draft)
    assert any("iamx:trusts is not defined in extension.csv" in p for p in problems)
    assert "extension.csv: iamx:orphan is defined but nothing uses it" in problems


def test_structural_problems_WhenAnExtensionTermIsUsedAsTheWrongKind_ShouldReport(draft):
    next(r for r in draft.extension if r["term"] == "iamx:trusts")["kind"] = "datatype"
    assert any("iamx:trusts is a datatype in extension.csv, used as a object" in p
               for p in am.structural_problems(draft))


def test_structural_problems_WhenAnAttributeRowIsMalformed_ShouldReport(draft):
    draft.attributes[0].update(status="drop", term="aws:arn")
    draft.attributes[1].update(holders="aws_nope")
    draft.attributes[2].update(status="mapped", term="")
    problems = am.structural_problems(draft)
    assert any("a dropped attribute has no term" in p for p in problems)
    assert any("holder aws_nope is not a collection of the schema" in p for p in problems)
    assert any("status mapped needs a term" in p for p in problems)


def test_load_WhenATableIsMissing_ShouldRaise(tmp_path):
    with pytest.raises(FileNotFoundError):
        am.load(tmp_path)


# ---- the ontology checks must actually catch things --------------------------

@needs_aws
def test_ontology_problems_WhenAPropertyDoesNotAcceptThePair_ShouldReportDomainAndRange(draft, aws):
    row = relationship(draft, "CONTAINS", "aws_vpc", "aws_subnet")
    row["property"] = "aws:hasInstanceProfile"   # EC2Instance -> IAMInstanceProfile
    problems = am.ontology_problems(draft, aws)
    assert any("aws:Subnet is outside the domain of aws:hasInstanceProfile" in p for p in problems)
    assert any("aws:VPC is outside the range of aws:hasInstanceProfile" in p for p in problems)


@needs_aws
def test_ontology_problems_WhenATermDoesNotExist_ShouldReport(draft, aws):
    relationship(draft, "USES", "aws_ec2_instance", "aws_ami")["property"] = "aws:noSuchProperty"
    draft.classes[1]["class"] = "aws:NoSuchClass"
    problems = am.ontology_problems(draft, aws)
    assert any("aws:noSuchProperty is not declared as an owl:ObjectProperty" in p for p in problems)
    assert any("aws:NoSuchClass is not declared as an owl:Class" in p for p in problems)


@needs_aws
def test_ontology_problems_WhenAnAwsAttributeIsUsedOutsideItsDomain_ShouldReport(draft, aws):
    """The reason iamx:dnsName exists: aws:dnsName is declared for Route53RecordSet only."""
    row = next(r for r in draft.attributes if r["attribute"] == "dns_name")
    row.update(term="aws:dnsName", status="exact")
    assert any("aws:dnsName is not declared for aws_elbv2_load_balancer" in p
               for p in am.ontology_problems(draft, aws))


@needs_aws
def test_ontology_problems_WhenAnExtensionDuplicatesAFittingAwsTerm_ShouldReport(draft, aws):
    row = next(r for r in draft.attributes if r["attribute"] == "encrypted")
    row.update(term="iamx:encrypted", status="extension")
    draft.extension.append({"term": "iamx:encrypted", "kind": "datatype", "parent": "",
                            "domain": "aws:AWSResource", "range": "xsd:boolean", "comment": "x"})
    assert any("aws:encrypted already fits these holders" in p for p in am.ontology_problems(draft, aws))


@needs_aws
def test_ontology_problems_WhenAnExtensionPropertySitsUnderATypedParent_ShouldReport(draft, aws):
    """A sub-property inherits domain and range; aws:hasEffectiveAccess is typed."""
    next(r for r in draft.extension if r["term"] == "iamx:trusts")["parent"] = "aws:hasEffectiveAccess"
    assert any("parent aws:hasEffectiveAccess declares a domain or range" in p
               for p in am.ontology_problems(draft, aws))


# ---- the class hierarchy (hierarchy.csv, generated from the ontology) -----------

def test_hierarchy_ShouldLeadEveryMappedClassToTheOntologysRoot(mapping):
    chains = am.lineage(mapping)
    mapped = {row["class"] for row in mapping.classes}
    assert len(mapping.hierarchy) == 64
    assert len(set(chains) - mapped) == 15            # classes above the mapped ones
    for cls in mapped:
        assert chains[cls][0] == cls and chains[cls][-1] == "aws:AWSResource", cls
        assert len(chains[cls]) == len(set(chains[cls])), cls
    assert chains["aws:S3Bucket"] == ["aws:S3Bucket", "aws:StorageResource", "aws:AWSResource"]
    assert chains["aws:IAMRole"] == ["aws:IAMRole", "aws:IAMEntity", "aws:IAMIdentity",
                                     "aws:IdentityResource", "aws:Principal", "aws:AWSResource"]
    # an extension class hangs off the AWS class extension.csv names
    assert chains["iamx:ELBv2LoadBalancer"][:2] == ["iamx:ELBv2LoadBalancer", "aws:EC2LoadBalancer"]
    assert chains["iamx:RoleInlinePolicy"][:3] == ["iamx:RoleInlinePolicy", "aws:InlinePolicy", "aws:IAMPolicy"]
    # the two roots: a principal need not be an AWS resource
    assert chains["aws:AWSResource"] == ["aws:AWSResource"]
    assert chains["aws:Principal"] == ["aws:Principal"]
    assert {cls for cls in mapped if "aws:Principal" in chains[cls]} == {"aws:IAMGroup", "aws:IAMRole", "aws:IAMUser"}


@needs_aws
def test_hierarchy_file_ShouldBeWhatTheOntologyStates(mapping, aws):
    assert am.hierarchy_rows(mapping, aws) == mapping.hierarchy
    # the chain ends where the ontology's own vocabulary ends: prov:Entity is not part of it
    assert not any("prov" in row["parent"] or row["parent"].endswith(":Entity") for row in mapping.hierarchy)


def test_lineage_WhenAClassHasSeveralParents_ShouldListThemLevelByLevel():
    m = am.Mapping(classes=[{"collection": "c", "class": "aws:Leaf"}], hierarchy=[
        {"class": "aws:Leaf", "parent": "aws:B"}, {"class": "aws:Leaf", "parent": "aws:A"},
        {"class": "aws:A", "parent": "aws:Root"}, {"class": "aws:B", "parent": "aws:Root"}])
    assert am.lineage(m)["aws:Leaf"] == ["aws:Leaf", "aws:A", "aws:B", "aws:Root"]
    assert am.lineage(am.Mapping(classes=[{"collection": "c", "class": "aws:Alone"}]))["aws:Alone"] == ["aws:Alone"]


def test_depth_WhenAClassHasSeveralParents_ShouldCountLevelsNotAncestors(mapping):
    m = am.Mapping(hierarchy=[
        {"class": "aws:Leaf", "parent": "aws:B"}, {"class": "aws:Leaf", "parent": "aws:A"},
        {"class": "aws:A", "parent": "aws:Root"}, {"class": "aws:B", "parent": "aws:Root"}])
    assert am.depth(m, "aws:Leaf") == 3 and am.depth(m, "aws:A") == 2 and am.depth(m, "aws:Root") == 1
    m.hierarchy.append({"class": "aws:Root", "parent": "aws:Top"})
    m.hierarchy.append({"class": "aws:Leaf", "parent": "aws:Side"})     # a short path beside a long one
    assert am.depth(m, "aws:Leaf") == 4
    assert am.depth(mapping, "aws:IAMRole") == 5 and len(am.lineage(mapping)["aws:IAMRole"]) == 6


def test_curie_ShouldOnlyNameTermsOfTheTwoOntologies():
    assert am.curie(am.AWS["S3Bucket"]) == "aws:S3Bucket"
    assert am.curie(am.IAMX["AccountAdmin"]) == "iamx:AccountAdmin"
    assert am.curie(am.URIRef("http://www.w3.org/ns/prov#Entity")) is None
    assert am.curie_prefix("aws:X") == "aws" and am.curie_prefix("prov:Entity") is None
    assert am.curie_prefix("S3Bucket") is None and am.curie_prefix("aws:") is None


def test_write_hierarchy_ShouldRoundTripThroughLoad(tmp_path, mapping):
    for name in ("classes", "relationships", "attributes", "extension"):
        (tmp_path / f"{name}.csv").write_bytes((am.MAPPING_DIR / f"{name}.csv").read_bytes())
    am.write_hierarchy(mapping.hierarchy, tmp_path / "hierarchy.csv")
    assert am.load(tmp_path).hierarchy == mapping.hierarchy
    assert (tmp_path / "hierarchy.csv").read_bytes() == am.HIERARCHY_FILE.read_bytes()


def test_structural_problems_WhenTheHierarchyDisagreesWithTheExtension_ShouldReport(draft):
    draft.hierarchy = [r for r in draft.hierarchy if r["class"] != "iamx:AccountAdmin"]
    assert "hierarchy.csv: no row for iamx:AccountAdmin -> aws:IdentityResource (extension.csv)" in \
        am.structural_problems(draft)


def test_structural_problems_WhenTheHierarchyIsMalformed_ShouldReportEachDefect(draft):
    draft.hierarchy += [{"class": "aws:S3Bucket", "parent": "aws:StorageResource"},      # duplicate
                        {"class": "aws:AWSResource", "parent": "aws:S3Bucket"},           # cycle
                        {"class": "aws:KMSKey", "parent": "prov:Entity"}]                 # foreign term
    problems = am.structural_problems(draft)
    assert "hierarchy.csv: aws:S3Bucket -> aws:StorageResource is listed more than once" in problems
    assert "hierarchy.csv: aws:S3Bucket is its own ancestor" in problems
    assert "hierarchy.csv: 'prov:Entity' is not an aws: or iamx: class" in problems


def test_structural_problems_WhenAnAttributeTakesTheReservedName_ShouldReport(draft):
    next(r for r in draft.attributes if r["attribute"] == "group_name")["target_name"] = "classes"
    assert any("the name 'classes' is reserved" in p for p in am.structural_problems(draft))


@needs_aws
def test_ontology_problems_WhenTheHierarchyDriftsFromTheOntology_ShouldReportBothDirections(draft, aws):
    link = next(r for r in draft.hierarchy if r["class"] == "aws:S3Bucket")
    link["parent"] = "aws:ComputeResource"
    problems = am.ontology_problems(draft, aws)
    assert any(p.startswith("hierarchy.csv: missing aws:S3Bucket -> aws:StorageResource") for p in problems)
    assert any(p.startswith("hierarchy.csv: aws:S3Bucket -> aws:ComputeResource is not in the ontology")
               for p in problems)
