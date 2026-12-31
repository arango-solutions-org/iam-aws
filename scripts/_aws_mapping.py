"""The mapping from the IAM_DEMO schema onto the AWS Resource Ontology, and its checks.

The mapping is four reviewable tables under `ontology/aws-mapping/`:

- `classes.csv`        collection -> class
- `relationships.csv`  one row per recorded from->to pair (scripts/_schema.py) -> property
- `attributes.csv`     document attribute -> property (or how it is otherwise handled)
- `extension.csv`      the terms the AWS ontology lacks

and one generated table, written by scripts/build_aws_extension.py and not edited
by hand:

- `hierarchy.csv`      class -> parent class, for every mapped class up to the root
                       (copied from the ontology so that building the graph needs
                       no ontology checkout)

Terms are written with a prefix: `aws:` for the AWS Resource Ontology, `iamx:` for
the extension ontology. The extension is a separate ontology in its own namespace
that `owl:imports` the AWS one and adds only what is missing; the AWS ontology is
never edited. `extension_graph()` builds it from `extension.csv`, so the tables and
the ontology cannot drift apart (scripts/build_aws_extension.py writes the file).

Two levels of checking:

- `structural_problems()` needs no ontology: the tables cover the whole schema and
  agree with each other.
- `ontology_problems()` needs the AWS ontology: every term exists and every use of
  a property fits its declared domain and range.

See docs/aws-ontology-mapping.md for the column and status definitions.
"""

import csv
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection as RDFCollection
from rdflib.namespace import OWL, RDF, RDFS, XSD

from _schema import EDGE_PAIRS, VERTEX_COLLECTIONS

REPO = Path(__file__).resolve().parent.parent
MAPPING_DIR = REPO / "ontology" / "aws-mapping"
HIERARCHY_FILE = MAPPING_DIR / "hierarchy.csv"
HIERARCHY_COLUMNS = ("class", "parent")
# The attribute every vertex of the mapped graph carries: its class, then that
# class's ancestors, nearest first (the rdf:type closure within the ontology).
CLASSES_ATTRIBUTE = "classes"
EXTENSION_FILE = REPO / "ontology" / "iam-aws-extension.ttl"

AWS = Namespace("https://w3id.org/arango-solutions/aws-ontology#")
AWS_ONTOLOGY = URIRef("https://w3id.org/arango-solutions/aws-ontology")
IAMX = Namespace("http://iam.demo/ontology/aws-ext#")
IAMX_ONTOLOGY = URIRef("http://iam.demo/ontology/aws-ext")
PREFIXES = {"aws": AWS, "iamx": IAMX, "xsd": XSD}

CLASS_STATUSES = {"name", "alias", "merged", "extension"}
RELATIONSHIP_STATUSES = {"exact", "mapped", "extension"}
ATTRIBUTE_STATUSES = {"exact", "mapped", "extension", "relationship", "physical", "drop"}
DIRECTIONS = {"forward", "inverse"}
EXTENSION_KINDS = {"class": OWL.Class, "object": OWL.ObjectProperty, "datatype": OWL.DatatypeProperty}
KIND_NAMES = {OWL.Class: "owl:Class", OWL.ObjectProperty: "owl:ObjectProperty",
              OWL.DatatypeProperty: "owl:DatatypeProperty"}
ALL_HOLDERS = "*"
# How a value changes on the way into the mapped graph (attributes.csv `convert`).
CONVERSIONS = {"", "epoch-ms-to-datetime", "string-to-integer", "endpoint-class"}


@dataclass
class Mapping:
    classes: list = field(default_factory=list)
    relationships: list = field(default_factory=list)
    attributes: list = field(default_factory=list)
    extension: list = field(default_factory=list)
    hierarchy: list = field(default_factory=list)   # generated: hierarchy.csv

    def class_of(self) -> dict:
        return {row["collection"]: row["class"] for row in self.classes}

    def extension_terms(self) -> dict:
        return {row["term"]: row for row in self.extension}


def _read(path: Path) -> list:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def load(directory: Path = MAPPING_DIR) -> Mapping:
    """Read the tables. A missing table is an error, not an empty mapping."""
    return Mapping(*(_read(directory / f"{name}.csv")
                     for name in ("classes", "relationships", "attributes", "extension", "hierarchy")))


def curie(node: URIRef) -> str | None:
    """An IRI in the AWS or extension namespace -> `aws:S3Bucket`; None for any other IRI."""
    for prefix in ("aws", "iamx"):
        namespace = str(PREFIXES[prefix])
        if str(node).startswith(namespace):
            return f"{prefix}:{str(node)[len(namespace):]}"
    return None


def lineage(m: Mapping) -> dict:
    """class -> [class, parent, grandparent, ...] from hierarchy.csv, nearest first.

    Covers every class of classes.csv and every ancestor. A class with several
    parents lists them level by level, each level sorted. Assumes
    `structural_problems(m)` is empty (no cycles).
    """
    parents: dict = {}
    for row in m.hierarchy:
        parents.setdefault(row["class"], set()).add(row["parent"])
    out = {}
    for cls in sorted({row["class"] for row in m.classes} | set(parents)
                      | {p for ps in parents.values() for p in ps}):
        chain, level = [cls], [cls]
        while level:
            level = sorted({p for c in level for p in parents.get(c, ())} - set(chain))
            chain.extend(level)
        out[cls] = chain
    return out


def depth(m: Mapping, cls: str) -> int:
    """Levels from `cls` up to a root, both included, along the longest path.

    Not the length of its lineage: a class with two parents lists both, though
    they sit side by side (aws:IAMIdentity is an IdentityResource and a Principal).
    Assumes `structural_problems(m)` is empty (no cycles).
    """
    parents = [row["parent"] for row in m.hierarchy if row["class"] == cls]
    return 1 + max((depth(m, parent) for parent in parents), default=0)


def hierarchy_rows(m: Mapping, aws: Graph) -> list:
    """What hierarchy.csv must hold: the ontology's parent links for every mapped class.

    Follows rdfs:subClassOf from each class of classes.csv to the root, through
    the AWS ontology and the extension. Only named parents inside those two
    namespaces count: restrictions are not classes of the hierarchy, and a parent
    from another vocabulary (aws:AWSResource is a prov:Entity) ends the chain.
    """
    g = Graph()
    for triple in aws:
        g.add(triple)
    for triple in extension_graph(m):
        g.add(triple)
    rows, todo, seen = set(), [row["class"] for row in m.classes], set()
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.add(cls)
        for parent in g.objects(iri(cls), RDFS.subClassOf):
            term = curie(parent) if isinstance(parent, URIRef) else None
            if term:
                rows.add((cls, term))
                todo.append(term)
    return [dict(zip(HIERARCHY_COLUMNS, row)) for row in sorted(rows)]


def write_hierarchy(rows: list, path: Path = HIERARCHY_FILE) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=HIERARCHY_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def iri(term: str) -> URIRef:
    """`aws:S3Bucket` -> its IRI. Raises ValueError for an unknown prefix or a bare name."""
    prefix, sep, local = term.partition(":")
    if not sep or prefix not in PREFIXES or not local:
        raise ValueError(f"not a prefixed term: {term!r} (expected aws:, iamx: or xsd:)")
    return URIRef(PREFIXES[prefix][local])


def local(term: str) -> str:
    """`aws:S3Bucket` -> `S3Bucket`: the name a term has as a collection or attribute."""
    return term.split(":", 1)[1]


def holders_of(row: dict) -> list:
    """The collections an attribute row applies to (`*` means every vertex collection)."""
    return list(VERTEX_COLLECTIONS) if row["holders"] == ALL_HOLDERS else row["holders"].split("|")


def _status_matches_prefix(term: str, status: str) -> bool:
    return term.startswith("iamx:") == (status == "extension")


def structural_problems(m: Mapping) -> list:
    """Problems that need no ontology: coverage of the schema and agreement between tables."""
    problems = []
    ext = m.extension_terms()
    if len(ext) != len(m.extension):
        problems.append("extension.csv: a term is listed more than once")
    used = set()

    def check_extension(term: str, kind: str, where: str) -> None:
        used.add(term)
        if term not in ext:
            problems.append(f"{where}: {term} is not defined in extension.csv")
        elif ext[term]["kind"] != kind:
            problems.append(f"{where}: {term} is a {ext[term]['kind']} in extension.csv, used as a {kind}")

    # classes: every collection once, nothing else
    collections = [row["collection"] for row in m.classes]
    for missing in sorted(set(VERTEX_COLLECTIONS) - set(collections)):
        problems.append(f"classes.csv: no row for {missing}")
    for extra in sorted(set(collections) - set(VERTEX_COLLECTIONS)):
        problems.append(f"classes.csv: {extra} is not a collection of the schema")
    if len(collections) != len(set(collections)):
        problems.append("classes.csv: a collection is listed more than once")
    shared: dict = {}
    for row in m.classes:
        where = f"classes.csv {row['collection']}"
        if row["status"] not in CLASS_STATUSES:
            problems.append(f"{where}: unknown status {row['status']!r}")
        elif not _status_matches_prefix(row["class"], row["status"]):
            problems.append(f"{where}: status {row['status']} does not fit {row['class']}")
        if row["class"].startswith("iamx:"):
            check_extension(row["class"], "class", where)
        shared.setdefault(row["class"], []).append(row)
    for cls, rows in shared.items():
        if (len(rows) > 1) != all(r["status"] == "merged" for r in rows):
            problems.append(f"classes.csv: {cls} is used by {len(rows)} collection(s); "
                            f"'merged' must mark exactly the classes shared by several")

    # relationships: every recorded pair once, endpoints consistent with classes.csv
    class_of = m.class_of()
    seen = {}
    for row in m.relationships:
        key = (row["edge"], row["from_collection"], row["to_collection"])
        where = f"relationships.csv {key[0]} {key[1]} -> {key[2]}"
        seen[key] = seen.get(key, 0) + 1
        if row["direction"] not in DIRECTIONS:
            problems.append(f"{where}: unknown direction {row['direction']!r}")
            continue
        if row["status"] not in RELATIONSHIP_STATUSES:
            problems.append(f"{where}: unknown status {row['status']!r}")
        elif not _status_matches_prefix(row["property"], row["status"]):
            problems.append(f"{where}: status {row['status']} does not fit {row['property']}")
        if row["property"].startswith("iamx:"):
            check_extension(row["property"], "object", where)
        subject, obj = ((key[1], key[2]) if row["direction"] == "forward" else (key[2], key[1]))
        if (row["subject_class"], row["object_class"]) != (class_of.get(subject), class_of.get(obj)):
            problems.append(f"{where}: subject/object classes do not match classes.csv for a "
                            f"{row['direction']} mapping (expected {class_of.get(subject)} / "
                            f"{class_of.get(obj)})")
    recorded = {(edge, frm, to) for edge, pairs in EDGE_PAIRS.items() for frm, to in pairs}
    for edge, frm, to in sorted(recorded - set(seen)):
        problems.append(f"relationships.csv: no row for {edge} {frm} -> {to}")
    for edge, frm, to in sorted(set(seen) - recorded):
        problems.append(f"relationships.csv: {edge} {frm} -> {to} is not a recorded pair")
    for (edge, frm, to), count in sorted(seen.items()):
        if count > 1:
            problems.append(f"relationships.csv: {edge} {frm} -> {to} is listed {count} times")

    # attributes
    for row in m.attributes:
        where = f"attributes.csv {row['attribute']} ({row['on']})"
        if row["on"] not in ("vertex", "edge"):
            problems.append(f"{where}: 'on' must be vertex or edge")
        if row["synthetic"] not in ("yes", "no"):
            problems.append(f"{where}: 'synthetic' must be yes or no")
        for holder in holders_of(row):
            if holder not in VERTEX_COLLECTIONS:
                problems.append(f"{where}: holder {holder} is not a collection of the schema")
        status, term = row["status"], row["term"]
        if status not in ATTRIBUTE_STATUSES:
            problems.append(f"{where}: unknown status {status!r}")
        elif status == "drop":
            if term:
                problems.append(f"{where}: a dropped attribute has no term")
        elif status == "physical":
            if row["on"] != "edge":
                problems.append(f"{where}: 'physical' is for edge attributes")
        elif not term:
            problems.append(f"{where}: status {status} needs a term")
        elif status != "relationship" and not _status_matches_prefix(term, status):
            problems.append(f"{where}: status {status} does not fit {term}")
        if term.startswith("iamx:"):
            check_extension(term, "object" if status == "relationship" else "datatype", where)
        # target_name: what the attribute is called in the mapped graph
        target = row["target_name"]
        if bool(target) == (status == "drop"):
            problems.append(f"{where}: target_name must be empty for a dropped attribute and set otherwise")
        elif status in ("exact", "mapped", "extension") and term and target != local(term):
            problems.append(f"{where}: target_name {target!r} must be the term's own name, {local(term)!r}")
        if row["convert"] not in CONVERSIONS:
            problems.append(f"{where}: unknown conversion {row['convert']!r}")
        elif row["convert"] == "endpoint-class" and row["on"] != "edge":
            problems.append(f"{where}: 'endpoint-class' is for edge attributes")
    taken: dict = {}
    for row in m.attributes:
        if not row["target_name"]:
            continue
        for holder in ["edge"] if row["on"] == "edge" else holders_of(row):
            other = taken.setdefault((row["on"], holder, row["target_name"]), row["attribute"])
            if other != row["attribute"]:
                problems.append(f"attributes.csv: {other} and {row['attribute']} would both be stored as "
                                f"{row['target_name']!r} on {holder}")

    # extension: valid rows, and nothing defined that nothing uses
    for row in m.extension:
        where = f"extension.csv {row['term']}"
        if not row["term"].startswith("iamx:"):
            problems.append(f"{where}: extension terms live in the iamx: namespace")
        if row["kind"] not in EXTENSION_KINDS:
            problems.append(f"{where}: unknown kind {row['kind']!r}")
        elif row["kind"] == "class" and not row["parent"]:
            problems.append(f"{where}: a class needs a parent class to hang off")
        elif row["kind"] != "class" and not (row["domain"] and row["range"]):
            problems.append(f"{where}: a property needs a domain and a range")
        for ref in (row["parent"], row["domain"], row["range"]):
            if ref.startswith("iamx:"):
                used.add(ref)
        if not row["comment"]:
            problems.append(f"{where}: needs a comment saying what it means")
    for term in sorted(set(ext) - used):
        problems.append(f"extension.csv: {term} is defined but nothing uses it")

    problems.extend(_hierarchy_problems(m, ext))

    # Collections are named after the term without its prefix, so those names must be unique.
    names: dict = {}
    for term in sorted({r["class"] for r in m.classes} | {r["property"] for r in m.relationships}):
        if ":" in term:
            names.setdefault(local(term), set()).add(term)
    for name, terms in sorted(names.items()):
        if len(terms) > 1:
            problems.append(f"{' and '.join(sorted(terms))} would share the collection name {name!r}")
    return problems


def _hierarchy_problems(m: Mapping, ext: dict) -> list:
    """hierarchy.csv agrees with the other tables and is a hierarchy (no ontology needed)."""
    problems = []
    links = [(row.get("class", ""), row.get("parent", "")) for row in m.hierarchy]
    for cls, parent in links:
        for term in (cls, parent):
            if curie_prefix(term) is None:
                problems.append(f"hierarchy.csv: {term!r} is not an aws: or iamx: class")
    for link in sorted({link for link in links if links.count(link) > 1}):
        problems.append(f"hierarchy.csv: {link[0]} -> {link[1]} is listed more than once")
    # an extension class's parent is stated in extension.csv; the two must agree
    for term, row in sorted(ext.items()):
        if row["kind"] == "class" and (term, row["parent"]) not in links:
            problems.append(f"hierarchy.csv: no row for {term} -> {row['parent']} (extension.csv)")
    parents: dict = {}
    for cls, parent in links:
        parents.setdefault(cls, set()).add(parent)
    for cls in sorted(parents):
        seen, todo = set(), [cls]
        while todo:
            for parent in parents.get(todo.pop(), ()):
                if parent == cls:
                    problems.append(f"hierarchy.csv: {cls} is its own ancestor")
                    todo = []
                    break
                if parent not in seen:
                    seen.add(parent)
                    todo.append(parent)
    for row in m.attributes:
        if row["target_name"] == CLASSES_ATTRIBUTE:
            problems.append(f"attributes.csv {row['attribute']}: the name {CLASSES_ATTRIBUTE!r} is "
                            f"reserved for the list of classes every vertex carries")
    return problems


def curie_prefix(term: str) -> str | None:
    """`aws` or `iamx` for a well-formed class term, else None."""
    prefix, sep, name = term.partition(":")
    return prefix if sep and name and prefix in ("aws", "iamx") else None


def extension_graph(m: Mapping) -> Graph:
    """The extension ontology: imports the AWS ontology and declares only the missing terms."""
    g = Graph()
    g.bind("aws", AWS)
    g.bind("iamx", IAMX)
    g.bind("owl", OWL)
    g.add((IAMX_ONTOLOGY, RDF.type, OWL.Ontology))
    g.add((IAMX_ONTOLOGY, OWL.imports, AWS_ONTOLOGY))
    g.add((IAMX_ONTOLOGY, RDFS.label, Literal("IAM demo extension of the AWS Resource Ontology")))
    g.add((IAMX_ONTOLOGY, RDFS.comment, Literal(
        "Terms the IAM demo's data needs and the AWS Resource Ontology does not define. "
        "Imports that ontology and adds to it in a separate namespace; it changes nothing "
        "in it. Generated from ontology/aws-mapping/extension.csv by "
        "scripts/build_aws_extension.py.")))
    for row in m.extension:
        term = iri(row["term"])
        g.add((term, RDF.type, EXTENSION_KINDS[row["kind"]]))
        g.add((term, RDFS.label, Literal(local(row["term"]))))
        g.add((term, RDFS.comment, Literal(row["comment"])))
        g.add((term, RDFS.isDefinedBy, IAMX_ONTOLOGY))
        if row["kind"] == "class":
            g.add((term, RDFS.subClassOf, iri(row["parent"])))
            continue
        if row["parent"]:
            g.add((term, RDFS.subPropertyOf, iri(row["parent"])))
        g.add((term, RDFS.domain, iri(row["domain"])))
        g.add((term, RDFS.range, iri(row["range"])))
    return g


def _ancestors(g: Graph, cls: URIRef) -> set:
    seen, todo = {cls}, [cls]
    while todo:
        for parent in g.objects(todo.pop(), RDFS.subClassOf):
            if isinstance(parent, URIRef) and parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return seen


def _declared(g: Graph, prop: URIRef, side: URIRef) -> set | None:
    """Classes a property's rdfs:domain / rdfs:range names (unions expanded), or None if open."""
    nodes = list(g.objects(prop, side))
    if not nodes:
        return None
    classes = set()
    for node in nodes:
        union = g.value(node, OWL.unionOf)
        classes |= set(RDFCollection(g, union)) if union is not None else {node}
    return classes


def _fits(g: Graph, prop: URIRef, side: URIRef, cls: URIRef) -> bool:
    declared = _declared(g, prop, side)
    return declared is None or bool(declared & _ancestors(g, cls))


def ontology_problems(m: Mapping, aws: Graph) -> list:
    """Problems against the AWS ontology (plus the extension): terms and domain/range fit.

    Assumes `structural_problems(m)` is empty; malformed rows are reported there.
    """
    problems = []
    g = Graph()
    for triple in aws:
        g.add(triple)
    for triple in extension_graph(m):
        g.add(triple)

    def exists(term: str, kind: URIRef, where: str) -> bool:
        try:
            node = iri(term)
        except ValueError as exc:
            problems.append(f"{where}: {exc}")
            return False
        if (node, RDF.type, kind) not in g:
            problems.append(f"{where}: {term} is not declared as an {KIND_NAMES[kind]} in the ontology")
            return False
        return True

    for row in m.extension:
        where = f"extension.csv {row['term']}"
        if (URIRef(AWS[local(row["term"])]), RDF.type, EXTENSION_KINDS[row["kind"]]) in aws \
                and row["kind"] == "class":
            problems.append(f"{where}: the AWS ontology already has a class of that name; use it")
        if row["kind"] == "class":
            exists(row["parent"], OWL.Class, where)
            continue
        exists(row["domain"], OWL.Class, where)
        if row["kind"] == "object":
            exists(row["range"], OWL.Class, where)
        if row["parent"] and exists(row["parent"], EXTENSION_KINDS[row["kind"]], where):
            parent = iri(row["parent"])
            # A sub-property inherits its parent's domain and range; under a typed
            # parent every use would be inferred into the parent's classes as well.
            if _declared(g, parent, RDFS.domain) is not None or _declared(g, parent, RDFS.range) is not None:
                problems.append(f"{where}: parent {row['parent']} declares a domain or range, "
                                f"which this property would inherit")

    class_of = m.class_of()
    for row in m.classes:
        exists(row["class"], OWL.Class, f"classes.csv {row['collection']}")

    # hierarchy.csv is a copy of the ontology's parent links; it must not drift from them
    if not problems:
        stored = {(row["class"], row["parent"]) for row in m.hierarchy}
        wanted = {(row["class"], row["parent"]) for row in hierarchy_rows(m, aws)}
        for cls, parent in sorted(wanted - stored):
            problems.append(f"hierarchy.csv: missing {cls} -> {parent}; run scripts/build_aws_extension.py")
        for cls, parent in sorted(stored - wanted):
            problems.append(f"hierarchy.csv: {cls} -> {parent} is not in the ontology; "
                            f"run scripts/build_aws_extension.py")

    for row in m.relationships:
        where = f"relationships.csv {row['edge']} {row['from_collection']} -> {row['to_collection']}"
        if not exists(row["property"], OWL.ObjectProperty, where):
            continue
        prop = iri(row["property"])
        for side, cls, label in ((RDFS.domain, row["subject_class"], "domain"),
                                 (RDFS.range, row["object_class"], "range")):
            if not _fits(g, prop, side, iri(cls)):
                problems.append(f"{where}: {cls} is outside the {label} of {row['property']}")

    aws_datatype_locals = {str(p)[len(str(AWS)):] for p in aws.subjects(RDF.type, OWL.DatatypeProperty)}
    for row in m.attributes:
        where = f"attributes.csv {row['attribute']} ({row['on']})"
        status, term = row["status"], row["term"]
        if status == "drop" or not term:
            continue
        if status == "relationship":
            exists(term, OWL.ObjectProperty, where)
            continue
        if not exists(term, OWL.DatatypeProperty, where):
            continue
        if row["on"] == "edge":
            continue   # OWL has no attributes on relationships; nothing to check the domain against
        prop = iri(term)
        outside = [h for h in holders_of(row) if not _fits(g, prop, RDFS.domain, iri(class_of[h]))]
        if outside:
            problems.append(f"{where}: {term} is not declared for {', '.join(outside)}")
        name = local(term)
        taken_by_another = any(o["term"] == f"aws:{name}" and set(holders_of(o)) & set(holders_of(row))
                               for o in m.attributes if o is not row)
        if status == "extension" and name in aws_datatype_locals and not taken_by_another and all(
                _fits(g, URIRef(AWS[name]), RDFS.domain, iri(class_of[h])) for h in holders_of(row)):
            problems.append(f"{where}: aws:{name} already fits these holders; use it instead of an extension")
    return problems


def target_schema(m: Mapping) -> dict:
    """property -> sorted (subject class, object class) pairs: the graph the mapping produces."""
    schema: dict = {}
    for row in m.relationships:
        schema.setdefault(row["property"], set()).add((row["subject_class"], row["object_class"]))
    return {prop: sorted(pairs) for prop, pairs in sorted(schema.items())}
