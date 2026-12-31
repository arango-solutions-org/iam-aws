"""Canvas-action shape: the Visualizer draws paths and edges, not projections."""

import pytest

import _aws_mapping as am
import install_visualizer
import teardown_visualizer
from _common import SUITES
from generate_aws_graph import MappingError, Plan
from test_aws_mapping import merge_inline_policies


def test_canvas_actions_ShouldReturnPathsOrEdges():
    actions = {a["name"]: a["queryText"] for a in install_visualizer.build_actions("WITH aws_iam_role")}
    assert set(actions) == {
        "Blast radius: reachable EC2s",
        "Who can access this?",
        "Privilege escalation to admin",
        "Expand all relationships (1 hop)",
    }
    for name, query in actions.items():
        assert "{vertices" not in query, name
        assert "RETURN v" not in query, name
        assert query.rstrip().endswith("RETURN DISTINCT edge") or query.rstrip().endswith("RETURN p"), name


# --- the AWS-ontology suite (--suite aws) ---------------------------------------------

def test_canvas_actions_WhenSuiteIsAws_ShouldBeTheSameFourActionsInTheSameShapes():
    pg = {a["name"]: a for a in install_visualizer.build_actions("WITH aws_iam_role")}
    aws = {a["name"]: a for a in install_visualizer.build_actions("WITH IAMRole", "aws")}
    assert set(aws) == set(pg)
    for name, action in aws.items():
        query = action["queryText"]
        assert query.startswith("WITH IAMRole\nFOR node IN @nodes"), name
        assert "{vertices" not in query and "RETURN v" not in query, name
        # same final statement, same cap as the IAM_DEMO action
        assert query.splitlines()[-1] == pg[name]["queryText"].splitlines()[-1], name
        assert [line.strip() for line in query.splitlines() if "LIMIT" in line] == \
            [line.strip() for line in pg[name]["queryText"].splitlines() if "LIMIT" in line], name
    assert 'GRAPH "IAM_AWS"' in aws["Expand all relationships (1 hop)"]["queryText"]


@pytest.mark.parametrize("suite", sorted(SUITES))
def test_teardown_ShouldRemoveExactlyTheActionKeysTheInstallerCreates(suite):
    graph = SUITES[suite].graph
    installed = [install_visualizer.action_key(graph, a["name"])
                 for a in install_visualizer.build_actions("WITH x", suite)]
    assert sorted(installed) == sorted(teardown_visualizer.SUITE_ACTION_KEYS[suite])
    assert all(key.startswith("iam_") for key in installed)
    other = "aws" if suite == "pg" else "pg"
    assert not set(installed) & set(teardown_visualizer.SUITE_ACTION_KEYS[other])


def test_mapped_style_ShouldGiveEveryClassAndPropertyTheLookOfItsSource():
    mapping = am.load()
    plan = Plan(mapping)
    style = install_visualizer.mapped_style(mapping)
    assert set(style.domain) == set(style.icon) == set(plan.vertex_collections)
    assert set(style.edge_color) == set(plan.edge_defs)
    # a class looks like its source collection, a property like its source edge
    assert style.domain["IAMRole"] == install_visualizer.DOMAIN["aws_iam_role"] == "identity"
    assert style.icon["KMSKey"] == install_visualizer.ICON["aws_kms"]
    assert style.icon["RoleInlinePolicy"] == install_visualizer.ICON["aws_iam_role_inline_policy"]
    assert style.edge_color["hasRole"] == install_visualizer.EDGE_COLOR["ACTS_AS"]
    assert style.edge_color["encryptedWith"] == install_visualizer.EDGE_COLOR["SEALS"]
    assert style.thick_edges == {"canAssumeRole", "hasEffectiveAccess"}
    # attribute names are the mapped ones
    assert style.label_attribute == "resourceName"
    assert style.hover_attributes == ("resourceName", "arn", "region")


def test_mapped_style_WhenTwoSourcesOfAPropertyDisagree_ShouldRaise(monkeypatch):
    # attachedTo comes from both LINKED_TO and BOUND_TO; give them different colours
    monkeypatch.setitem(install_visualizer.EDGE_COLOR, "BOUND_TO", "#123456")
    with pytest.raises(MappingError, match="property attachedTo would get two different styles"):
        install_visualizer.mapped_style()


def test_mapped_style_WhenTwoSourcesOfAClassDisagree_ShouldRaise(monkeypatch):
    # no committed class is merged, so merge the three inline-policy collections here
    mapping = am.load()
    merge_inline_policies(mapping)
    assert install_visualizer.mapped_style(mapping).icon["InlinePolicy"] == "file-lines"
    monkeypatch.setitem(install_visualizer.ICON, "aws_iam_user_inline_policy", "star")
    with pytest.raises(MappingError, match="class InlinePolicy would get two different styles"):
        install_visualizer.mapped_style(mapping)


def test_build_theme_WhenSuiteIsAws_ShouldStyleTheMappedCollectionsWithMappedAttributes():
    plan = Plan(am.load())
    theme = install_visualizer.build_theme(set(plan.vertex_collections), set(plan.edge_defs),
                                           install_visualizer.style_for("aws"), "IAM_AWS")
    pg = install_visualizer.build_theme({"aws_s3_bucket"}, {"MAY_ASSUME"})
    assert theme["graphId"] == "IAM_AWS" and pg["graphId"] == "IAM_DEMO"
    assert theme["name"] == pg["name"] and theme["isDefault"] is False
    assert len(theme["nodeConfigMap"]) == 50 and len(theme["edgeConfigMap"]) == 30
    bucket = theme["nodeConfigMap"]["S3Bucket"]
    assert bucket["background"] == pg["nodeConfigMap"]["aws_s3_bucket"]["background"]
    assert bucket["labelAttribute"] == "resourceName"
    assert bucket["hoverInfoAttributes"] == ["resourceName", "arn", "region"]
    assert theme["edgeConfigMap"]["canAssumeRole"] == pg["edgeConfigMap"]["MAY_ASSUME"]
    assert install_visualizer.style_for("pg") is install_visualizer.PG_STYLE
