# IAM Graph Demo on ArangoDB

[![CI](https://github.com/arango-solutions-org/iam-aws/actions/workflows/ci.yml/badge.svg)](https://github.com/arango-solutions-org/iam-aws/actions/workflows/ci.yml)

A cloud IAM (identity & access management) security-graph demo built on
ArangoDB's native property-graph model. It includes:

- 13 optimized security queries: blast radius, reachability, privilege
  escalation, and circular-trust detection
- a Graph Visualizer theme with saved queries and canvas actions
- an indexing evaluation
- a time-travel (valid-time) gap analysis with a sample migration
- an OWL ontology of the schema, uploaded back into ArangoDB via
  [ArangoRDF](https://github.com/arangoml/arangordf)

All data is **synthetic**: a deterministic generator builds the graph, and the
repo contains no customer data. See [Data](#data).

## Quick start

```bash
# 1. An ArangoDB 3.12 server (or use any existing deployment)
docker run -d --name iam-arangodb -p 8529:8529 -e ARANGO_ROOT_PASSWORD=changeme arangodb/arangodb:3.12

# 2. Python 3.10+ environment
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 3. Connection settings
cp .env.example .env          # set ARANGO_PASSWORD=changeme (and endpoint, if not local)

# 4. Build the graph and install the demo assets
python scripts/generate_synthetic_data.py
python scripts/save_queries.py
python scripts/install_visualizer.py
```

Then open the web UI at http://localhost:8529, select database `IAM`, and open
graph `IAM_DEMO` in the Graph Visualizer. Pick the **IAM Security** theme in the
Legend, use the **Queries** panel, and right-click a node for the canvas actions.

## Configuration

Settings are read from `.env` (gitignored, so credentials never get committed).
Any `ARANGO_*` / `SYNTHETIC_*` variable exported in your shell overrides it, for
example `ARANGO_DATABASE=scratch python scripts/...`.

| Variable | Default | Purpose |
|---|---|---|
| `ARANGO_ENDPOINT` | required | e.g. `http://localhost:8529`, or `https://<host>:8529` for managed deployments |
| `ARANGO_USER` / `ARANGO_PASSWORD` | `root` / empty | credentials |
| `ARANGO_DATABASE` | `IAM` | application database (the generator creates it if missing) |
| `ARANGO_ONTOLOGY_DATABASE` | `IAM_ONTOLOGY` | separate database for the uploaded ontology |
| `ARANGO_AWS_DATABASE` | `IAM_AWS` | separate database for the graph in AWS-ontology vocabulary |
| `SYNTHETIC_SEED` | `42` | generator seed (the same seed always gives byte-identical data) |
| `AWS_ONTOLOGY_TTL` | `../aws-ontology/ontology/aws.ttl` | AWS Resource Ontology checkout (ontology scripts only). Read from the shell environment, not from `.env` |

Every script supports `--help` and prints the endpoint and database it is about
to touch before doing anything.

## Data

The demo graph (`IAM_DEMO`: 50 vertex collections, 20 edge collections, 784
vertices and 579 edges) comes entirely from a deterministic synthetic-data
generator, along with the baseline indexes the original deployment had:

```bash
python scripts/generate_synthetic_data.py            # populate the DB in .env
python scripts/generate_synthetic_data.py --reset    # drop + regenerate
python scripts/teardown_synthetic_data.py            # drop the graph
```

Each of the 13 queries is guaranteed a correct-shape result by a planted
scenario. See [`docs/synthetic-data.md`](docs/synthetic-data.md).

The analyses in `docs/` were first done on a production-scale dataset of the
same shape that isn't distributed; its counts and timings are not published.
Everything structural (schema, query results, explain plans, index decisions)
reproduces on the synthetic graph, and CI checks it.

## Explore

### Query suite
13 cluster-safe AQL queries in [`queries/pg/`](queries/pg/): blast radius, reverse
blast radius, reachability, privilege escalation, circular trust, and more.
[`queries/pg/RESULTS.md`](queries/pg/RESULTS.md) lists each query's exact result on
the synthetic graph.

```bash
python scripts/save_queries.py       # persist the suite as Visualizer saved queries
python scripts/teardown_queries.py
```

### Graph Visualizer
A themed viewpoint (colors and icons per resource type), 13 saved queries, and 4
right-click canvas actions (blast radius, reverse access, privilege escalation,
expand-all).

```bash
python scripts/install_visualizer.py
python scripts/teardown_visualizer.py
```

Details: [`docs/visualizer.md`](docs/visualizer.md).

### Indexing
An evaluation of vertex-centric indexes on the graph's high-degree edge
collections, plus one persistent index added where an explain plan showed an
avoidable full scan.

```bash
python scripts/eval_indexes.py > index-eval.json   # read-only: explain-plan evidence
python scripts/install_indexes.py
python scripts/teardown_indexes.py
```

Details: [`docs/indexing-evaluation.md`](docs/indexing-evaluation.md).

### Time travel
A gap analysis against ArangoDB's valid-time blueprint, plus a runnable
point-in-time demo on a sample subgraph (an `mdi` index over `valid_from`/
`valid_until`).

```bash
python scripts/tt_sample_migrate.py
python scripts/teardown_tt_sample.py
```

Details: [`docs/time-travel-analysis.md`](docs/time-travel-analysis.md).

### Schema notes
Data-model findings: the load-bearing edge `kind` denormalization, edge
definitions that allow 436 from→to combinations where the data uses 171, the
missing edge creation time, and unused attributes.

Details: [`docs/schema-analysis.md`](docs/schema-analysis.md).

### Ontology
An OWL ontology of the schema with 50 classes, 20 object properties (with the
171 from→to pairs they really connect), sampled
datatype properties, and a class hierarchy aligned to a public
[AWS resource ontology](https://github.com/arango-solutions-org/aws-ontology). It's
uploaded into its own database via ArangoRDF's PGT transform.

```bash
pip install -r requirements-optional.txt   # optional: arango-schema-analyzer inventory
python scripts/build_ontology.py           # regenerate ontology/iam-ontology.owl
python scripts/upload_ontology_pgt.py      # upload to the IAM_ONTOLOGY database
python scripts/install_ontology_theme.py   # optional: Visualizer theme for the ontology graph
python scripts/install_ontology_queries.py
python scripts/teardown_ontology_pgt.py
```

A draft mapping of this schema onto the AWS resource ontology itself, with the
missing terms in a separate extension ontology that imports it, is in
`ontology/aws-mapping/` (`python scripts/build_aws_extension.py` checks it).
`python scripts/generate_aws_graph.py` builds the same synthetic data in that
vocabulary, as graph `IAM_AWS` in its own database (`teardown_aws_graph.py`
removes it). The 13 queries are ported to it in [`queries/aws/`](queries/aws/)
and return the same rows (`python scripts/eval_indexes.py --suite aws` runs them).
`save_queries.py` and `install_visualizer.py` take `--suite aws` to install the
saved queries, theme and canvas actions for that graph. Every vertex carries its
class and that class's ancestors (`classes`), and
`python scripts/compare_schema_analysis.py` checks what a schema analyzer reads
back from the database against the ontology
([`docs/aws-schema-comparison.md`](docs/aws-schema-comparison.md)).
Details: [`docs/aws-ontology-mapping.md`](docs/aws-ontology-mapping.md).

`build_ontology.py` still works without the optional extras (it prints a warning
and falls back): without the analyzer it reads the live edge definitions, and
without a checkout of the AWS ontology (`AWS_ONTOLOGY_TTL`) it builds a flat
ontology. Run against the synthetic graph, it samples fewer datatype properties
than the committed file, which was sampled from the original dataset; pass
`--out` to write somewhere else. Details: [`docs/ontology.md`](docs/ontology.md).

The ontology files and mapping were built and tested against the AWS ontology
at commit `7d67a17` (2026-12-25). Use `f430039` or later: that commit adds the
`Principal` class, and the mapping checks fail against anything older, including
the `v0.6.0` tag.

## Tests

```bash
pip install -r requirements-dev.txt
ruff check scripts tests
pytest -m "not e2e"     # unit + repo-hygiene tests, no database needed

# End-to-end: generate, query, install everything, tear everything down.
# Runs in two throwaway databases that are always dropped afterwards.
ARANGO_E2E=1 ARANGO_ENDPOINT=http://localhost:8529 ARANGO_PASSWORD=changeme pytest -m e2e
```

CI runs both on every push against an ArangoDB 3.12 service container.

## Documentation index

| Doc | Covers |
|---|---|
| [`docs/synthetic-data.md`](docs/synthetic-data.md) | The data generator: design, guarantees, verification |
| [`queries/pg/RESULTS.md`](queries/pg/RESULTS.md) | Query results on the synthetic graph |
| [`queries/aws/RESULTS.md`](queries/aws/RESULTS.md) | The same queries in the AWS-ontology vocabulary, and what changed |
| [`docs/aws-ontology-mapping.md`](docs/aws-ontology-mapping.md) | The graph in AWS-ontology vocabulary: mapping tables, generator, queries, comparison |
| [`docs/aws-schema-comparison.md`](docs/aws-schema-comparison.md) | Generated: a schema analysis of `IAM_AWS` against the ontology |
| [`docs/visualizer.md`](docs/visualizer.md) | Theme, saved queries, canvas actions |
| [`docs/indexing-evaluation.md`](docs/indexing-evaluation.md) | Index evaluation and evidence |
| [`docs/time-travel-analysis.md`](docs/time-travel-analysis.md) | Valid-time gap analysis and sample migration |
| [`docs/schema-analysis.md`](docs/schema-analysis.md) | Schema notes and recommendations |
| [`docs/ontology.md`](docs/ontology.md) | Ontology generation and PGT upload |

Comments use requirement tags (`FR-n`, `NFR-n`) from the project's internal
requirements list. They're kept for traceability.

## Project structure

```
queries/pg/       13 AQL queries + results
queries/aws/      the same 13 queries for the IAM_AWS graph (AWS-ontology vocabulary)
ontology/         generated OWL ontology; aws-mapping/ maps the schema onto the
                  AWS resource ontology, iam-aws-extension.ttl adds what it lacks
scripts/          one script per capability, each mutation paired with a teardown;
                  shared helpers in _common.py / _visualizer.py, the schema's
                  from→to pairs in _schema.py; unit tests alongside
tests/            repo-hygiene and CLI tests; tests/e2e/ end-to-end roundtrip
docs/             one doc per capability
```

## Optional: MCP integration

If you use an MCP-capable AI assistant (e.g. Claude Code, Cursor) with an
ArangoDB MCP server, copy `.mcp.json.example` to `.mcp.json` and fill in the two
paths (this repo, and your MCP server's directory).

## License

MIT — see [`LICENSE`](LICENSE).
