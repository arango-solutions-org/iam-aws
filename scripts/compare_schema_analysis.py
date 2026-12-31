#!/usr/bin/env python3
"""Compare what arango-schema-analyzer reads from IAM_AWS with the ontology it was built from.

Runs the analyzer against the graph in AWS-ontology vocabulary
(scripts/generate_aws_graph.py) and checks its output against the mapping tables
and the ontology: classes, the class hierarchy, relationships with their domain
and range, and attributes. Each difference is reported as expected (with the
reason) or unexpected.

Read-only: it queries the database and writes only the report.

Needs the optional analyzer (pip install -r requirements-optional.txt) and a
checkout of the AWS Resource Ontology (AWS_ONTOLOGY_TTL, default
../aws-ontology/ontology/aws.ttl).

Usage:
  python scripts/compare_schema_analysis.py                    # report on stdout
  python scripts/compare_schema_analysis.py --out docs/aws-schema-comparison.md
  python scripts/compare_schema_analysis.py --discover-taxonomy

--discover-taxonomy also runs the analyzer's class-abstraction discovery, which
proposes superclasses from the attributes classes share. It needs an analyzer
that has the option and the conceptual-taxonomy package.

Exit status: 0 when every difference is an expected one, 1 otherwise.
Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD, ARANGO_AWS_DATABASE).
"""

import importlib.metadata
import inspect
import json
import re
import sys
from datetime import date
from pathlib import Path

from rdflib import Graph

from _aws_mapping import CLASSES_ATTRIBUTE, extension_graph, load, local, structural_problems
from _common import SUITES, connect, load_env, parser
from _schema_comparison import compare, render
from build_aws_extension import AWS_TTL

SUITE = SUITES["aws"]
SAMPLE_PER_COLLECTION = 20

DISTINCT_CLASS_LISTS = f"""FOR d IN @@collection
  COLLECT classes = d.{CLASSES_ATTRIBUTE}
  SORT classes
  RETURN classes"""


def analyzer_version(package_dir: Path) -> str:
    """The version of the analyzer that was imported from `package_dir`.

    An installed package answers through its metadata. A source checkout put on
    PYTHONPATH does not (the metadata, if any, belongs to some other installed
    copy), so its pyproject.toml is read instead and the version marked as such.
    """
    pyproject = package_dir.parent / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text()
        version = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
        if version and re.search(r'^name\s*=\s*"arangodb-schema-analyzer"', text, re.M):
            return f"{version.group(1)} (source checkout)"
    try:
        return importlib.metadata.version("arangodb-schema-analyzer")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def analyze(db, graph: str, discover_taxonomy: bool = False) -> tuple:
    """(analysis as a plain dict, analyzer version). Exits with a readable message if it is not installed."""
    try:
        import schema_analyzer
        from schema_analyzer import AgenticSchemaAnalyzer
        from schema_analyzer.utils import normalize_analysis_dict
    except ImportError as exc:
        raise SystemExit("arango-schema-analyzer is not installed "
                         "(pip install -r requirements-optional.txt)") from exc
    # One entity per collection and no language model: deterministic, and the right
    # reading of a graph whose collections are its classes (docs/ontology.md).
    options = {}
    if discover_taxonomy:
        if "discover_taxonomy" not in inspect.signature(AgenticSchemaAnalyzer).parameters:
            raise SystemExit("--discover-taxonomy: this version of arango-schema-analyzer has no "
                             "taxonomy discovery")
        try:
            import conceptual_taxonomy  # noqa: F401  (the analyzer skips discovery silently without it)
        except ImportError as exc:
            raise SystemExit("--discover-taxonomy: the conceptual-taxonomy package is not installed") from exc
        options["discover_taxonomy"] = True
    result = AgenticSchemaAnalyzer(llm_provider=None, **options).analyze_physical_schema(
        db, timeout_ms=300000, sample_limit_per_collection=SAMPLE_PER_COLLECTION,
        graph_scope=graph, entity_strategy="collection")
    return normalize_analysis_dict(result), analyzer_version(Path(schema_analyzer.__file__).parent)


def stored_class_lists(db, collections: list) -> dict:
    """vertex collection -> the distinct `classes` lists its documents carry (one, if the data is right)."""
    return {name: list(db.aql.execute(DISTINCT_CLASS_LISTS, bind_vars={"@collection": name}))
            for name in collections if db.has_collection(name)}


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--out", type=Path, metavar="PATH",
                    help="write the report here instead of printing it")
    ap.add_argument("--analysis-json", type=Path, metavar="PATH",
                    help="also save the analyzer's raw output")
    ap.add_argument("--discover-taxonomy", action="store_true",
                    help="also run the analyzer's class-abstraction discovery (see above)")
    args = ap.parse_args()

    mapping = load()
    problems = structural_problems(mapping)
    if problems:
        raise SystemExit("the mapping tables are inconsistent:\n  " + "\n  ".join(problems))
    if not AWS_TTL.is_file():
        raise SystemExit(f"{AWS_TTL} not found: the comparison needs the AWS Resource Ontology. "
                         f"Check it out there or set AWS_ONTOLOGY_TTL.")
    ontology = Graph()
    ontology.parse(str(AWS_TTL))
    ontology += extension_graph(mapping)

    env = load_env()
    database = SUITE.database(env)
    db = connect(env, database)
    if not db.has_graph(SUITE.graph):
        raise SystemExit(f"graph {SUITE.graph} not found in {database}; "
                         f"run scripts/generate_aws_graph.py first")
    analysis, version = analyze(db, SUITE.graph, args.discover_taxonomy)
    if args.discover_taxonomy:
        version += ", taxonomy discovery on"
    if args.analysis_json:
        args.analysis_json.write_text(json.dumps(analysis, indent=1, default=str) + "\n")
    stored = stored_class_lists(db, sorted({local(row["class"]) for row in mapping.classes}))

    comparison = compare(analysis, mapping, stored, ontology, analyzer=version)
    report = render(comparison, database, SUITE.graph, date.today().isoformat())
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report)
        print(f"wrote {args.out}")
    else:
        sys.stdout.write(report)
    print(f"{len(comparison.expected)} expected difference(s), {len(comparison.unexpected)} unexpected",
          file=sys.stderr)
    for item in comparison.unexpected:
        print(f"  unexpected: {item}", file=sys.stderr)
    return 0 if comparison.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
