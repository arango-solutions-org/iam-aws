"""End-to-end: generate -> query -> install every asset -> tear everything down.

Opt-in (`ARANGO_E2E=1`) and isolated: connection settings come ONLY from the
process environment (never .env), and everything happens in two uniquely named
throwaway databases that are dropped afterwards, so it is safe to point at a
server that holds other data.

    ARANGO_E2E=1 ARANGO_ENDPOINT=http://localhost:8529 ARANGO_PASSWORD=... pytest -m e2e
"""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from arango import ArangoClient

from _schema import EDGE_DEFS
from install_ontology_queries import QUERIES as _ONTOLOGY_QUERIES

ONTOLOGY_QUERIES = {q["_key"]: q["queryText"] for q in _ONTOLOGY_QUERIES}
REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
QUERY_DIR = REPO / "queries" / "pg"

# Row counts for SYNTHETIC_SEED=42 (the generator is deterministic). Keep in sync
# with the "Synthetic rows" column of queries/pg/RESULTS.md.
EXPECTED_ROWS = {
    "q01": 8, "q02": 3, "q03": 1, "q04": 1, "q05": 1, "q06": 1, "q07": 1,
    "q08": 1, "q09": 91, "q10": 1, "q11": 1, "q12": 6, "q13": 1,
}

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(os.environ.get("ARANGO_E2E") != "1" or not os.environ.get("ARANGO_ENDPOINT"),
                       reason="set ARANGO_E2E=1 and ARANGO_ENDPOINT to run end-to-end tests"),
]


@pytest.fixture(scope="module")
def target():
    suffix = uuid.uuid4().hex[:8]
    env = {
        **os.environ,
        "ARANGO_USER": os.environ.get("ARANGO_USER") or "root",
        "ARANGO_PASSWORD": os.environ.get("ARANGO_PASSWORD", ""),
        "ARANGO_DATABASE": f"iam_e2e_{suffix}",
        "ARANGO_ONTOLOGY_DATABASE": f"iam_e2e_{suffix}_onto",
        "SYNTHETIC_SEED": "42",
    }
    client = ArangoClient(hosts=env["ARANGO_ENDPOINT"])
    sys_db = client.db("_system", username=env["ARANGO_USER"], password=env["ARANGO_PASSWORD"])
    try:
        yield env, client
    finally:
        for name in (env["ARANGO_DATABASE"], env["ARANGO_ONTOLOGY_DATABASE"]):
            if sys_db.has_database(name):
                sys_db.delete_database(name)


def run(env, script, *args) -> str:
    proc = subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=env, cwd=REPO,
                          capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, f"{script} {args} failed:\n{proc.stdout}\n{proc.stderr}"
    return proc.stdout


def query_body(path: Path) -> str:
    return "\n".join(line for line in path.read_text().splitlines() if not line.startswith("//"))


def test_full_roundtrip_WhenRunOnEmptyServer_ShouldInstallQueryAndLeaveNothingBehind(target, tmp_path):
    env, client = target
    creds = {"username": env["ARANGO_USER"], "password": env["ARANGO_PASSWORD"]}

    # --- data: generator creates the database and refuses to clobber on rerun
    run(env, "generate_synthetic_data.py")
    rerun = subprocess.run([sys.executable, str(SCRIPTS / "generate_synthetic_data.py")], env=env,
                           capture_output=True, text=True, timeout=600)
    assert rerun.returncode != 0 and "already exists" in rerun.stdout

    # --- every restored query returns its known, non-empty result
    db = client.db(env["ARANGO_DATABASE"], **creds)
    rows = {p.name[:3]: len(list(db.aql.execute(query_body(p), ttl=300)))
            for p in sorted(QUERY_DIR.glob("q*.aql"))}
    assert rows == EXPECTED_ROWS

    # --- installers, all on a server where the web UI never ran
    run(env, "save_queries.py")
    run(env, "install_visualizer.py")
    # Indexing story (docs/indexing-evaluation.md): with the generator's baseline
    # indexes, q02 is the one avoidable full scan and install_indexes.py removes it;
    # q13's edge-join scan is the documented, correct plan.
    def full_scans():
        report = json.loads(run(env, "eval_indexes.py"))
        assert [q["file"][:3] for q in report["queries"]] == sorted(EXPECTED_ROWS)
        assert all("explain_error" not in q and "exec_error" not in q for q in report["queries"])
        assert {q["file"][:3]: q["rows"] for q in report["queries"]} == EXPECTED_ROWS
        return {q["file"][:3]: q["full_scans"] for q in report["queries"] if q["full_scans"]}

    assert full_scans() == {"q02": ["aws_ebs_volume"], "q13": ["MAY_ASSUME"]}
    run(env, "install_indexes.py")
    assert full_scans() == {"q13": ["MAY_ASSUME"]}
    assert "can-assume" in run(env, "tt_sample_migrate.py", "--sample", "50")

    # The generated graph declares what the original did, down to a target no edge uses.
    live_defs = {d["edge_collection"]: (sorted(d["from_vertex_collections"]), sorted(d["to_vertex_collections"]))
                 for d in db.graph("IAM_DEMO").edge_definitions()}
    assert live_defs == EDGE_DEFS

    owl = tmp_path / "iam-ontology.owl"
    # The generated graph must hold exactly the recorded from->to pairs (scripts/_schema.py),
    # and the ontology must carry them, not the 436 combinations the edge definitions allow.
    built = run(env, "build_ontology.py", "--out", str(owl), "--observe-pairs")
    assert "1:1 class↔collection & property↔edge: OK" in built
    assert "observed pairs match the record" in built
    assert "endpoint pairs: 171 (observed in the data) of 436 combinations" in built
    assert "read back from the file: OK" in built
    assert owl.stat().st_size > 0
    assert "all present in ADB" in run(env, "upload_ontology_pgt.py")
    assert "without theme config" not in run(env, "install_ontology_theme.py")
    run(env, "install_ontology_queries.py")
    # The uploaded ontology carries the pair restrictions, and the class-hierarchy
    # query keeps those anonymous nodes out of the taxonomy it draws.
    onto = client.db(env["ARANGO_ONTOLOGY_DATABASE"], **creds)
    restriction_nodes = set(onto.aql.execute("FOR e IN onProperty RETURN e._from"))
    assert len(restriction_nodes) == 40
    assert onto.collection("allValuesFrom").count() == 40
    hierarchy = list(onto.aql.execute(ONTOLOGY_QUERIES["iam_ont_q06"]))
    assert hierarchy and not {e["_to"] for e in hierarchy} & restriction_nodes
    # Regression: the full map drew the unions inside restrictions, attached to nothing.
    full_map = list(onto.aql.execute(ONTOLOGY_QUERIES["iam_ont_q02"]))
    reached = {e["_to"] for e in full_map if e["_id"].split("/")[0] in ("domain", "range")}
    assert {e["_from"] for e in full_map if e["_id"].startswith("unionOf/")} <= reached
    assert len(full_map) == 318   # the count its description and docs/ontology.md state

    saved = set(db.aql.execute("FOR q IN _queries FILTER STARTS_WITH(q._key, 'iam_') RETURN q._key"))
    assert saved >= {f"iam_q{n:02d}" for n in range(1, 14)}

    # --- teardowns, in reverse order
    for script in ("teardown_ontology_queries.py", "teardown_ontology_theme.py",
                   "teardown_ontology_pgt.py", "teardown_tt_sample.py", "teardown_indexes.py",
                   "teardown_visualizer.py", "teardown_queries.py", "teardown_synthetic_data.py"):
        run(env, script)

    sys_db = client.db("_system", **creds)
    assert not sys_db.has_database(env["ARANGO_ONTOLOGY_DATABASE"])
    assert [c["name"] for c in db.collections() if not c["system"]] == []
    leftovers = {
        "_queries": "FOR d IN _queries FILTER STARTS_WITH(d._key, 'iam_') RETURN d._key",
        "_canvasActions": "FOR d IN _canvasActions FILTER STARTS_WITH(d._key, 'iam_') RETURN d._key",
        "_graphThemeStore": "FOR d IN _graphThemeStore FILTER d.graphId == 'IAM_DEMO' RETURN d.name",
        "_viewpointQueries": "FOR d IN _viewpointQueries RETURN d._key",
        "_viewpointActions": "FOR d IN _viewpointActions RETURN d._key",
    }
    assert {name: list(db.aql.execute(aql)) for name, aql in leftovers.items()} == \
        {name: [] for name in leftovers}
