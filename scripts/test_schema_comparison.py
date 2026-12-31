"""Unit tests for the schema-analysis comparison (no database, no analyzer).

The analysis is built here in the shape arango-schema-analyzer returns for the
mapped graph, from the same tables the graph is built from. Each test then
breaks one thing and checks the comparison names it. The ontology-dependent
parts are skipped without a checkout of the AWS Resource Ontology (CI has none).
"""

import copy

import pytest
from rdflib import Graph

import _aws_mapping as am
import _schema_comparison as sc
import compare_schema_analysis as cli
from build_aws_extension import AWS_TTL
from generate_aws_graph import Plan

needs_aws = pytest.mark.skipif(not AWS_TTL.is_file(), reason=f"no AWS Resource Ontology at {AWS_TTL}")

VERTEX_ATTRIBUTES = ["arn", "classes", "creationDate", "tenantId", "region", "resourceName", "tags", "isRetired"]
EDGE_ATTRIBUTES = ["destinationClass", "lastModifiedDate", "tenantId", "sourceClass", "isRetired"]
EXTRA = {"S3Bucket": ["defaultEncryptionType", "recordState", "isPubliclyAccessible", "kmsMasterKeyId",
                      "sensitiveData", "lastModifiedDate"],
         "IAMRole": ["isAdministrator"], "EBSVolume": ["encrypted"]}


def properties(names, multi=()):
    return [{"name": n, "type": "string", **({"multiValued": True} if n in multi else {})} for n in sorted(names)]


@pytest.fixture(scope="module")
def mapping():
    return am.load()


@pytest.fixture(scope="module")
def plan(mapping):
    return Plan(mapping)


@pytest.fixture
def analysis(plan):
    """What the analyzer reports for a correctly built IAM_AWS: one entity per class, one relationship per property."""
    entities, entity_map, relationships, relationship_map = [], {}, [], {}
    for cls in plan.vertex_collections:
        entities.append({"name": cls, "labels": [cls],
                         "properties": properties(VERTEX_ATTRIBUTES + EXTRA.get(cls, []), multi={"classes"})})
        entity_map[cls] = {"style": "COLLECTION", "collectionName": cls}
    for prop, (sources, targets) in plan.edge_defs.items():
        name = prop.upper()
        relationships.append({"type": name,
                              "fromEntity": sources[0] if len(sources) == 1 else "Any",
                              "toEntity": targets[0] if len(targets) == 1 else "Any",
                              "properties": properties(EDGE_ATTRIBUTES)})
        relationship_map[name] = {"style": "DEDICATED_COLLECTION", "edgeCollectionName": prop}
    return {"conceptualSchema": {"entities": entities, "relationships": relationships},
            "physicalMapping": {"entities": entity_map, "relationships": relationship_map}}


@pytest.fixture
def stored(plan):
    return {cls: [list(chain)] for cls, chain in plan.classes_of.items()}


@pytest.fixture(scope="module")
def ontology(mapping):
    g = Graph().parse(str(AWS_TTL))
    g += am.extension_graph(mapping)
    return g


def entity(analysis, name):
    return next(e for e in analysis["conceptualSchema"]["entities"] if e["name"] == name)


def relationship(analysis, name):
    return next(r for r in analysis["conceptualSchema"]["relationships"] if r["type"] == name)


# ---- a correct database ----------------------------------------------------------

def test_compare_WhenTheGraphIsBuiltFromTheMapping_ShouldFindNothingUnexpected(analysis, mapping, stored):
    c = sc.compare(analysis, mapping, stored, analyzer="test")
    assert c.ok and c.unexpected == []
    assert len(c.classes["wanted"]) == len(c.classes["found"]) == 50
    assert len(c.relationships["wanted"]) == len(c.relationships["found"]) == 30
    assert c.relationships["pairs"] == 171
    assert c.hierarchy["links"] == 64 and len(c.hierarchy["superclasses"]) == 15
    assert len(c.hierarchy["carried"]) == 50 and c.hierarchy["proposed_right"] == []
    assert c.hierarchy["attribute_seen"] == c.hierarchy["attribute_multi_valued"] == 50
    assert c.relationships["counts"]["exact"] + c.relationships["counts"]["collapsed"] == 60
    # the expected differences are named, each with its reason
    titles = [title for title, _ in c.expected]
    assert any("0 of the 64 parent links" in t for t in titles)
    assert any("relationship ends are reported as `Any`" in t for t in titles)
    assert any("attributes are relationships in the ontology" in t for t in titles)
    assert any("attributes sit on edges" in t for t in titles)
    assert any("30 relationship names are spelled differently" in t for t in titles)


@needs_aws
def test_compare_WhenGivenTheOntology_ShouldSetEachEndAgainstDomainAndRange(analysis, mapping, stored, ontology):
    c = sc.compare(analysis, mapping, stored, ontology)
    assert c.ok
    rows = {row["property"]: {e["end"]: e for e in row["ends"]} for row in c.relationships["rows"]}
    # one class at each end, named by the analyzer, and exactly what the ontology declares
    assert rows["hasRole"]["from"] | {"x": 0} == {"end": "from", "reported": "IAMInstanceProfile",
                                                  "classes": ["IAMInstanceProfile"], "nearest": "IAMInstanceProfile",
                                                  "declared": ["IAMInstanceProfile"], "against": "same",
                                                  "kind": "exact", "x": 0}
    # two classes at an end: the analyzer says Any, the stored hierarchy says IAMEntity, as the ontology does
    assume = rows["canAssumeRole"]["from"]
    assert (assume["reported"], assume["classes"], assume["nearest"], assume["against"], assume["kind"]) == \
        ("Any", ["IAMRole", "IAMUser"], "IAMEntity", "same", "collapsed")
    # the data is narrower than the ontology allows
    access = rows["hasEffectiveAccess"]["from"]
    assert (access["nearest"], access["declared"], access["against"]) == ("IAMEntity", ["Principal"], "wider")
    assert rows["canRead"]["to"]["against"] == "not declared"
    counts = c.relationships["counts"]
    assert counts["collapsed"] == counts["same"] + counts["wider"] + counts["union"] + counts["not declared"]
    assert c.ontology["classes"] > 50 and c.ontology["classes_unused"] == c.ontology["classes"] - 65
    assert any("Datatypes are not inferred" in title for title, _ in c.expected)
    assert c.attributes["typed_in_ontology"] > 0


def test_compare_WhenTaxonomyDiscoveryInventsAbstractClasses_ShouldMatchThemByMembership(
        analysis, mapping, stored, plan):
    everything = list(plan.vertex_collections)
    conceptual = analysis["conceptualSchema"]
    conceptual["abstractClasses"] = [
        {"conceptualClass": "ClassByArn", "members": everything},
        {"conceptualClass": "ClassByAssumption", "members": ["IAMRole", "IAMUser"]},
        {"conceptualClass": "ClassByIsPubliclyAccessible", "members": ["EC2Instance", "LambdaFunction", "S3Bucket"]}]
    conceptual["subClassOfProposals"] = [{"subClass": cls, "superClass": "ClassByArn"} for cls in everything]
    conceptual["entities"].append({"name": "ClassByArn", "abstract": True, "properties": properties(["classes"])})
    c = sc.compare(analysis, mapping, stored)
    assert c.ok                                    # a made-up name is not a claim against the ontology
    assert c.hierarchy["attribute_seen"] == 50     # the abstract entity has no documents to count
    by_name = {d["name"]: d for d in c.hierarchy["discovered"]}
    assert by_name["ClassByArn"]["same_as"] == ["AWSResource"]
    assert by_name["ClassByAssumption"]["same_as"] == ["IAMEntity"]
    assert by_name["ClassByIsPubliclyAccessible"]["same_as"] == []
    detail = next(detail for title, detail in c.expected if "parent links" in title)
    assert "the same ones as AWSResource" in detail and "2 of the 15 superclasses, by membership" in detail


# ---- each thing that can go wrong is named ---------------------------------------

def test_compare_WhenAClassHasNoEntityOrAnEntityHasNoClass_ShouldReportBoth(analysis, mapping, stored):
    spec = analysis["physicalMapping"]["entities"].pop("S3Bucket")
    analysis["physicalMapping"]["entities"]["Bucket"] = {**spec, "collectionName": "bucket"}
    c = sc.compare(analysis, mapping, stored)
    assert "class S3Bucket: the analyzer reports no entity for it" in c.unexpected
    assert "entity Bucket (collection bucket) is not a class of the mapping" in c.unexpected
    assert not c.ok


def test_compare_WhenAnEntityIsNamedDifferentlyFromItsClass_ShouldReport(analysis, mapping, stored):
    entities = analysis["physicalMapping"]["entities"]
    entities["Elbv2LoadBalancer"] = entities.pop("ELBv2LoadBalancer")
    c = sc.compare(analysis, mapping, stored)
    assert "class ELBv2LoadBalancer: the analyzer names its entity Elbv2LoadBalancer" in c.unexpected


def test_compare_WhenVerticesCarryTheWrongClassList_ShouldReport(analysis, mapping, stored):
    stored["S3Bucket"] = [["S3Bucket", "AWSResource"]]                       # a level missing
    stored["IAMRole"] = [stored["IAMRole"][0], ["IAMRole"]]                  # two different lists in one collection
    del stored["KMSKey"]                                                     # none at all
    c = sc.compare(analysis, mapping, stored)
    assert len(c.hierarchy["carried"]) == 47 and set(c.hierarchy["wrong"]) == {"S3Bucket", "IAMRole", "KMSKey"}
    assert any(item.startswith("class S3Bucket: vertices carry classes = [['S3Bucket', 'AWSResource']]")
               for item in c.unexpected)
    assert any(item.startswith("class KMSKey: vertices carry classes = []") for item in c.unexpected)


def test_compare_WhenTheAnalyzerRecoversOrInventsParentLinks_ShouldTellThemApart(analysis, mapping, stored):
    analysis["conceptualSchema"]["subClassOfProposals"] = [
        {"subClass": "S3Bucket", "superClass": "StorageResource"},      # in the ontology
        {"subClass": "S3Bucket", "superClass": "ComputeResource"}]      # between two real classes, and wrong
    c = sc.compare(analysis, mapping, stored)
    assert c.hierarchy["proposed_right"] == [("S3Bucket", "StorageResource")]
    assert c.hierarchy["proposed_wrong"] == [("S3Bucket", "ComputeResource")]
    assert c.unexpected == ["the analyzer proposes S3Bucket as a subclass of ComputeResource, "
                            "which the ontology does not state"]
    assert any("recovers 1 of the 64 parent links" in title for title, _ in c.expected)


def test_compare_WhenARelationshipIsMissingExtraOrMisreported_ShouldReport(analysis, mapping, stored):
    physical = analysis["physicalMapping"]["relationships"]
    del physical["HASROLE"]
    physical["LIKES"] = {"style": "DEDICATED_COLLECTION", "edgeCollectionName": "likes"}
    relationship(analysis, "HASINSTANCEPROFILE")["fromEntity"] = "IAMRole"     # the data has EC2Instance
    relationship(analysis, "CANASSUMEROLE")["fromEntity"] = "IAMRole"          # the data has two classes
    c = sc.compare(analysis, mapping, stored)
    assert "property hasRole: the analyzer reports no relationship for it" in c.unexpected
    assert "relationship LIKES (collection likes) is not a property of the mapping" in c.unexpected
    assert "property hasInstanceProfile: the analyzer names the from end 'IAMRole'; the data has EC2Instance" \
        in c.unexpected
    assert "property canAssumeRole: the analyzer names the from end 'IAMRole'; the data has IAMRole, IAMUser" \
        in c.unexpected


def test_compare_WhenAnAttributeIsUnknownOrNowhereToBeFound_ShouldReport(analysis, mapping, stored):
    entity(analysis, "S3Bucket")["properties"].append({"name": "owner", "type": "string"})   # dropped by the mapping
    entity(analysis, "EBSVolume")["properties"] = properties(VERTEX_ATTRIBUTES)              # encrypted gone everywhere
    relationship(analysis, "HASROLE")["properties"].append({"name": "weight", "type": "string"})
    c = sc.compare(analysis, mapping, stored)
    assert "class S3Bucket: attribute owner has no row in the mapping" in c.unexpected
    assert "attribute encrypted: the analyzer reports it on no class" in c.unexpected
    assert "edge attribute weight has no row in the mapping" in c.unexpected


def test_compare_WhenAnAttributeSitsOnSomeOfItsClassesOnly_ShouldNotComplain(analysis, mapping, stored):
    """The mapping lists where an attribute may sit; the synthetic data fills it on some of those classes."""
    assert "encrypted" not in {p["name"] for p in entity(analysis, "EBSSnapshot")["properties"]}
    assert sc.compare(analysis, mapping, stored).ok


@needs_aws
def test_compare_WhenAnEndFallsOutsideTheDeclaredRange_ShouldReport(analysis, stored, ontology, mapping):
    draft = copy.deepcopy(mapping)
    row = next(r for r in draft.relationships if r["property"] == "aws:hasRole")
    row["object_class"] = "aws:S3Bucket"                                   # hasRole's range is IAMRole
    relationship(analysis, "HASROLE")["toEntity"] = "S3Bucket"
    c = sc.compare(analysis, draft, stored, ontology)
    assert "property hasRole: S3Bucket at the to end is outside what the ontology declares (IAMRole)" in c.unexpected


# ---- helpers ---------------------------------------------------------------------

def test_nearest_common_class_ShouldBeTheMostSpecificSharedAncestor():
    chains = {"A": ["A", "P", "R"], "B": ["B", "P", "R"], "C": ["C", "Q", "R"], "D": ["D"]}
    assert sc.nearest_common_class(["A"], chains) == "A"
    assert sc.nearest_common_class(["A", "B"], chains) == "P"
    assert sc.nearest_common_class(["A", "B", "C"], chains) == "R"
    assert sc.nearest_common_class(["A", "D"], chains) is None
    assert sc.nearest_common_class([], chains) is None


# ---- the report ------------------------------------------------------------------

def test_render_ShouldStateTheVerdictTheNumbersAndEveryExpectedDifference(analysis, mapping, stored):
    c = sc.compare(analysis, mapping, stored, analyzer="9.9.9")
    report = sc.render(c, "IAM_AWS", "IAM_AWS", "2026-12-20")
    assert report.startswith("# Schema analysis of IAM_AWS compared with the AWS ontology\n")
    assert "arango-schema-analyzer 9.9.9" in report and "Generated 2026-12-20" in report
    assert "The database and the ontology agree. Every difference below is expected." in report
    assert "| Classes with data | 50 | 50 entities | 50 match by name |" in report
    assert "| Parent links | 64 (15 superclasses, up to 5 levels) | 0 proposed | stored on 50 of 50 classes; " \
           "0 recovered |" in report
    assert "| `canAssumeRole` | Any → IAMRole | IAMEntity (2 classes) → IAMRole | not compared → not compared |" \
        in report
    for number, (title, _) in enumerate(c.expected, 1):
        assert f"{number}. **{title}.**" in report
    assert report.rstrip().endswith("## Unexpected differences\n\nNone.")


def test_render_WhenSomethingIsUnexpected_ShouldSayHowManyAndListThem(analysis, mapping, stored):
    del analysis["physicalMapping"]["entities"]["KMSKey"]
    c = sc.compare(analysis, mapping, stored)
    report = sc.render(c, "db", "g", "2026-12-20")
    assert c.unexpected == ["class KMSKey: the analyzer reports no entity for it"]
    assert "**1 unexpected difference(s).**" in report
    assert "- class KMSKey: the analyzer reports no entity for it" in report
    assert "None." not in report


# ---- command line ----------------------------------------------------------------

def test_analyzer_version_WhenImportedFromASourceCheckout_ShouldReadItsPyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "arangodb-schema-analyzer"\nversion = "1.2.3"\n')
    (tmp_path / "schema_analyzer").mkdir()
    assert cli.analyzer_version(tmp_path / "schema_analyzer") == "1.2.3 (source checkout)"


def test_analyzer_version_WhenInstalledOrBesideAnotherProject_ShouldUseThePackageMetadata(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "something-else"\nversion = "7.0"\n')
    monkeypatch.setattr(cli.importlib.metadata, "version", lambda name: "0.17.0")
    assert cli.analyzer_version(tmp_path / "schema_analyzer") == "0.17.0"

    def missing(name):
        raise cli.importlib.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(cli.importlib.metadata, "version", missing)
    assert cli.analyzer_version(tmp_path / "site-packages" / "schema_analyzer") == "unknown"
