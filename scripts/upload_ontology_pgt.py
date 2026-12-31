#!/usr/bin/env python3
"""FR-7.3 — upload the OWL ontology to ArangoDB via ArangoRDF PGT.

Target: a SEPARATE database (ARANGO_ONTOLOGY_DATABASE, default `IAM_ONTOLOGY`) on
the same server, NOT the application database. Rationale: PGT names collections from RDF types
(`Class`, `Property`, `type`, `domain`, `range`, `unionOf`, `Ontology`) — generic
names that would risk collision/pollution inside the shared `IAM` database. A
dedicated database fully isolates them and makes teardown a single drop
(scripts/teardown_ontology_pgt.py); the ontology still gets its own named graph,
separate from IAM_DEMO. See docs/ontology.md.

Dedup note (FR-7.3 "avoid duplicate generic-vs-typed edges"): that hazard applies
to A-Box/instance loads that mix a generic bridge edge with a typed one. This is a
pure T-Box (schema) load — PGT emits only typed structural edges
(domain/range/type/unionOf), no generic bridge — so no dedup step is required
here; verified by inspecting the created edge collections.

Needs rdflib + arango-rdf (see requirements.txt) and DB-create privilege.
Run:  python scripts/upload_ontology_pgt.py
"""

from pathlib import Path

from arango_rdf import ArangoRDF
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

from _common import connect, load_env, ontology_database_name, parser

REPO = Path(__file__).resolve().parent.parent
OWL_FILE = REPO / "ontology" / "iam-ontology.owl"
GRAPH = "IAM_ONTOLOGY"


def main() -> int:
    parser(__doc__).parse_args()
    env = load_env()
    db_name = ontology_database_name(env)
    sys_db = connect(env, "_system")

    if not sys_db.has_database(db_name):
        sys_db.create_database(db_name)
        print(f"created database {db_name}")
    else:
        print(f"database {db_name} already exists — reusing")

    db = connect(env, db_name)
    rdf = Graph()
    rdf.parse(str(OWL_FILE))
    print(f"parsed {OWL_FILE.name}: {len(rdf)} triples")

    adbrdf = ArangoRDF(db, logging_lvl=30)
    adbrdf.rdf_to_arangodb_by_pgt(GRAPH, rdf, overwrite_graph=True)

    colls = sorted(c["name"] for c in db.collections() if not c["name"].startswith("_"))
    print(f"graph '{GRAPH}' created; collections: {colls}")
    for c in colls:
        print(f"   {c}: {db.collection(c).count()} docs")

    # Verify: every named owl:Class from the source is present. PGT keys docs by a
    # URI hash and stores the local name in _label / the annotation, so match on that.
    src_classes = {str(s).split("#")[-1] for s in rdf.subjects(RDF.type, OWL.Class)
                   if isinstance(s, URIRef) and "iam.demo/ontology#" in str(s)}
    adb_labels = set(db.aql.execute(
        "FOR d IN Class FILTER d._rdftype == 'URIRef' AND CONTAINS(d._uri, 'iam.demo/ontology#') "
        "RETURN d._label")) if db.has_collection("Class") else set()
    missing = sorted(src_classes - adb_labels)
    print(f"\nverify: {len(src_classes)} named owl:Class in source; "
          f"{'all present in ADB' if not missing else 'MISSING: ' + str(missing)}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
