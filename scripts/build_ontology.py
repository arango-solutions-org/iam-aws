#!/usr/bin/env python3
"""FR-7.1/7.2 — generate an OWL ontology of the IAM_DEMO schema.

- owl:Class per vertex collection.
- owl:ObjectProperty per edge collection, with rdfs:domain / rdfs:range taken from
  the collections its edges really connect (owl:unionOf when a property spans >1 class).
- The from->to pairs each edge collection really uses (recorded in scripts/_schema.py),
  as owl:allValuesFrom restrictions on the source classes. Domain and range alone
  are two independent lists and so allow every combination: 434 where 171 occur.
  --observe-pairs scans the data for the pairs instead of using the record.
- Mapping annotations (`:implementedByCollection`) tie every class/property to its
  ArangoDB collection, so the ontology is traceable to the graph 1:1 (FR-7 acceptance).
- Optionally (--crosscheck-xlsx PATH) cross-checks edge types against the
  UPPER_SNAKE_CASE relationship names found in a spreadsheet you supply, and records
  any mismatch as an rdfs:comment on the ontology header.

Optional inputs (the build degrades gracefully, with a warning, without them):
- arango-schema-analyzer (pip install -r requirements-optional.txt) generates the
  class/relationship inventory; otherwise the live edge definitions are used.
- The AWS Resource Ontology TTL (AWS_ONTOLOGY_TTL, default ../aws-ontology/ontology/aws.ttl)
  supplies the rdfs:subClassOf hierarchy; otherwise the ontology is flat.

Serializes RDF/XML to ontology/iam-ontology.owl (or --out) and parse-checks it with rdflib.

Run:  python scripts/build_ontology.py [--out PATH] [--observe-pairs] [--crosscheck-xlsx PATH]
"""

import importlib.metadata
import os
import re
from pathlib import Path

from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection as RDFCollection
from rdflib.namespace import OWL, RDF, RDFS, XSD

from _common import connect, load_env, parser
from _schema import EDGE_DEFS, EDGE_PAIRS

REPO = Path(__file__).resolve().parent.parent
IAM = Namespace("http://iam.demo/ontology#")   # neutral base IRI
OUT = REPO / "ontology" / "iam-ontology.owl"

# ---- Alignment to the AWS Resource Ontology (rdfs:subClassOf bridge) --------
# The property-graph schema is flat (collections carry no is-a facts), so class
# hierarchy comes from an explicit alignment layer: each IAM class is asserted
# rdfs:subClassOf its counterpart in the hand-curated AWS Resource Ontology
# (github arango-solutions-org/aws-ontology; sibling checkout by default), pulling in the
# transitive category superclasses (StorageResource, ComputeResource, ...).
# The build degrades gracefully (flat ontology + warning) when the TTL is absent.
# Namespace as of aws-ontology v0.6.0 (earlier releases used
# http://www.semanticweb.org/aws-ontology#, which no longer matches any class).
AWS = Namespace("https://w3id.org/arango-solutions/aws-ontology#")
AWS_TTL = Path(os.environ.get(
    "AWS_ONTOLOGY_TTL", REPO.parent / "aws-ontology" / "ontology" / "aws.ttl"))

# Collections whose AWS ontology counterpart is not discoverable by name
# normalization (aws_s3_bucket -> S3Bucket works; these don't).
ALIGN_SPECIAL = {
    "aws_iam_aws_managed_policy": "AWSManagedPolicy",
    "aws_iam_user_inline_policy": "InlinePolicy",
    "aws_iam_role_inline_policy": "InlinePolicy",
    "aws_iam_group_inline_policy": "InlinePolicy",
    "aws_elb_load_balancer": "EC2LoadBalancer",
    "aws_elbv2_load_balancer": "EC2LoadBalancer",
    "aws_eni": "NetworkInterface",
    "aws_ami": "EC2AMI",
    "aws_kms": "KMSKey",
    "aws_dynamodb": "DynamoDBTable",
    "aws_rds_db_snapshot": "RDSSnapshot",
    "aws_docdb_cluster": "DocumentDBCluster",
    "aws_vpc_internet_gateway": "InternetGateway",
    "aws_vpc_nat_gateway": "NATGateway",
    "aws_security_group": "EC2SecurityGroup",
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


# ---- Datatype properties (document attributes, sampled from live data) ------
# A property graph has no attribute schema, so owl:DatatypeProperty facts are
# DERIVED by sampling documents per vertex collection. Bookkeeping attributes a
# source system adds (docs/schema-analysis.md, "Attributes the queries don't use")
# can be left out with --exclude-attributes REGEX; the synthetic graph has none.
# Non-scalar attributes (e.g. tags, an object) are skipped and recorded in an
# ontology comment.
ATTR_SAMPLE = 200          # docs sampled per collection
ATTR_MIN_PRESENCE = 0.05   # attribute must appear on >=5% of the sample
BROAD_DOMAIN_MIN = 26      # held by > half the 50 collections -> domain AWSResource


def _attr_excluded(a: str, exclude: "re.Pattern[str] | None" = None) -> bool:
    """True when `exclude` (from --exclude-attributes) matches the whole attribute name."""
    return bool(exclude and exclude.fullmatch(a))


def add_datatype_properties(g: Graph, db, vertex_colls, impl,
                            exclude: "re.Pattern[str] | None" = None) -> dict:
    """Sample each vertex collection and emit owl:DatatypeProperty per attribute.

    Domain: single class / owl:unionOf (2..BROAD_DOMAIN_MIN-1 holders) /
    aws:AWSResource when near-universal. Range: xsd type from observed values
    (integer if all sampled numbers are integral, else double; mixed -> string).
    """
    holders: dict = {}       # attr -> set of collections
    types: dict = {}         # attr -> set of observed scalar TYPENAMEs
    integral: dict = {}      # attr -> False once any non-integral number seen
    skipped_complex: set = set()

    for vc in sorted(vertex_colls):
        rows = db.aql.execute(
            """FOR d IN @@c LIMIT @n
                 FOR a IN ATTRIBUTES(d, true)
                   LET v = d[a]
                   COLLECT attr = a, t = TYPENAME(v),
                           intg = (TYPENAME(v) == 'number' ? v == FLOOR(v) : true)
                     WITH COUNT INTO cnt
                   RETURN {attr, t, intg, cnt}""",
            bind_vars={"@c": vc, "n": ATTR_SAMPLE})
        per_attr: dict = {}
        for r in rows:
            if _attr_excluded(r["attr"], exclude) or r["t"] == "null":
                continue
            e = per_attr.setdefault(r["attr"], {"n": 0, "types": set(), "integral": True})
            e["n"] += r["cnt"]
            e["types"].add(r["t"])
            if r["t"] == "number" and not r["intg"]:
                e["integral"] = False
        sample_size = min(ATTR_SAMPLE, db.collection(vc).count())
        for attr, e in per_attr.items():
            if sample_size and e["n"] / sample_size < ATTR_MIN_PRESENCE:
                continue
            if e["types"] - {"string", "number", "bool"}:
                skipped_complex.add(attr)
                continue
            holders.setdefault(attr, set()).add(vc)
            types.setdefault(attr, set()).update(e["types"])
            integral[attr] = integral.get(attr, True) and e["integral"]

    def xsd_range(attr):
        t = types[attr]
        if t == {"bool"}:
            return XSD.boolean
        if t == {"number"}:
            return XSD.integer if integral.get(attr, False) else XSD.double
        if t == {"string"}:
            return XSD.string
        return XSD.string  # mixed scalar types -> string fallback

    broad = URIRef(AWS["AWSResource"])
    for attr in sorted(holders):
        p = URIRef(IAM[attr])
        colls = sorted(holders[attr])
        g.add((p, RDF.type, OWL.DatatypeProperty))
        g.add((p, RDFS.label, Literal(attr)))
        g.add((p, impl, Literal(attr)))
        g.add((p, RDFS.comment,
               Literal(f"Document attribute observed on {len(colls)}/{len(vertex_colls)} "
                       f"vertex collections (sampled {ATTR_SAMPLE} docs each).")))
        g.add((p, RDFS.range, xsd_range(attr)))
        if len(colls) >= BROAD_DOMAIN_MIN:
            g.add((p, RDFS.domain, broad))
        elif len(colls) == 1:
            g.add((p, RDFS.domain, cls(colls[0])))
        else:
            from rdflib import BNode
            from rdflib.collection import Collection as RDFCollection
            union = BNode()
            g.add((union, RDF.type, OWL.Class))
            members = BNode()
            RDFCollection(g, members, [cls(x) for x in colls])
            g.add((union, OWL.unionOf, members))
            g.add((p, RDFS.domain, union))

    if skipped_complex:
        g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
               Literal(f"Non-scalar document attributes not modeled as datatype "
                       f"properties: {sorted(skipped_complex)}.")))
    return {"count": len(holders), "skipped_complex": sorted(skipped_complex),
            "broad": [a for a in holders if len(holders[a]) >= BROAD_DOMAIN_MIN]}


def align_to_aws_ontology(g: Graph, vertex_colls) -> dict:
    """Assert iam:<coll> rdfs:subClassOf aws:<Class> and import the ancestor chain.

    Returns {"bridged": int, "unmatched": [..], "aws_classes": int} or {} if the
    AWS ontology TTL is unavailable.
    """
    if not AWS_TTL.exists():
        print(f"  WARNING: {AWS_TTL} not found — building flat (no subClassOf alignment)")
        g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
               Literal("No class hierarchy: AWS Resource Ontology TTL was not "
                       "available at build time (set AWS_ONTOLOGY_TTL).")))
        return {}
    aws = Graph()
    aws.parse(str(AWS_TTL))
    aws_classes = {s for s in aws.subjects(RDF.type, OWL.Class) if isinstance(s, URIRef)}
    if not any(str(c).startswith(str(AWS)) for c in aws_classes):
        raise SystemExit(f"{AWS_TTL} declares no classes in {AWS} — it predates "
                         "aws-ontology v0.6.0; update the checkout.")
    by_norm = {_norm(str(s).split("#")[-1]): s for s in aws_classes}

    bridged, unmatched, imported = 0, [], set()
    for vc in sorted(vertex_colls):
        special = ALIGN_SPECIAL.get(vc)
        target = (AWS[special] if special
                  else by_norm.get(_norm(vc[4:] if vc.startswith("aws_") else vc)))
        if target is None or target not in aws_classes:
            unmatched.append(vc)
            continue
        g.add((cls(vc), RDFS.subClassOf, target))
        bridged += 1
        # Import the target and its transitive superclasses, following every
        # named parent: a class may have several (IAMIdentity is both an
        # IdentityResource and a Principal).
        todo = [target]
        while todo:
            node = todo.pop()
            if node in imported:
                continue
            imported.add(node)
            g.add((node, RDF.type, OWL.Class))
            for lbl in aws.objects(node, RDFS.label):
                g.add((node, RDFS.label, lbl))
            for parent in aws.objects(node, RDFS.subClassOf):
                if isinstance(parent, URIRef):
                    g.add((node, RDFS.subClassOf, parent))
                    todo.append(parent)

    header = next(aws.subjects(RDF.type, OWL.Ontology), None)
    version = next(aws.objects(header, OWL.versionInfo), Literal("unknown"))
    g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
           Literal(f"Class hierarchy via alignment to the AWS Resource Ontology "
                   f"v{version}: {bridged}/{len(vertex_colls)} classes bridged with "
                   f"rdfs:subClassOf; unmatched (left flat): {sorted(unmatched)}.")))
    return {"bridged": bridged, "unmatched": unmatched, "aws_classes": len(imported)}


def analyzer_inventory(db):
    """Generate the class/relationship inventory from arango-schema-analyzer.

    Runs the analyzer in deterministic collection-per-entity mode (the mode added
    to the analyzer specifically because its auto heuristic mis-models pure
    property-graph schemas — see docs/ontology.md). Returns the
    analyzer-derived inventory + physical mapping + provenance, or None if the
    analyzer package is unavailable (build then falls back to live edge definitions).

    Returns dict: {vertex_colls, edge_colls, entity_label{coll:ConceptualName},
    styles{coll:mappingStyle}, confidence, version}.
    """
    try:
        import schema_analyzer  # type: ignore
        from schema_analyzer import AgenticSchemaAnalyzer  # type: ignore
        from schema_analyzer.utils import normalize_analysis_dict  # type: ignore
    except ImportError:
        print("  WARNING: arango-schema-analyzer not importable — "
              "falling back to live edge definitions for the inventory")
        return None

    an = AgenticSchemaAnalyzer(llm_provider=None)
    result = an.analyze_physical_schema(
        db, timeout_ms=300000, sample_limit_per_collection=20,
        graph_scope="IAM_DEMO", entity_strategy="collection")
    data = normalize_analysis_dict(result)
    pm = data.get("physicalMapping") or {}
    md = data.get("metadata") or {}
    vertex_colls, edge_colls, entity_label, styles = set(), set(), {}, {}
    for name, m in (pm.get("entities") or {}).items():
        if isinstance(m, dict) and m.get("collectionName"):
            vertex_colls.add(m["collectionName"])
            entity_label[m["collectionName"]] = name
            styles[m["collectionName"]] = m.get("style", "COLLECTION")
    for name, m in (pm.get("relationships") or {}).items():
        if isinstance(m, dict) and m.get("edgeCollectionName"):
            edge_colls.add(m["edgeCollectionName"])
    try:
        version = importlib.metadata.version("arangodb-schema-analyzer")
    except importlib.metadata.PackageNotFoundError:  # e.g. a source checkout on PYTHONPATH
        version = getattr(schema_analyzer, "__version__", "unknown")
    return {"vertex_colls": vertex_colls, "edge_colls": edge_colls,
            "entity_label": entity_label, "styles": styles,
            "confidence": md.get("confidence"), "version": version}


def cls(name):
    return URIRef(IAM[name])


# ---- Object properties and their endpoint pairs ------------------------------
# An edge definition (and so rdfs:domain / rdfs:range) lists the sources and the
# targets of an edge collection separately. Read as "any source to any target"
# that is 436 combinations for IAM_DEMO (434 for domain and range, which leave out
# a declared target no edge reaches), of which the data uses 171. The pairs
# are therefore carried explicitly, as a local range per source class:
#   iam:<source> rdfs:subClassOf [ owl:onProperty iam:<EDGE> ;
#                                  owl:allValuesFrom <its real targets> ]
# A source that reaches the property's whole range needs no restriction.
PAIRS_RECORDED = "recorded in scripts/_schema.py"
PAIRS_OBSERVED = "observed in the data"
PAIRS_DECLARED = "edge definitions only, every combination"


def all_combinations(defs: dict) -> dict:
    """What from/to lists allow when nothing says which source goes with which target."""
    return {edge: sorted((f, t) for f in frm for t in to) for edge, (frm, to) in defs.items()}


def observe_edge_pairs(db, edge_collections) -> dict:
    """The (from collection, to collection) pairs present in each edge collection.

    A full scan per edge collection: seconds on the synthetic graph, minutes at
    production scale, which is why the build uses the record unless asked.
    """
    return {
        edge: sorted(tuple(pair) for pair in db.aql.execute(
            """FOR e IN @@c
                 COLLECT f = PARSE_IDENTIFIER(e._from).collection,
                         t = PARSE_IDENTIFIER(e._to).collection
                 RETURN [f, t]""",
            bind_vars={"@c": edge}))
        for edge in sorted(edge_collections)
    }


def record_describes(live_defs: dict) -> bool:
    """Whether the recorded pairs apply to a graph with these edge definitions.

    They do when every definition covers the recorded pairs and lists nothing the
    original definition doesn't. The two differ by DECLARED_ONLY_TARGETS, which
    graphs generated between 2026-12-19 and 2026-12-26 lack.
    """
    if set(live_defs) != set(EDGE_DEFS):
        return False
    return all(
        {f for f, _ in EDGE_PAIRS[edge]} <= set(frm) <= set(EDGE_DEFS[edge][0])
        and {t for _, t in EDGE_PAIRS[edge]} <= set(to) <= set(EDGE_DEFS[edge][1])
        for edge, (frm, to) in live_defs.items())


def choose_edge_pairs(live_defs: dict, observed: dict | None = None) -> tuple:
    """Pick the endpoint pairs to write: (pairs by edge collection, source, notes).

    - `observed` given (--observe-pairs): use it, and note where it differs from
      the record. An empty edge collection has no pairs to observe, so it keeps
      every combination its definition allows.
    - Otherwise the record, provided it describes this graph (see
      `record_describes`).
    - Otherwise (some other graph, nothing observed): every combination, which is
      all the edge definitions can say.
    """
    declared = all_combinations(live_defs)
    if observed is not None:
        notes = []
        pairs = {}
        for edge in sorted(live_defs):
            pairs[edge] = sorted(observed.get(edge) or [])
            if not pairs[edge]:
                pairs[edge] = declared[edge]
                notes.append(f"{edge}: no edges to observe; kept every declared combination")
            outside = set(pairs[edge]) - set(declared[edge])
            if outside:
                notes.append(f"{edge}: edges outside the edge definition: {sorted(outside)}")
            recorded = set(EDGE_PAIRS.get(edge, []))
            if recorded and set(pairs[edge]) != recorded:
                notes.append(f"{edge}: differs from the record; "
                             f"not recorded={sorted(set(pairs[edge]) - recorded)} "
                             f"not observed={sorted(recorded - set(pairs[edge]))}")
        return pairs, PAIRS_OBSERVED, notes
    if record_describes(live_defs):
        return {edge: sorted(p) for edge, p in EDGE_PAIRS.items()}, PAIRS_RECORDED, []
    return declared, PAIRS_DECLARED, [
        "live edge definitions differ from scripts/_schema.py, so its pairs do not apply; "
        "writing every declared combination (rerun with --observe-pairs to read the real ones)"]


def class_or_union(g: Graph, colls):
    """The class for one collection, or an anonymous owl:unionOf class for several."""
    colls = sorted(set(colls))
    if len(colls) == 1:
        return cls(colls[0])
    union = BNode()
    g.add((union, RDF.type, OWL.Class))
    members = BNode()
    RDFCollection(g, members, [cls(x) for x in colls])
    g.add((union, OWL.unionOf, members))
    return union


def add_object_properties(g: Graph, edge_pairs: dict, impl) -> int:
    """Emit one owl:ObjectProperty per edge collection; returns the restriction count.

    Domain and range are the unions of the pairs' sources and targets: the edge
    definition, less any target it lists that no edge reaches. Each source class whose targets are narrower than that range
    also gets an owl:allValuesFrom restriction naming exactly its targets.
    """
    restrictions = 0
    for edge in sorted(edge_pairs):
        pairs = edge_pairs[edge]
        if not pairs:
            raise ValueError(f"{edge}: no endpoint pairs, so no domain or range to write")
        p = URIRef(IAM[edge])
        targets = {to for _, to in pairs}
        g.add((p, RDF.type, OWL.ObjectProperty))
        g.add((p, RDFS.label, Literal(edge)))
        g.add((p, impl, Literal(edge)))
        g.add((p, RDFS.domain, class_or_union(g, [frm for frm, _ in pairs])))
        g.add((p, RDFS.range, class_or_union(g, targets)))
        by_source: dict = {}
        for frm, to in pairs:
            by_source.setdefault(frm, set()).add(to)
        for frm, tos in sorted(by_source.items()):
            if tos == targets:
                continue
            restriction = BNode()
            g.add((restriction, RDF.type, OWL.Restriction))
            g.add((restriction, OWL.onProperty, p))
            g.add((restriction, OWL.allValuesFrom, class_or_union(g, tos)))
            g.add((cls(frm), RDFS.subClassOf, restriction))
            restrictions += 1
    return restrictions


def _member_collections(g: Graph, node) -> list:
    """Collection names behind a class node: itself, or the members of its owl:unionOf."""
    union = g.value(node, OWL.unionOf)
    members = RDFCollection(g, union) if union is not None else [node]
    return sorted(str(m)[len(str(IAM)):] for m in members)


def endpoint_pairs_from_ontology(g: Graph) -> dict:
    """Read the endpoint pairs back out of an ontology written by this build.

    For each object property, every class in its domain points at the targets of
    its owl:allValuesFrom restriction on that property, or at the whole range if
    it has none. The inverse of `add_object_properties`.
    """
    local_range = {}
    for restriction in g.subjects(RDF.type, OWL.Restriction):
        prop, values = g.value(restriction, OWL.onProperty), g.value(restriction, OWL.allValuesFrom)
        if prop is None or values is None:
            continue
        for source in g.subjects(RDFS.subClassOf, restriction):
            local_range[(source, prop)] = _member_collections(g, values)
    pairs = {}
    for prop in g.subjects(RDF.type, OWL.ObjectProperty):
        if not str(prop).startswith(str(IAM)):
            continue
        domain, range_ = g.value(prop, RDFS.domain), g.value(prop, RDFS.range)
        if domain is None or range_ is None:
            continue
        whole_range = _member_collections(g, range_)
        pairs[str(prop)[len(str(IAM)):]] = sorted(
            (frm, to) for frm in _member_collections(g, domain)
            for to in local_range.get((cls(frm), prop), whole_range))
    return pairs


def read_xlsx_edge_types(path: Path) -> set:
    """UPPER_SNAKE_CASE relationship names found in any cell of any sheet of `path`."""
    try:
        import openpyxl
    except ImportError:
        raise SystemExit("--crosscheck-xlsx needs openpyxl: pip install openpyxl") from None
    if not path.is_file():
        raise SystemExit(f"--crosscheck-xlsx: no such file: {path}")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    types = set()
    for sheet in wb.worksheets:
        for row in sheet.iter_rows(values_only=True):
            for c in row:
                if isinstance(c, str) and c.isupper() and "_" in c and " " not in c:
                    types.add(c.strip())
    return types


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--out", type=Path, default=OUT, metavar="PATH",
                    help="where to write the ontology (default: ontology/iam-ontology.owl)")
    ap.add_argument("--observe-pairs", action="store_true",
                    help="scan every edge collection for the from->to pairs it really holds, "
                         "instead of using scripts/_schema.py (slow on production-scale data)")
    ap.add_argument("--exclude-attributes", metavar="REGEX",
                    help="leave out document attributes whose whole name matches REGEX "
                         "(bookkeeping a source system adds; the synthetic graph has none)")
    ap.add_argument("--crosscheck-xlsx", type=Path, metavar="PATH",
                    help="spreadsheet whose UPPER_SNAKE_CASE cells list expected edge types")
    args = ap.parse_args()
    try:
        exclude = re.compile(args.exclude_attributes) if args.exclude_attributes else None
    except re.error as exc:
        ap.error(f"--exclude-attributes {args.exclude_attributes!r} is not a valid regex: {exc}")
    env = load_env()
    db = connect(env)
    edefs = db.graph("IAM_DEMO").edge_definitions()

    # Inventory (classes + relationships + mapping metadata) is generated by
    # arango-schema-analyzer in collection-per-entity mode. Domain/range below is
    # still derived from the live edge definitions (the analyzer collapses
    # multi-endpoint edges to a top type; owl:unionOf is more precise).
    live_vertex_colls = set()
    for e in edefs:
        live_vertex_colls |= set(e["from_vertex_collections"]) | set(e["to_vertex_collections"])
    live_edges = {e["edge_collection"] for e in edefs}
    live_defs = {e["edge_collection"]: (sorted(e["from_vertex_collections"]),
                                        sorted(e["to_vertex_collections"])) for e in edefs}
    observed = observe_edge_pairs(db, live_edges) if args.observe_pairs else None
    edge_pairs, pair_source, pair_notes = choose_edge_pairs(live_defs, observed)
    for note in pair_notes:
        print(f"  WARNING: endpoint pairs — {note}")
    if observed is not None and not pair_notes:
        print("  endpoint pairs: observed pairs match the record (scripts/_schema.py)")

    inv = analyzer_inventory(db)
    if inv is not None:
        vertex_colls = inv["vertex_colls"]
        # 1:1 cross-check: the analyzer inventory must match the live graph exactly.
        v_missing = live_vertex_colls - vertex_colls
        v_extra = vertex_colls - live_vertex_colls
        e_diff = live_edges ^ inv["edge_colls"]
        if v_missing or v_extra or e_diff:
            print(f"  WARNING: analyzer/live inventory mismatch — "
                  f"vertex missing={sorted(v_missing)} extra={sorted(v_extra)} "
                  f"edge_diff={sorted(e_diff)}; using live edge definitions")
            vertex_colls = live_vertex_colls
            inv = None
        else:
            print(f"  inventory: arango-schema-analyzer v{inv['version']} "
                  f"(collection strategy, confidence={inv['confidence']}) — "
                  f"{len(vertex_colls)} classes / {len(inv['edge_colls'])} relationships, "
                  f"1:1 match with live graph")
    else:
        vertex_colls = live_vertex_colls

    g = Graph()
    g.bind("iam", IAM)
    g.bind("owl", OWL)
    IMPL = IAM["implementedByCollection"]

    # Ontology header + custom annotation property.
    g.add((URIRef("http://iam.demo/ontology"), RDF.type, OWL.Ontology))
    g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
           Literal("IAM security graph schema ontology, generated from the live "
                   "IAM_DEMO named graph. Synthetic-safe: attribute names only, no data values.")))
    g.add((IMPL, RDF.type, OWL.AnnotationProperty))
    g.add((IMPL, RDFS.label, Literal("implemented by ArangoDB collection")))
    MAPSTYLE = IAM["mappingStyle"]
    g.add((MAPSTYLE, RDF.type, OWL.AnnotationProperty))
    g.add((MAPSTYLE, RDFS.label, Literal("physical mapping style (arango-schema-analyzer)")))

    if inv is not None:
        g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
               Literal(f"Class/relationship inventory generated by "
                       f"arango-schema-analyzer v{inv['version']} in collection-per-entity "
                       f"mode (deterministic; confidence {inv['confidence']}). Domain/range, "
                       f"datatype properties, and AWS alignment are enrichments layered on top.")))

    # Classes: one per vertex collection (inventory from the analyzer when available).
    for vc in sorted(vertex_colls):
        c = cls(vc)
        g.add((c, RDF.type, OWL.Class))
        g.add((c, RDFS.label, Literal(vc)))
        g.add((c, IMPL, Literal(vc)))
        if inv is not None:
            g.add((c, MAPSTYLE, Literal(inv["styles"].get(vc, "COLLECTION"))))
            concept = inv["entity_label"].get(vc)
            if concept:
                g.add((c, RDFS.label, Literal(concept)))

    # Object properties: one per edge collection, domain/range from the edge
    # definitions, plus the per-source restrictions that pin down the real pairs.
    n_restrictions = add_object_properties(g, edge_pairs, IMPL)
    n_pairs = sum(len(p) for p in edge_pairs.values())
    n_declared = sum(len(p) for p in all_combinations(live_defs).values())
    n_domain_range = sum(len({f for f, _ in p}) * len({t for _, t in p}) for p in edge_pairs.values())
    g.add((URIRef("http://iam.demo/ontology"), RDFS.comment,
           Literal(f"Endpoint pairs: {n_pairs} from->to pairs ({pair_source}). rdfs:domain and "
                   f"rdfs:range give each property's sources and targets as two independent "
                   f"lists, which alone would allow {n_domain_range} combinations; "
                   f"{n_restrictions} owl:allValuesFrom restrictions on the source classes "
                   f"narrow them to the pairs that occur.")))

    # Class hierarchy: rdfs:subClassOf alignment to the AWS Resource Ontology.
    align = align_to_aws_ontology(g, vertex_colls)

    # Datatype properties: sampled document attributes per vertex collection.
    dtp = add_datatype_properties(g, db, vertex_colls, IMPL, exclude)

    # Optional cross-check vs an externally supplied list of relationship types.
    wb_types = read_xlsx_edge_types(args.crosscheck_xlsx) if args.crosscheck_xlsx else None
    live_edges = {e["edge_collection"] for e in edefs}
    if wb_types is not None:
        only_wb = wb_types - live_edges
        only_live = live_edges - wb_types
        note = (f"Spreadsheet/live edge-type cross-check: {len(live_edges & wb_types)} match; "
                f"only-in-spreadsheet={sorted(only_wb)}; only-in-live={sorted(only_live)}.")
        g.add((URIRef("http://iam.demo/ontology"), RDFS.comment, Literal(note)))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    g.serialize(destination=str(args.out), format="pretty-xml")

    # Parse-back check (FR-7 acceptance).
    g2 = Graph()
    g2.parse(str(args.out))
    named = [s for s in g2.subjects(RDF.type, OWL.Class) if isinstance(s, URIRef)]
    n_iam_cls = len([s for s in named if str(s).startswith(str(IAM))])
    n_aws_cls = len([s for s in named if str(s).startswith(str(AWS))])
    # Hierarchy only: a restriction is also attached with rdfs:subClassOf, to a blank node.
    n_sub = len([o for o in g2.objects(None, RDFS.subClassOf) if isinstance(o, URIRef)])
    n_props = len(set(g2.subjects(RDF.type, OWL.ObjectProperty)))
    print(f"wrote {args.out} — parses OK")
    print(f"  IAM classes: {n_iam_cls} (vertex collections: {len(vertex_colls)})")
    print(f"  AWS Resource Ontology classes imported: {n_aws_cls}; "
          f"subClassOf assertions: {n_sub}")
    if align:
        print(f"  alignment: {align['bridged']}/{len(vertex_colls)} bridged; "
              f"unmatched: {align['unmatched']}")
    print(f"  object properties: {n_props} (edge collections: {len(live_edges)})")
    pairs_ok = endpoint_pairs_from_ontology(g2) == edge_pairs
    print(f"  endpoint pairs: {n_pairs} ({pair_source}) of {n_declared} combinations the edge "
          f"definitions allow; {n_restrictions} restrictions; "
          f"read back from the file: {'OK' if pairs_ok else 'MISMATCH'}")
    n_dtp = len(set(g2.subjects(RDF.type, OWL.DatatypeProperty)))
    print(f"  datatype properties: {n_dtp} "
          f"(broad-domain: {len(dtp['broad'])}; complex skipped: {dtp['skipped_complex']})")
    print(f"  triples: {len(g2)}")
    if wb_types is not None:
        print(f"  spreadsheet cross-check: {len(live_edges & wb_types)}/{len(live_edges)} "
              f"edge types matched")
    ok = n_iam_cls == len(vertex_colls) and n_props == len(live_edges) and pairs_ok
    print(f"  1:1 class↔collection & property↔edge: {'OK' if ok else 'MISMATCH'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
