"""Everything written in AQL for graph IAM_AWS, checked against the mapping.

That is the 13 queries in queries/aws/, their Visualizer panel copies
(save_queries.py --suite aws) and the canvas actions (install_visualizer.py
--suite aws).

No database: these tests read the query text and the tables in ontology/aws-mapping/.
That each returns the same rows as its IAM_DEMO counterpart is checked end to
end in tests/e2e/test_aws_graph.py.
"""

import re
from pathlib import Path

import pytest

import _aws_mapping as am
import install_visualizer
import save_queries
from _common import SUITES
from _schema import EDGE_DEFS
from generate_aws_graph import Plan

REPO = Path(__file__).resolve().parent.parent
PG_DIR = REPO / "queries" / "pg"
AWS_DIR = REPO / "queries" / "aws"

# `IN <depth> <direction> <start> <edge collections>` up to the next AQL keyword.
TRAVERSAL = re.compile(
    r"\bIN\s+\d+(?:\.\.\d+)?\s+(INBOUND|OUTBOUND|ANY)\s+(.*?)"
    r"(?=\b(?:FILTER|PRUNE|OPTIONS|LIMIT|RETURN|COLLECT|FOR|LET|SORT)\b)", re.S)
DIRECTIONS = ("INBOUND", "OUTBOUND", "ANY")
# Names after a dot that are AQL path/document structure or a projection field, not a stored attribute.
STRUCTURAL = {"edges", "vertices", "_id", "_from", "_to", "account", "admin", "e"}


def code(text: str) -> str:
    """The query without its comments."""
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


EVERY_EDGE = "*"   # a traversal of the named graph: all of its edge collections


def traversals(text: str) -> list:
    """Every traversal in the query as a list of (direction, edge collection)."""
    found = []
    for default, body in TRAVERSAL.findall(code(text)):
        words = body.split()
        if words[0] == "K_PATHS":
            words = words[1:]
        words = words[1:]                      # the start vertex
        if words and words[0] == "TO":
            words = words[2:]                  # K_PATHS target
        if words and words[0] == "GRAPH":
            found.append([(default, EVERY_EDGE)])
            continue
        steps = []
        for item in " ".join(words).split(","):
            parts = item.split()
            if len(parts) == 2 and parts[0] in DIRECTIONS:
                steps.append((parts[0], parts[1]))
            elif len(parts) == 1:
                steps.append((default, parts[0]))
            else:
                raise ValueError(f"cannot read the edge collection list at {item!r}")
        found.append(steps)
    return found


def with_clause(text: str) -> set:
    match = re.search(r"^WITH\s+(.*?)(?=^\s*(?:FOR|LET)\b)", code(text), re.S | re.M)
    return {name.strip() for name in match.group(1).split(",")} if match else set()


def reachable(text: str, edge_defs: dict) -> set:
    """Vertex collections the query's traversals can read a vertex from (cluster error 1521 if not declared)."""
    needed = set()
    for steps in traversals(text):
        for direction, coll in steps:
            for sources, targets in edge_defs.values() if coll == EVERY_EDGE else [edge_defs[coll]]:
                if direction in ("INBOUND", "ANY"):
                    needed.update(sources)
                if direction in ("OUTBOUND", "ANY"):
                    needed.update(targets)
    return needed


@pytest.fixture(scope="module")
def mapping():
    return am.load()


@pytest.fixture(scope="module")
def plan(mapping):
    return Plan(mapping)


@pytest.fixture(scope="module")
def queries():
    return {path.name: path.read_text() for path in sorted(AWS_DIR.glob("q*.aql"))}


@pytest.fixture(scope="module")
def panel():
    """The Visualizer panel copy of each query, as save_queries.py --suite aws stores it."""
    return {f"panel:{path.name}": save_queries.parse_query_file(path, SUITES["aws"])["queryText"]
            for path in sorted(AWS_DIR.glob("q*.aql"))}


@pytest.fixture(scope="module")
def actions(plan):
    """The canvas actions, with the WITH clause install_visualizer.py builds from the live graph."""
    with_clause = "WITH " + ", ".join(plan.vertex_collections)
    return {f"action:{a['name']}": a["queryText"]
            for a in install_visualizer.build_actions(with_clause, "aws")}


@pytest.fixture(scope="module")
def all_aql(queries, panel, actions):
    return {**queries, **panel, **actions}


# --- the helpers above ---------------------------------------------------------------

def test_traversals_ShouldReadDefaultAndPerCollectionDirections():
    text = """FOR v, e, p IN 1..2 INBOUND role
                  a, b,
                  OUTBOUND c, ANY d
                FILTER v.x == 1 RETURN p"""
    assert traversals(text) == [[("INBOUND", "a"), ("INBOUND", "b"), ("OUTBOUND", "c"), ("ANY", "d")]]


def test_traversals_ShouldSkipTheKPathsEndpointsAndIgnoreComments():
    text = """FOR p IN 1..2 OUTBOUND K_PATHS r._id TO bucket._id a, b   // INBOUND zzz
                RETURN p
              FOR i IN 0..LENGTH(p.edges) - 1 RETURN i"""
    assert traversals(text) == [[("OUTBOUND", "a"), ("OUTBOUND", "b")]]


def test_traversals_WhenTheNamedGraphIsWalked_ShouldMeanEveryEdgeCollection():
    text = 'WITH X\nFOR v, e, p IN 1..1 ANY node GRAPH "G"\n  LIMIT 100\n  RETURN p'
    assert traversals(text) == [[("ANY", EVERY_EDGE)]]
    defs = {"a": (["S1"], ["T1"]), "b": (["S2"], ["T2"])}
    assert reachable(text, defs) == {"S1", "T1", "S2", "T2"}


def test_traversals_WhenTheCollectionListIsMalformed_ShouldRaise():
    with pytest.raises(ValueError, match="cannot read the edge collection list"):
        traversals("FOR v IN 1 OUTBOUND start a b c RETURN v")


def test_traversals_WhenThereIsNone_ShouldBeEmpty():
    assert traversals("FOR b IN S3Bucket RETURN b") == []
    assert with_clause("FOR b IN S3Bucket RETURN b") == set()


def test_reachable_ShouldFollowTheDirectionOfEachCollection():
    defs = {"a": (["S1"], ["T1"]), "b": (["S2"], ["T2"]), "c": (["S3"], ["T3"])}
    text = "WITH X\nFOR v IN 1 OUTBOUND s a, INBOUND b, ANY c RETURN v"
    assert reachable(text, defs) == {"T1", "S2", "S3", "T3"}
    assert with_clause(text) == {"X"}


# --- the suite -----------------------------------------------------------------------

def test_suite_ShouldHaveOneQueryPerSourceQuery(queries):
    assert sorted(queries) == sorted(p.name for p in PG_DIR.glob("q*.aql"))
    assert len(queries) == 13


def test_queries_ShouldNotUseTheSourceVocabulary(all_aql, mapping):
    renamed = {row["attribute"] for row in mapping.attributes if row["target_name"] != row["attribute"]}
    assert len(all_aql) == 13 + 13 + 4
    for name, text in all_aql.items():
        body = code(text)
        assert not re.search(r"\baws_[a-z0-9_]+\b", body), name
        for edge in EDGE_DEFS:
            assert not re.search(rf"\b{edge}\b", body), (name, edge)
        for attribute in renamed:
            assert not re.search(rf"\.{re.escape(attribute)}\b", body), (name, attribute)
        assert "IAM_DEMO" not in body, name


def test_queries_ShouldOnlyReadAttributesTheMappingStores(all_aql, mapping):
    stored = {row["target_name"] for row in mapping.attributes if row["target_name"]}
    for name, text in all_aql.items():
        read = set(re.findall(r"(?<=[\w\]])\.([A-Za-z_]\w*)", code(text))) - STRUCTURAL
        assert read <= stored, (name, sorted(read - stored))


def test_queries_ShouldOnlyNameCollectionsOfTheMappedGraph(all_aql, plan):
    for name, text in all_aql.items():
        body = code(text)
        for steps in traversals(body):
            assert {coll for _, coll in steps} <= set(plan.edge_defs) | {EVERY_EDGE}, name
        assert set(re.findall(r"GRAPH\s+[\"'](\w+)[\"']", body)) <= {"IAM_AWS"}, name
        own = {v for pair in re.findall(r"\bLET\s+(\w+)|\bINTO\s+(\w+)", body) for v in pair if v}
        for coll in re.findall(r"\bFOR\s+\w+\s+IN\s+([A-Za-z]\w*)\s*$", body, re.M):
            if coll not in own:   # e.g. q12 iterates its own COLLECT group
                assert coll in plan.vertex_collections or coll in plan.edge_defs, (name, coll)
        classes = re.findall(r"(?:sourceClass|destinationClass)\s*==\s*[\"'](\w+)[\"']", body)
        assert set(classes) <= set(plan.vertex_collections), name


def test_queries_ShouldDeclareExactlyTheCollectionsTheirTraversalsReach(queries, panel, plan):
    """Regression guard for cluster error 1521: WITH must cover every reachable vertex collection."""
    for name, text in {**queries, **panel}.items():
        declared = with_clause(text)
        assert declared == reachable(text, plan.edge_defs), name
        assert declared <= set(plan.vertex_collections), name


def test_canvas_actions_ShouldDeclareEveryCollectionOfTheGraph(actions, plan):
    """An action starts from whatever node is selected, so its WITH lists every vertex collection."""
    for name, text in actions.items():
        assert with_clause(text) == set(plan.vertex_collections), name
        assert reachable(text, plan.edge_defs) <= with_clause(text), name


def test_queries_ShouldKeepTheSeedLiteralsOfTheirSourceQuery(queries):
    """ARNs, the tenant and the tag value point at entities the generator plants (same data in both graphs)."""
    arn = re.compile(r"arn:aws:[^\"']+")
    for name, text in queries.items():
        source = code((PG_DIR / name).read_text())
        assert set(arn.findall(code(text))) == set(arn.findall(source)), name
        assert ("tenantId == 2" in text) == ("tenant_id == 2" in source), name


def properties_leading_into(mapping, target: str, steps: int) -> dict:
    """Properties that can lie on a path of `steps` source-graph edges INTO `target`.

    Returns property -> set of traversal directions in the mapped graph: an edge
    mapped `forward` is still followed INBOUND, one mapped `inverse` OUTBOUND.
    """
    rows = []
    for row in mapping.relationships:
        subject, obj = am.local(row["subject_class"]), am.local(row["object_class"])
        inverse = row["direction"] == "inverse"
        source, destination = (obj, subject) if inverse else (subject, obj)   # as the source edge ran
        rows.append((source, destination, am.local(row["property"]), "OUTBOUND" if inverse else "INBOUND"))
    found: dict = {}
    frontier = {target}
    for _ in range(steps):
        step = [r for r in rows if r[1] in frontier]
        for _, _, prop, direction in step:
            found.setdefault(prop, set()).add(direction)
        frontier = {r[0] for r in step}
    return found


def test_properties_leading_into_ShouldTurnInverseRowsRoundAndStopAtTheDepth():
    def row(subject, prop, obj, direction):
        return {"subject_class": f"aws:{subject}", "property": f"aws:{prop}",
                "object_class": f"aws:{obj}", "direction": direction}
    mapping = type("M", (), {"relationships": [
        row("A", "p", "T", "forward"),      # A -> T
        row("T", "q", "B", "inverse"),      # source edge ran B -> T
        row("C", "r", "A", "forward"),      # C -> A -> T
        row("D", "s", "C", "forward"),      # three steps away
        row("T", "t", "E", "forward"),      # leads out of T
    ]})()
    assert properties_leading_into(mapping, "T", 1) == {"p": {"INBOUND"}, "q": {"OUTBOUND"}}
    assert properties_leading_into(mapping, "T", 2) == {"p": {"INBOUND"}, "q": {"OUTBOUND"}, "r": {"INBOUND"}}
    assert properties_leading_into(mapping, "T", 0) == {}


def test_q09_ShouldFollowEachPropertyInTheDirectionItsSourceEdgeRan(queries, mapping):
    """q09's source follows every edge of the graph into the role, one or two steps.

    Ported, that is every property that can lie on such a path under the mapping,
    INBOUND where the edge kept its direction and OUTBOUND where it was turned
    round. If a property were ever needed both ways (as encryptedWith would be,
    were it within reach of a role) the query would need a per-edge check, so
    that case fails here instead of passing silently.
    """
    needed = properties_leading_into(mapping, "IAMRole", 2)
    both_ways = sorted(prop for prop, directions in needed.items() if len(directions) > 1)
    assert both_ways == [], f"q09 needs a per-edge direction check for {both_ways}"
    first_leg, second_leg = traversals(queries["q09_all_principals_to_s3.aql"])
    assert first_leg == [("INBOUND", "hasEffectiveAccess")]
    assert len(second_leg) == len(needed)
    assert {coll: {direction} for direction, coll in second_leg} == needed
    assert {coll for direction, coll in second_leg if direction == "OUTBOUND"} == \
        {"belongsToVPC", "hasNodeGroup", "hasPolicyAttachment"}


def test_queries_WhenAPropertyHasOneTargetClass_ShouldNotFilterOnIt(queries, plan):
    """The point of the port: where the property name says the class, the query does not repeat it."""
    single = {prop for prop, (_, targets) in plan.edge_defs.items() if len(targets) == 1}
    assert {"hasInstanceProfile", "hasRole", "hasExecutionRole", "canAssumeRole"} <= single
    for name in ("q04_public_ec2_admin_roles.aql", "q05_public_lambda_admin_roles.aql"):
        assert {coll for steps in traversals(queries[name]) for _, coll in steps} <= single
        assert "destinationClass" not in code(queries[name]), name


def synthetic_rows(results: Path) -> dict:
    """query file -> row count, from the first table of a RESULTS.md."""
    rows = {}
    for line in results.read_text().splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 3 and cells[1].endswith(".aql") and cells[1] not in rows:
            count = next(c for c in cells[2:] if c.replace(",", "").isdigit())
            rows[cells[1]] = int(count.replace(",", ""))
    return rows


def test_results_ShouldListTheSameSyntheticRowCountsAsTheSourceSuite(queries):
    """Both graphs hold the same data, so the two results pages must agree (the e2e test checks the rows)."""
    ported = synthetic_rows(AWS_DIR / "RESULTS.md")
    assert sorted(ported) == sorted(queries)
    assert ported == synthetic_rows(PG_DIR / "RESULTS.md")
