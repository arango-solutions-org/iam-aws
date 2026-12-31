"""Unit tests for save_queries.parse_query_file over the real query suite (no database)."""

from pathlib import Path

import pytest

import save_queries

QUERY_FILES = sorted((Path(__file__).resolve().parent.parent / "queries" / "pg").glob("q*.aql"))
AWS = save_queries.SUITES["aws"]
AWS_QUERY_FILES = sorted(AWS.query_dir.glob("q*.aql"))


def test_query_suite_ShouldHaveThirteenFiles():
    assert len(QUERY_FILES) == 13


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_parse_query_file_ShouldProduceNamedVisualizerDocWithoutComments(path):
    doc = save_queries.parse_query_file(path)
    num = int(path.name[1:3])
    assert doc["_key"] == f"iam_q{num:02d}"
    assert doc["name"].startswith(f"IAM — Q{num:02d} ")
    assert doc["graphId"] == save_queries.GRAPH_ID
    assert "//" not in doc["queryText"]
    assert "Port:" not in doc["description"]
    assert doc["queryText"].strip()


@pytest.mark.parametrize("path", QUERY_FILES, ids=lambda p: p.name)
def test_query_headers_ShouldNotCarryThirdPartyBenchmarkProvenance(path):
    """Regression: headers once quoted a third-party benchmark's timings per query."""
    header = "\n".join(line for line in path.read_text().splitlines() if line.startswith("//"))
    for marker in ("Source:", "workbook", "LPG"):
        assert marker not in header, f"{path.name}: {marker!r} in header"


# --- the AWS-ontology suite (--suite aws) ---------------------------------------------

@pytest.mark.parametrize("path", AWS_QUERY_FILES, ids=lambda p: p.name)
def test_parse_query_file_WhenSuiteIsAws_ShouldMirrorTheSourceSuitesDocument(path):
    """Same name, description source and bind variables as the IAM_DEMO copy; own key and graph."""
    doc = save_queries.parse_query_file(path, AWS)
    source = save_queries.parse_query_file(save_queries.QUERY_DIR / path.name)
    num = int(path.name[1:3])
    assert doc["_key"] == f"iam_aws_q{num:02d}" != source["_key"]
    assert doc["graphId"] == "IAM_AWS"
    assert doc["name"].startswith(f"IAM — Q{num:02d} ")
    assert doc["bindVariables"] == source["bindVariables"]
    assert "//" not in doc["queryText"] and doc["queryText"].strip()
    assert "From queries/" not in doc["description"]
    # every literal the source copy turned into a bind variable is one here too
    for var in doc["bindVariables"]:
        assert f"@{var}" in doc["queryText"], var
    # a canvas-sized copy: every cap the source copy has is here as well
    assert ("LIMIT 250" in doc["queryText"]) == ("LIMIT 250" in source["queryText"])


def test_panel_copies_ShouldTransformTheSameQueriesInBothSuites():
    """A query that needs a canvas-renderable copy in one vocabulary needs it in the other."""
    def transformed(overrides, replacements):
        return set(overrides) | set(replacements)
    pg_overrides, _, pg_replacements = save_queries.PANEL_COPY["pg"]
    aws_overrides, _, aws_replacements = save_queries.PANEL_COPY["aws"]
    assert transformed(aws_overrides, aws_replacements) == transformed(pg_overrides, pg_replacements)
    for name in transformed(aws_overrides, aws_replacements):
        text = save_queries.parse_query_file(AWS.query_dir / name, AWS)["queryText"]
        assert "{vertices" not in text, name          # not a shape the canvas draws


def test_parse_query_file_WhenAReplacementAnchorIsMissing_ShouldRaise(tmp_path):
    stale = tmp_path / "q09_all_principals_to_s3.aql"
    stale.write_text("// Q9 - changed query\nFOR b IN S3Bucket RETURN b\n")
    with pytest.raises(ValueError, match="VISUAL_REPLACEMENTS anchor"):
        save_queries.parse_query_file(stale, AWS)
