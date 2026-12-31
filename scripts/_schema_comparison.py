"""Compare a schema analysis of the mapped graph (IAM_AWS) with the ontology it was built from.

The graph in AWS-ontology vocabulary exists so that a schema read back from the
database lines up with the ontology. `compare()` takes what arango-schema-analyzer
reports for that database and checks it, section by section, against the mapping
tables (ontology/aws-mapping/) and the ontology (AWS Resource Ontology plus the
extension):

- classes        one entity per ontology class that has data
- hierarchy      the parent links: stored on every vertex (`classes`), and whether
                 the analyzer turns them into subclass links
- relationships  one relationship per ontology property; the endpoints the
                 analyzer names, against the property's domain and range
- attributes     the attributes of each class, against the ontology's datatype
                 properties

Every difference is either *expected* (a known consequence of how a property
graph stores an ontology, or of what the analyzer does not infer) or
*unexpected* (the database and the ontology disagree). `render()` writes the
report; scripts/compare_schema_analysis.py is the command line.

Pure: no database and no analyzer import. The caller supplies the analysis as a
plain dict and the class lists it read from the vertices.
"""

from dataclasses import dataclass, field

from rdflib import Graph
from rdflib.namespace import OWL, RDF, RDFS, XSD

from _aws_mapping import (
    CLASSES_ATTRIBUTE,
    Mapping,
    _declared,
    curie,
    depth,
    holders_of,
    iri,
    lineage,
    local,
)

ANY = "Any"   # what the analyzer names an end that several collections share


@dataclass
class Comparison:
    analyzer: str = "unknown"
    classes: dict = field(default_factory=dict)
    hierarchy: dict = field(default_factory=dict)
    relationships: dict = field(default_factory=dict)
    attributes: dict = field(default_factory=dict)
    ontology: dict = field(default_factory=dict)
    expected: list = field(default_factory=list)     # (title, detail) differences that are by design
    unexpected: list = field(default_factory=list)   # plain sentences: the database and the ontology disagree

    @property
    def ok(self) -> bool:
        return not self.unexpected


def nearest_common_class(classes: list, chains: dict) -> str | None:
    """The most specific class every one of `classes` is (or descends from); None if they share none."""
    if not classes:
        return None
    shared = set(chains[classes[0]]).intersection(*(chains[c] for c in classes[1:]))
    return next((c for c in chains[classes[0]] if c in shared), None)


def declared_classes(g: Graph, prop, side) -> list | None:
    """Local names of the classes a property's domain or range names; None when it declares none."""
    declared = _declared(g, prop, side)
    if declared is None:
        return None
    return sorted(local(curie(c)) if curie(c) else str(c) for c in declared)


def _against_declared(nearest: str | None, classes: list, declared: list | None, chains: dict) -> str:
    """How the classes found in the data sit against what the ontology declares for that end."""
    if declared is None:
        return "not declared"
    if nearest in declared:
        return "same"
    if nearest and set(declared) & set(chains[nearest]):
        return "wider"            # the ontology declares an ancestor of what the data uses
    if all(set(declared) & set(chains[c]) for c in classes):
        return "union" if len(declared) > 1 else "wider"
    return "outside"


def _compare_classes(c: Comparison, analysis: dict, mapping: Mapping) -> dict:
    """Entities against the mapped classes. Returns collection name -> the analyzer's entity."""
    wanted = sorted({local(row["class"]) for row in mapping.classes})
    entity_of = {spec.get("collectionName"): name
                 for name, spec in (analysis.get("physicalMapping", {}).get("entities") or {}).items()
                 if isinstance(spec, dict)}
    found = sorted(k for k in entity_of if k)
    renamed = {coll: name for coll, name in entity_of.items() if coll in wanted and name != coll}
    c.classes = {"wanted": wanted, "found": found,
                 "missing": sorted(set(wanted) - set(found)), "extra": sorted(set(found) - set(wanted)),
                 "renamed": renamed}
    for cls in c.classes["missing"]:
        c.unexpected.append(f"class {cls}: the analyzer reports no entity for it")
    for coll in c.classes["extra"]:
        c.unexpected.append(f"entity {entity_of[coll]} (collection {coll}) is not a class of the mapping")
    for coll, name in sorted(renamed.items()):
        c.unexpected.append(f"class {coll}: the analyzer names its entity {name}")
    return entity_of


def _compare_hierarchy(c: Comparison, analysis: dict, mapping: Mapping, stored: dict, chains: dict) -> None:
    conceptual = analysis.get("conceptualSchema") or {}
    wanted = {(local(row["class"]), local(row["parent"])) for row in mapping.hierarchy}
    mapped = {local(row["class"]) for row in mapping.classes}
    carried, wrong = [], {}
    for cls in sorted(mapped):
        lists = stored.get(cls, [])
        if lists == [chains[cls]]:
            carried.append(cls)
        else:
            wrong[cls] = lists
            c.unexpected.append(f"class {cls}: vertices carry {CLASSES_ATTRIBUTE} = {lists}, "
                                f"expected {chains[cls]}")
    proposals = sorted({(p.get("subClass"), p.get("superClass"))
                        for p in conceptual.get("subClassOfProposals") or [] if isinstance(p, dict)})
    # Abstract classes the analyzer made up from shared attributes have names of its own
    # (`ClassByArn`), so they are matched to the ontology by which classes they gather.
    superclasses = {p for _, p in wanted} - mapped
    gathers = {sup: {cls for cls in mapped if sup in chains[cls]} for sup in superclasses}
    discovered = []
    for abstract in conceptual.get("abstractClasses") or []:
        members = set(abstract.get("members") or abstract.get("subClasses") or []) & mapped
        discovered.append({"name": abstract.get("conceptualClass"), "members": sorted(members),
                           "same_as": sorted(sup for sup, leaves in gathers.items() if leaves == members)})
    known = mapped | superclasses
    seen = multi = 0
    for entity in conceptual.get("entities") or []:
        if entity.get("name") not in mapped:
            continue   # an abstract class the analyzer made up; it has no documents
        for prop in entity.get("properties") or []:
            if prop.get("name") == CLASSES_ATTRIBUTE:
                seen += 1
                multi += bool(prop.get("multiValued"))
    c.hierarchy = {
        "links": len(wanted), "superclasses": sorted({p for _, p in wanted} - mapped),
        "levels": max(depth(mapping, row["class"]) for row in mapping.classes),
        "carried": carried, "wrong": wrong,
        "proposed": proposals, "proposed_right": sorted(set(proposals) & wanted),
        # a link between two classes the ontology has, which the ontology does not state
        "proposed_wrong": sorted(link for link in set(proposals) - wanted if set(link) <= known),
        "discovered": discovered,
        "attribute_seen": seen, "attribute_multi_valued": multi,
    }
    for sub, sup in c.hierarchy["proposed_wrong"]:
        c.unexpected.append(f"the analyzer proposes {sub} as a subclass of {sup}, which the ontology does not state")
    missed = len(wanted) - len(c.hierarchy["proposed_right"])
    if missed:
        detail = (
            f"The links are in the data: every vertex lists its class and ancestors in `{CLASSES_ATTRIBUTE}`. "
            f"The analyzer reports that attribute on {seen} of {len(mapped)} entities"
            + (f" and marks it multi-valued on {multi}" if seen else "")
            + ", but it does not read a list of classes as a hierarchy. It proposes subclass links only "
              "from a type field inside one collection, from labels carried by some documents of a "
              "collection, or from one collection's keys being contained in another's.")
        if discovered:
            found = "; ".join(
                f"`{d['name']}` gathers {len(d['members'])} classes, "
                + (f"the same ones as {' and '.join(d['same_as'])}" if d["same_as"]
                   else "a group the ontology has no class for")
                for d in discovered)
            twins = sum(bool(d["same_as"]) for d in discovered)
            detail += (f" Its taxonomy discovery, which groups classes by the attributes they share, "
                       f"proposed {len(discovered)} abstract classes under names of its own: {found}. "
                       f"That is {twins} of the {len(superclasses)} superclasses, by membership.")
        c.expected.append((
            f"The analyzer recovers {len(c.hierarchy['proposed_right'])} of the {len(wanted)} parent links "
            f"by name", detail))


def _compare_relationships(c: Comparison, analysis: dict, mapping: Mapping, ontology: Graph | None,
                           chains: dict) -> None:
    conceptual = {r.get("type"): r for r in (analysis.get("conceptualSchema") or {}).get("relationships") or []}
    physical = analysis.get("physicalMapping", {}).get("relationships") or {}
    type_of = {spec.get("edgeCollectionName"): name for name, spec in physical.items() if isinstance(spec, dict)}
    ends: dict = {}
    terms: dict = {}
    for row in mapping.relationships:
        prop = local(row["property"])
        terms[prop] = row["property"]
        subjects, objects = ends.setdefault(prop, (set(), set()))
        subjects.add(local(row["subject_class"]))
        objects.add(local(row["object_class"]))
    for prop in sorted(set(ends) - set(type_of)):
        c.unexpected.append(f"property {prop}: the analyzer reports no relationship for it")
    for coll in sorted(set(k for k in type_of if k) - set(ends)):
        c.unexpected.append(f"relationship {type_of[coll]} (collection {coll}) is not a property of the mapping")

    rows, counts = [], {"exact": 0, "collapsed": 0, "same": 0, "wider": 0, "union": 0, "not declared": 0}
    respelled = 0
    for prop in sorted(set(ends) & set(type_of)):
        name = type_of[prop]
        respelled += name != prop
        relationship = conceptual.get(name, {})
        row = {"property": prop, "type": name, "ends": []}
        for label, classes, reported, side in (
                ("from", sorted(ends[prop][0]), relationship.get("fromEntity"), RDFS.domain),
                ("to", sorted(ends[prop][1]), relationship.get("toEntity"), RDFS.range)):
            nearest = nearest_common_class(classes, chains)
            declared = declared_classes(ontology, iri(terms[prop]), side) if ontology is not None else None
            verdict = _against_declared(nearest, classes, declared, chains) if ontology is not None else None
            if len(classes) == 1 and reported == classes[0]:
                kind = "exact"
            elif len(classes) > 1 and reported == ANY:
                kind = "collapsed"
            else:
                kind = "wrong"
                c.unexpected.append(f"property {prop}: the analyzer names the {label} end {reported!r}; "
                                    f"the data has {', '.join(classes)}")
            if kind in counts:
                counts[kind] += 1
            if kind == "collapsed" and verdict in counts:
                counts[verdict] += 1
            if verdict == "outside":
                c.unexpected.append(f"property {prop}: {', '.join(classes)} at the {label} end is outside "
                                    f"what the ontology declares ({', '.join(declared)})")
            row["ends"].append({"end": label, "reported": reported, "classes": classes, "nearest": nearest,
                                "declared": declared, "against": verdict, "kind": kind})
        rows.append(row)
    c.relationships = {"wanted": sorted(ends), "found": sorted(k for k in type_of if k), "rows": rows,
                       "counts": counts, "respelled": respelled, "pairs": len(mapping.relationships)}
    if respelled:
        c.expected.append((
            f"{respelled} relationship names are spelled differently",
            "The analyzer writes a relationship type in capitals (`HASEFFECTIVEACCESS`). Its physical "
            "mapping keeps the edge collection name, which is the ontology's property name, so every "
            "relationship still pairs with its property."))
    if counts["collapsed"]:
        resolved = f"{counts['same']} are exactly the class the ontology declares"
        if ontology is None:
            resolved = "the ontology was not loaded, so they were not compared with domain and range"
        c.expected.append((
            f"{counts['collapsed']} relationship ends are reported as `{ANY}`",
            f"The analyzer names one entity per end; where several classes share an end it says `{ANY}`. "
            f"The stored hierarchy names what those classes have in common: of the {counts['collapsed']} "
            f"ends, {resolved}, {counts['wider']} are narrower than it, and "
            f"{counts['union'] + counts['not declared']} meet a domain or range that is a union or is "
            f"not declared. The pairs themselves ({len(mapping.relationships)} of them) are not in the "
            f"analyzer's output either."))


def _compare_attributes(c: Comparison, analysis: dict, mapping: Mapping, ontology: Graph | None,
                        entity_of: dict) -> None:
    class_of = {row["collection"]: local(row["class"]) for row in mapping.classes}
    rule: dict = {}          # (class, stored name) -> attributes.csv row
    in_data = set()          # stored names the synthetic data has on at least one of their classes
    for row in mapping.attributes:
        if row["on"] != "vertex" or not row["target_name"]:
            continue
        for holder in holders_of(row):
            rule[(class_of[holder], row["target_name"])] = row
        if row["synthetic"] == "yes":
            in_data.add(row["target_name"])
    entities = {e.get("name"): e for e in (analysis.get("conceptualSchema") or {}).get("entities") or []}
    names, types, by_status = set(), set(), {}
    for cls in sorted(set(class_of.values())):
        entity = entities.get(entity_of.get(cls))
        if entity is None:
            continue   # reported under classes
        found = {p["name"]: p for p in entity.get("properties") or []}
        types.update(p.get("type") for p in found.values())
        for name in sorted(set(found) - {CLASSES_ATTRIBUTE}):
            if (cls, name) not in rule:
                c.unexpected.append(f"class {cls}: attribute {name} has no row in the mapping")
                continue
            names.add(name)
            by_status.setdefault(rule[(cls, name)]["status"], set()).add(name)
    # The mapping lists the classes an attribute may sit on; the synthetic data fills it
    # on some of them. So an attribute is missing only if no class shows it at all.
    for name in sorted(in_data - names):
        c.unexpected.append(f"attribute {name}: the analyzer reports it on no class")

    # the datatype properties behind the attributes found (two attributes can share one)
    datatype_terms = {rule[key]["term"] for key in rule
                      if key[1] in names and rule[key]["status"] != "relationship"}
    ranged = 0
    if ontology is not None:
        for term in datatype_terms:
            value_range = ontology.value(iri(term), RDFS.range)
            ranged += value_range is not None and value_range != XSD.string
    relationship_rows = sorted({(row["target_name"], row["term"]) for row in mapping.attributes
                                if row["on"] == "vertex" and row["target_name"] in by_status.get("relationship", ())})
    edge_rule = {row["target_name"]: row for row in mapping.attributes if row["on"] == "edge" and row["target_name"]}
    edge_names = sorted({p["name"] for r in (analysis.get("conceptualSchema") or {}).get("relationships") or []
                         for p in r.get("properties") or []})
    for name in sorted(set(edge_names) - set(edge_rule)):
        c.unexpected.append(f"edge attribute {name} has no row in the mapping")

    aws_names = by_status.get("exact", set()) | by_status.get("mapped", set())
    c.attributes = {
        "names": sorted(names), "aws": sorted(aws_names), "extension": sorted(by_status.get("extension", ())),
        "as_relationship": relationship_rows, "types": sorted(t for t in types if t),
        "datatype_properties": len(datatype_terms), "typed_in_ontology": ranged, "edge": edge_names,
    }
    if relationship_rows:
        listed = ", ".join(f"`{name}` ({term})" for name, term in relationship_rows)
        c.expected.append((
            f"{len(relationship_rows)} attributes are relationships in the ontology",
            f"{listed}. The ontology links a resource to a node there; this graph keeps the value on the "
            f"vertex, because an edge from every resource to a handful of region or tag nodes would only "
            f"create hubs. Recorded in attributes.csv with status `relationship`."))
    if edge_names:
        c.expected.append((
            f"{len(edge_names)} attributes sit on edges",
            f"{', '.join(f'`{n}`' for n in edge_names)}. OWL has no attributes on relationships, so these "
            f"have no counterpart in the ontology. `sourceClass` and `destinationClass` repeat the class of "
            f"each end for the vertex-centric indexes."))
    if c.attributes["types"] == ["string"] and ranged:
        c.expected.append((
            "Datatypes are not inferred",
            f"Without a language model the analyzer reports every attribute as `string`. The ontology gives "
            f"{ranged} of the {len(datatype_terms)} datatype properties in use a different range "
            f"(boolean, integer, dateTime)."))


def _ontology_totals(c: Comparison, mapping: Mapping, ontology: Graph | None) -> None:
    if ontology is None:
        return
    mapped = {iri(row["class"]) for row in mapping.classes} | {iri(row["parent"]) for row in mapping.hierarchy}
    classes = {s for s in ontology.subjects(RDF.type, OWL.Class) if curie(s)}
    properties = {s for s in ontology.subjects(RDF.type, OWL.ObjectProperty) if curie(s)}
    used = {iri(row["property"]) for row in mapping.relationships}
    c.ontology = {"classes": len(classes), "classes_unused": len(classes - mapped),
                  "object_properties": len(properties), "object_properties_unused": len(properties - used)}
    c.expected.append((
        f"{len(classes - mapped)} ontology classes and {len(properties - used)} object properties have no data",
        f"The ontology and its extension define {len(classes)} classes and {len(properties)} object "
        f"properties. The source data covers {len(mapping.classes)} collections; a schema read from a "
        f"database can only show what is stored."))


def compare(analysis: dict, mapping: Mapping, stored_classes: dict, ontology: Graph | None = None,
            analyzer: str = "unknown") -> Comparison:
    """Check an analysis of the mapped graph against the mapping tables and the ontology.

    `analysis`        arango-schema-analyzer output as a plain dict (collection-per-entity mode)
    `stored_classes`  vertex collection -> the distinct `classes` lists its documents carry
    `ontology`        the AWS ontology plus the extension; without it domain, range and
                      datatype are not compared
    """
    c = Comparison(analyzer=analyzer)
    chains = {local(cls): [local(t) for t in chain] for cls, chain in lineage(mapping).items()}
    entity_of = _compare_classes(c, analysis, mapping)
    _compare_hierarchy(c, analysis, mapping, stored_classes, chains)
    _compare_relationships(c, analysis, mapping, ontology, chains)
    _compare_attributes(c, analysis, mapping, ontology, entity_of)
    _ontology_totals(c, mapping, ontology)
    return c


def _end(end: dict) -> tuple:
    """One relationship end as three cells: what the analyzer says, the data, the ontology."""
    data = end["classes"][0] if len(end["classes"]) == 1 else f"{end['nearest']} ({len(end['classes'])} classes)"
    declared = "not compared" if end["against"] is None else \
        "not declared" if end["declared"] is None else " or ".join(end["declared"])
    return end["reported"], data, declared


def render(c: Comparison, database: str, graph: str, generated: str) -> str:
    """The comparison as a Markdown report."""
    h, r, a = c.hierarchy, c.relationships, c.attributes
    counts = r["counts"]
    verdict = ("The database and the ontology agree. Every difference below is expected."
               if c.ok else f"**{len(c.unexpected)} unexpected difference(s).** See the end of this report.")
    lines = [
        "# Schema analysis of IAM_AWS compared with the AWS ontology",
        "",
        f"Generated {generated} by `scripts/compare_schema_analysis.py` from graph `{graph}` in database "
        f"`{database}`, analysed with arango-schema-analyzer {c.analyzer} (collection-per-entity mode, "
        f"no language model). Regenerate it instead of editing it.",
        "",
        verdict,
        "",
        "## Summary",
        "",
        "| What | Ontology and mapping | Analyzer | Result |",
        "|---|---|---|---|",
        f"| Classes with data | {len(c.classes['wanted'])} | {len(c.classes['found'])} entities | "
        f"{len(set(c.classes['wanted']) & set(c.classes['found']))} match by name |",
        f"| Parent links | {h['links']} ({len(h['superclasses'])} superclasses, up to {h['levels']} levels) | "
        f"{len(h['proposed'])} proposed | stored on {len(h['carried'])} of {len(c.classes['wanted'])} "
        f"classes; {len(h['proposed_right'])} recovered |",
        f"| Properties (relationships) | {len(r['wanted'])} | {len(r['found'])} relationships | "
        f"{len(set(r['wanted']) & set(r['found']))} match by edge collection |",
        f"| Relationship ends | {2 * len(r['rows'])} | {counts['exact']} named, {counts['collapsed']} "
        f"`{ANY}` | {counts['exact']} exact |",
        f"| Vertex attributes | {len(a['names'])} distinct | {len(a['names'])} | {len(a['aws'])} AWS datatype "
        f"properties, {len(a['extension'])} extension, {len(a['as_relationship'])} relationships |",
        "",
        "## Expected differences",
        "",
    ]
    for number, (title, detail) in enumerate(c.expected, 1):
        lines += [f"{number}. **{title}.** {detail}"]
    lines += [
        "",
        "## Class hierarchy",
        "",
        f"Stored: every vertex carries `{CLASSES_ATTRIBUTE}`, its class followed by that class's ancestors, "
        f"nearest first. All documents of a collection carry the same list, and {len(h['carried'])} of "
        f"{len(c.classes['wanted'])} collections carry the list the ontology implies.",
        "",
        f"Superclasses ({len(h['superclasses'])}): {', '.join(h['superclasses'])}.",
        "",
        "## Relationships against domain and range",
        "",
        "For each property: the ends the analyzer names, what the data holds (one class, or the nearest "
        "class the stored hierarchy gives the classes at that end), and what the ontology declares.",
        "",
        "| Property | Analyzer | Data, through the stored hierarchy | Ontology domain → range |",
        "|---|---|---|---|",
    ]
    for row in r["rows"]:
        (rep_from, data_from, decl_from), (rep_to, data_to, decl_to) = (_end(e) for e in row["ends"])
        lines.append(f"| `{row['property']}` | {rep_from} → {rep_to} | {data_from} → {data_to} | "
                     f"{decl_from} → {decl_to} |")
    lines += [
        "",
        "## Attributes",
        "",
        f"- AWS datatype properties ({len(a['aws'])}): {', '.join(f'`{n}`' for n in a['aws'])}",
        f"- Extension datatype properties ({len(a['extension'])}): {', '.join(f'`{n}`' for n in a['extension'])}",
        f"- Relationships in the ontology ({len(a['as_relationship'])}): "
        f"{', '.join(f'`{n}`' for n, _ in a['as_relationship'])}",
        f"- On edges ({len(a['edge'])}): {', '.join(f'`{n}`' for n in a['edge'])}",
        f"- Plus `{CLASSES_ATTRIBUTE}` on every vertex (the hierarchy above).",
        "",
        "## Unexpected differences",
        "",
    ]
    lines += [f"- {item}" for item in c.unexpected] or ["None."]
    return "\n".join(lines) + "\n"
