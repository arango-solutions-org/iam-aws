"""Shared configuration, connection, and CLI helpers for the iam demo scripts.

Settings are read from the repo's `.env` file and then overridden by any
`ARANGO_*` / `SYNTHETIC_*` variables in the process environment, so CI jobs and
one-off runs (`ARANGO_DATABASE=scratch python scripts/...`) need no `.env` edit.
"""

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from arango import ArangoClient
from arango.database import StandardDatabase

REPO = Path(__file__).resolve().parent.parent
ENV_FILE = REPO / ".env"
ENV_PREFIXES = ("ARANGO_", "SYNTHETIC_")
DEFAULT_DATABASE = "IAM"
DEFAULT_ONTOLOGY_DATABASE = "IAM_ONTOLOGY"
DEFAULT_AWS_DATABASE = "IAM_AWS"
DEFAULT_USER = "root"


class ConfigError(SystemExit):
    """Missing or invalid connection configuration (exits with a readable message)."""


def parse_env_file(path: Path) -> dict:
    """Parse KEY=VALUE lines; ignores blanks, comments, and an `export ` prefix."""
    env = {}
    if not path.exists():
        return env
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key.strip()] = value
    return env


def load_env(env_file: Path = ENV_FILE, environ: dict | None = None) -> dict:
    """`.env` values, overridden by matching process-environment variables."""
    environ = os.environ if environ is None else environ
    env = parse_env_file(env_file)
    env.update({k: v for k, v in environ.items() if k.startswith(ENV_PREFIXES)})
    if not env.get("ARANGO_ENDPOINT"):
        raise ConfigError(
            "ARANGO_ENDPOINT is not set. Copy .env.example to .env and fill in your "
            "ArangoDB connection details, or export ARANGO_ENDPOINT/ARANGO_PASSWORD.")
    return env


def database_name(env: dict) -> str:
    return env.get("ARANGO_DATABASE") or DEFAULT_DATABASE


def ontology_database_name(env: dict) -> str:
    """Dedicated database for the PGT-uploaded ontology (kept apart from the app data)."""
    return env.get("ARANGO_ONTOLOGY_DATABASE") or DEFAULT_ONTOLOGY_DATABASE


def aws_database_name(env: dict) -> str:
    """Database for the graph in AWS Resource Ontology vocabulary (scripts/generate_aws_graph.py)."""
    return env.get("ARANGO_AWS_DATABASE") or DEFAULT_AWS_DATABASE


@dataclass(frozen=True)
class Suite:
    """One graph with its query suite and Visualizer assets.

    `pg` is the application graph in the source vocabulary; `aws` is the same
    data in AWS Resource Ontology vocabulary (scripts/generate_aws_graph.py).
    Scripts that serve both take `--suite`.
    """
    name: str
    graph: str
    query_dir: Path
    database: Callable[[dict], str]
    key_prefix: str   # namespaces the Visualizer documents this project installs (NFR-6)


SUITES = {
    "pg": Suite("pg", "IAM_DEMO", REPO / "queries" / "pg", database_name, "iam"),
    "aws": Suite("aws", "IAM_AWS", REPO / "queries" / "aws", aws_database_name, "iam_aws"),
}


def suite_argument(ap: argparse.ArgumentParser) -> None:
    """Add `--suite pg|aws` (default pg, the application graph)."""
    ap.add_argument("--suite", choices=sorted(SUITES), default="pg",
                    help="pg: graph IAM_DEMO in ARANGO_DATABASE (default); "
                         "aws: graph IAM_AWS in ARANGO_AWS_DATABASE, the AWS-ontology vocabulary")


def connect(env: dict, db_name: str | None = None) -> StandardDatabase:
    """Open `db_name` (default: ARANGO_DATABASE) and announce the target on stderr.

    Every script that mutates a database goes through here, so the endpoint and
    database it is about to touch are always printed before anything happens.
    """
    name = db_name or database_name(env)
    print(f"[iam] {env['ARANGO_ENDPOINT']} / {name}", file=sys.stderr)
    client = ArangoClient(hosts=env["ARANGO_ENDPOINT"])
    return client.db(name, username=env.get("ARANGO_USER") or DEFAULT_USER,
                     password=env.get("ARANGO_PASSWORD", ""))


def parser(doc: str | None) -> argparse.ArgumentParser:
    """Argument parser whose --help shows the calling script's module docstring.

    Every script parses arguments before connecting, so `--help` (or a typo'd
    flag) exits without touching the database.
    """
    return argparse.ArgumentParser(
        description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
