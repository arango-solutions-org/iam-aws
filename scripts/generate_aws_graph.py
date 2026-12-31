#!/usr/bin/env python3
"""Generate the synthetic IAM graph in the vocabulary of the AWS Resource Ontology.

Same fictitious data as scripts/generate_synthetic_data.py (same seed, same
documents, same `_key`s), reshaped through the mapping in ontology/aws-mapping/
(docs/aws-ontology-mapping.md):

- one vertex collection per ontology class (`S3Bucket`, `IAMRole`, ...);
- one edge collection per ontology property (`canRead`, `hasExecutionRole`, ...),
  with the edge turned round where the ontology states the fact the other way;
- attributes renamed to the ontology's property names, values converted where
  the ontology's datatype differs, source-system bookkeeping dropped;
- the class hierarchy stored on every vertex: `classes` lists its class and that
  class's ancestors, nearest first (`["S3Bucket", "StorageResource", "AWSResource"]`).

The result is the named graph `IAM_AWS` in its own database (ARANGO_AWS_DATABASE,
default `IAM_AWS`), beside the application database, which is not touched.

Because the `_key`s are unchanged, any vertex or edge can be compared between
the two graphs directly.

Usage:
  python scripts/generate_aws_graph.py [--reset]

--reset drops an existing IAM_AWS graph and its collections in that database
first. Without it the script aborts if the graph exists.

Teardown: scripts/teardown_aws_graph.py.
Connection settings come from .env (ARANGO_ENDPOINT/USER/PASSWORD, ARANGO_AWS_DATABASE).
"""

from datetime import datetime, timezone

from _aws_mapping import (
    CLASSES_ATTRIBUTE,
    Mapping,
    holders_of,
    lineage,
    load,
    local,
    structural_problems,
    target_schema,
)
from _common import aws_database_name, load_env, parser
from _schema import EDGE_DEFS
from generate_synthetic_data import baseline_indexes, build_dataset, load_graph

GRAPH = "IAM_AWS"
# Which end of the (possibly turned-round) edge an `endpoint-class` attribute describes.
ENDPOINT_SIDE = {"source_kind": "_from", "target_kind": "_to"}
INTERNAL_ATTRIBUTES = {"_collection"}   # generator scaffolding, never stored


class MappingError(ValueError):
    """The mapping tables cannot produce a graph from this data."""


def epoch_ms_to_datetime(value: int) -> str:
    """Epoch milliseconds -> ISO 8601 UTC, the form ArangoDB date functions read as xsd:dateTime."""
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")


CONVERTERS = {
    "": lambda value: value,
    "epoch-ms-to-datetime": epoch_ms_to_datetime,
    "string-to-integer": int,
}


class Plan:
    """The mapping tables indexed the way the generator needs them."""

    def __init__(self, mapping: Mapping):
        problems = structural_problems(mapping)
        if problems:
            raise MappingError("the mapping tables are inconsistent:\n  " + "\n  ".join(problems))
        self.collection_of = {row["collection"]: local(row["class"]) for row in mapping.classes}
        self.relationship = {
            (row["edge"], row["from_collection"], row["to_collection"]):
                (local(row["property"]), row["direction"] == "inverse")
            for row in mapping.relationships}
        self.vertex_attributes: dict = {}   # source collection -> {attribute: (target name, convert)}
        self.edge_attributes: dict = {}     # attribute -> (target name, convert)
        self.field_names = {"vertex": {}, "edge": {}}   # attribute -> target name, for index fields
        for row in mapping.attributes:
            rule = (row["target_name"], row["convert"])
            self.field_names[row["on"]][row["attribute"]] = row["target_name"]
            if row["on"] == "edge":
                self.edge_attributes[row["attribute"]] = rule
            else:
                for holder in holders_of(row):
                    self.vertex_attributes.setdefault(holder, {})[row["attribute"]] = rule
        self.edge_defs = {
            local(prop): (sorted({local(s) for s, _ in pairs}), sorted({local(o) for _, o in pairs}))
            for prop, pairs in target_schema(mapping).items()}
        self.vertex_collections = sorted(set(self.collection_of.values()))
        # class collection -> [itself, parent, ..., root], the value of every vertex's `classes`
        chains = lineage(mapping)
        self.classes_of = {local(row["class"]): [local(term) for term in chains[row["class"]]]
                           for row in mapping.classes}

    def vertex(self, coll: str, doc: dict) -> dict:
        rules = self.vertex_attributes.get(coll, {})
        out = {"_key": doc["_key"], CLASSES_ATTRIBUTE: list(self.classes_of[self.collection_of[coll]])}
        for attribute, value in doc.items():
            if attribute == "_key" or attribute in INTERNAL_ATTRIBUTES:
                continue
            if attribute not in rules:
                raise MappingError(f"{coll}/{doc['_key']}: attribute {attribute!r} has no row in "
                                   f"attributes.csv that covers {coll}")
            target, convert = rules[attribute]
            if target:   # an empty target name means the attribute is dropped
                out[target] = CONVERTERS[convert](value)
        return out

    def edge(self, edge_name: str, doc: dict) -> tuple:
        """One source edge -> (edge collection, document) in the mapped graph."""
        (from_coll, from_key), (to_coll, to_key) = (doc[end].split("/", 1) for end in ("_from", "_to"))
        key = (edge_name, from_coll, to_coll)
        if key not in self.relationship:
            raise MappingError(f"{edge_name} {from_coll} -> {to_coll} has no row in relationships.csv")
        prop, inverse = self.relationship[key]
        ends = [(self.collection_of[from_coll], from_key), (self.collection_of[to_coll], to_key)]
        if inverse:
            ends.reverse()
        (subject_coll, subject_key), (object_coll, object_key) = ends
        out = {"_key": f"{prop}_{subject_key}_{object_key}",
               "_from": f"{subject_coll}/{subject_key}", "_to": f"{object_coll}/{object_key}"}
        for attribute, value in doc.items():
            if attribute in ("_key", "_from", "_to"):
                continue
            if attribute not in self.edge_attributes:
                raise MappingError(f"{edge_name}/{doc['_key']}: edge attribute {attribute!r} has no "
                                   f"row in attributes.csv")
            target, convert = self.edge_attributes[attribute]
            if not target:
                continue
            if convert == "endpoint-class":
                if attribute not in ENDPOINT_SIDE:
                    raise MappingError(f"edge attribute {attribute!r} is marked endpoint-class but "
                                       f"names neither end of the edge")
                out[target] = out[ENDPOINT_SIDE[attribute]].split("/", 1)[0]
            else:
                out[target] = CONVERTERS[convert](value)
        return prop, out

    def index_specs(self, baseline: list) -> list:
        """The source graph's baseline indexes, on the mapped collections and field names.

        An index on a source edge collection goes on every property collection
        its pairs map to. Duplicates (several source collections sharing a class
        or a property) collapse.
        """
        targets: dict = {}
        for (edge_name, _, _), (prop, _) in self.relationship.items():
            targets.setdefault(edge_name, set()).add(prop)
        specs: dict = {}
        for coll, spec in baseline:
            kind = "edge" if coll in EDGE_DEFS else "vertex"
            fields = [self._field(kind, f) for f in spec["fields"]]
            if any(not f for f in fields):
                continue   # indexes a dropped attribute
            name = "idx_" + "_".join(f.lstrip("_").replace(".", "_") for f in fields)
            for target in sorted(targets[coll]) if kind == "edge" else [self.collection_of[coll]]:
                known = specs.setdefault((target, name), {"type": spec["type"], "name": name, "fields": fields})
                if known["fields"] != fields:
                    raise MappingError(f"two different indexes would be named {name} on {target}")
        return [(coll, spec) for (coll, _), spec in sorted(specs.items())]

    def _field(self, kind: str, field: str) -> str:
        if field.startswith("_"):
            return field   # _from / _to
        head, dot, rest = field.partition(".")
        target = self.field_names[kind].get(head)
        if target is None:
            raise MappingError(f"indexed {kind} attribute {head!r} has no row in attributes.csv")
        return target + dot + rest if target else ""


def build_aws_dataset(seed: int, mapping: Mapping | None = None) -> tuple:
    """Pure, deterministic build: (vertices by class collection, edges by property
    collection, seed ARNs, plan). Raises MappingError if the tables don't cover the data."""
    plan = Plan(mapping or load())
    source_vertices, source_edges, seed_arns = build_dataset(seed)
    vertices = {coll: [] for coll in plan.vertex_collections}
    for coll, docs in source_vertices.items():
        vertices[plan.collection_of[coll]].extend(plan.vertex(coll, doc) for doc in docs)
    edges = {coll: [] for coll in plan.edge_defs}
    for edge_name, docs in source_edges.items():
        for doc in docs:
            prop, out = plan.edge(edge_name, doc)
            edges[prop].append(out)
    for coll, docs in {**vertices, **edges}.items():
        keys = [d["_key"] for d in docs]
        if len(keys) != len(set(keys)):
            dupes = sorted({k for k in keys if keys.count(k) > 1})
            raise MappingError(f"{coll}: the mapping puts several documents on one _key: {dupes[:3]}")
    return vertices, edges, seed_arns, plan


def main() -> int:
    ap = parser(__doc__)
    ap.add_argument("--reset", action="store_true",
                    help=f"drop an existing '{GRAPH}' graph and its collections first")
    reset = ap.parse_args().reset
    env = load_env()
    seed = int(env.get("SYNTHETIC_SEED", "42"))

    try:
        vertices, edges, seed_arns, plan = build_aws_dataset(seed)
    except MappingError as exc:
        raise SystemExit(f"cannot build the graph: {exc}") from None

    load_graph(env, aws_database_name(env), GRAPH, plan.edge_defs, vertices, edges,
               plan.index_specs(baseline_indexes()), reset)

    print(f"\nseed={seed} (SYNTHETIC_SEED): the same documents as generate_synthetic_data.py, "
          f"reshaped by ontology/aws-mapping/")
    print("planted seed ARNs (now in the `arn` attribute):")
    for k, arn in seed_arns.items():
        print(f"  {k}: {arn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
