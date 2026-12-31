# OWL Ontology & PGT Upload (FR-7)

Generated 2026-07-09 from the `IAM_DEMO` schema of the original dataset. The
synthetic graph has the same classes and relationships, so
`python scripts/build_ontology.py --out /tmp/iam.owl` against it reproduces the
same 50 classes / 20 properties. The sampled datatype properties differ, because
the generator omits unused bookkeeping attributes.

## Generator (updated 2026-07-15): inventory now via arango-schema-analyzer
The class/relationship **inventory + physical-mapping metadata** is now generated
by [`arango-schema-analyzer`](https://github.com/arango-solutions-org/arango-schema-analyzer)
(`pip install -r requirements-optional.txt`) in its **collection-per-entity mode**
(deterministic, no LLM), rather than hand-derived. That mode was added to the
analyzer specifically for this project: its auto heuristic mis-modelled this
pure-PG schema (737 value-classes at confidence 0.1, because a uniform `type`
field pushed it to treat attributes like `region` as type discriminators).
`build_ontology.py` cross-checks the
analyzer inventory 1:1 against the live graph (falls back to live edge
definitions with a warning on any mismatch) and layers the enrichments the
analyzer does not provide: **`owl:unionOf` domain/range** (the analyzer collapses
multi-endpoint edges to a top type), sampled **datatype properties**, and the
**AWS Resource Ontology `subClassOf` alignment**. Each class also carries a
`mappingStyle` annotation (`COLLECTION`) from the analyzer. Verified 2026-07-15:
50 classes / 20 relationships, 1:1 match with the live graph.

## FR-7.1/7.2 — the ontology (`ontology/iam-ontology.owl`)
`scripts/build_ontology.py` emits OWL (RDF/XML), verified to parse with rdflib:
- **50 `owl:Class`** — one per `IAM_DEMO` vertex collection.
- **20 `owl:ObjectProperty`** — one per edge collection, with `rdfs:domain` /
  `rdfs:range` naming the collections its edges connect (`owl:unionOf` when a property
  spans multiple classes, e.g. `HAS_ACCESS` domain = {aws_iam_role, aws_iam_user}).
- **171 endpoint pairs as `owl:allValuesFrom` restrictions** (added 2026-12-19).
  Domain and range are two independent lists, so on their own they allow every
  source-to-target combination: 434, where the data uses 171 (`LINKED_TO`: 120
  allowed, 15 real; see [`schema-analysis.md`](schema-analysis.md)). Each source
  class whose targets are narrower than the property's range therefore carries
  `rdfs:subClassOf [ owl:onProperty iam:<EDGE> ; owl:allValuesFrom <its targets> ]`,
  for example `aws_ec2_instance` → `LINKED_TO` only `aws_iam_instance_profile`.
  There are **40 restrictions**; a source that reaches the whole range needs none.
  To read the pairs back: each class in a property's domain points at its
  restriction's targets, or at the whole range if it has no restriction
  (`endpoint_pairs_from_ontology` in `scripts/build_ontology.py`; the build runs
  it on the written file and fails if the result isn't the 171 pairs).
  The pairs come from `scripts/_schema.py`. `--observe-pairs` scans the data
  instead and reports differences; a graph whose edge definitions don't fit the
  record gets every combination, with a warning.
- **`implementedByCollection` annotation** on every class/property, tying it to its
  ArangoDB collection — this is what makes the ontology traceable 1:1 to the graph.
- Neutral base IRI `http://iam.demo/ontology#`; attribute names only, no data values.
- Optional cross-check (`--crosscheck-xlsx PATH`): compares the edge types against
  the UPPER_SNAKE_CASE names in a spreadsheet you supply, and records the result
  as an ontology comment.

### Class hierarchy via AWS Resource Ontology alignment (added 2026-07-14)
The property-graph schema is flat (collections carry no is-a facts), so the
original T-Box had no `rdfs:subClassOf`. The build now adds hierarchy as an
**explicit alignment layer**: each IAM class is asserted `rdfs:subClassOf` its
counterpart in the hand-curated **AWS Resource Ontology** (sibling checkout
`../aws-ontology/ontology/aws.ttl`, overridable via `AWS_ONTOLOGY_TTL`; build
degrades gracefully to flat with a warning when absent). The committed files
are aligned to aws-ontology commit `7d67a17` (2026-12-25). Its
`owl:versionInfo` still reads 0.6.0, but it is newer than the `v0.6.0` tag. The
build follows every parent of a class, so `IAMIdentity` is both an
`IdentityResource` and a `Principal`. On 2026-12-26 only this alignment layer of
the committed file was refreshed; the rest is still the 2026-12-19 build from
the original dataset.
- **49/50 IAM classes bridged** (auto name-normalization, e.g. `aws_s3_bucket` →
  `:S3Bucket`, plus ~15 explicit aliases like `aws_eni` → `:NetworkInterface`).
  Unmatched and left flat: `aws_account_admin` (no counterpart; flagged in an
  ontology comment, not guessed).
- **58 AWS classes imported** (bridge targets + their transitive category
  superclasses: `StorageResource`, `ComputeResource`, `NetworkingResource`,
  `SecurityResource`, `IdentityResource`, … up to `AWSResource`/`Entity`, and
  `Principal`), **107 `subClassOf` assertions** total (v0.6.0 added the
  `IAMIdentity` → `IAMEntity` layer above `IAMUser`/`IAMRole`; against v0.4.0 it
  was 55 and 103).
- The IAM classes keep their 1:1 `implementedByCollection` traceability; the
  hierarchy rides on top rather than replacing the faithful schema layer.

### Datatype properties (added 2026-07-14)
A property graph has no attribute schema, so `owl:DatatypeProperty` facts are
**derived by sampling live documents** (200 per vertex collection,
`add_datatype_properties` in `scripts/build_ontology.py`):
- **54 datatype properties**, each with `rdfs:label`, an observed-on-N-of-50
  comment, an xsd range inferred from sampled values (`integer` when all
  sampled numbers are integral, else `double`; `boolean`; `string`), and a
  domain by holder count: 1 collection → that class; a few → `owl:unionOf`;
  near-universal (≥26, e.g. `tenant_id`, `create_time`) → `aws:AWSResource` from
  the alignment layer, so they're *inherited* rather than repeated 50 times.
- **Excluded on request**: `--exclude-attributes REGEX` leaves out bookkeeping
  attributes a source system adds ("Attributes the queries don't use" in
  [`schema-analysis.md`](schema-analysis.md)); the synthetic graph has none.
  Non-scalar attributes (`tags`, `private_ip_addresses`) are skipped and
  recorded in an ontology comment.
- In PGT, datatype properties land in the `Property` collection with a `type`
  edge to the `DatatypeProperty` class node (object properties → 
  `ObjectProperty`), and xsd types appear as `Class` docs — which is why the
  panel schema-map queries filter by property kind.

## FR-7.3 — PGT upload (`scripts/upload_ontology_pgt.py`)
Uploaded via ArangoRDF `rdf_to_arangodb_by_pgt` into the graph `IAM_ONTOLOGY`.

**Target = a dedicated `IAM_ONTOLOGY` *database* (`ARANGO_ONTOLOGY_DATABASE`),
not the application database.**
PGT names collections from RDF types — `Class`, `Property`, `Ontology`, `type`,
`domain`, `range`, `unionOf` (+ `IAM_ONTOLOGY_UnknownResource`). Those generic
names would collide with / pollute the *shared* `IAM` database, so the ontology
lives in its own database, with its own named graph separate from `IAM_DEMO`.
That is strictly safer on a shared cluster. Teardown is a single database drop
(`scripts/teardown_ontology_pgt.py`), so reversal cannot affect `IAM` or other
tenants.

**Dedup (FR-7.3 "avoid duplicate generic-vs-typed edges"):** not required here.
That hazard is for A-Box/instance loads mixing a generic bridge edge with a typed
one; this is a pure T-Box (schema) load and PGT emits only typed structural edges
(`domain`/`range`/`type`/`unionOf`) — verified, no generic bridge edge created.

### Verification (FR-7 acceptance — all met)
- `.owl` parses with rdflib ✓
- PGT graph `IAM_ONTOLOGY` exists and is queryable ✓
- **50/50** named `owl:Class` present, and each one's `implementedByCollection`
  matches a collection that **actually exists live in the `IAM` database** (1:1) ✓
- 20 object properties · 20 `domain` edges · 20 `range` edges ✓
- The **171 endpoint pairs** read back out of the uploaded graph (domain members ×
  restriction targets, or the whole range where a class has no restriction) equal
  `scripts/_schema.py` exactly ✓ (2026-12-19)

Collections in `IAM_ONTOLOGY` (uploading the committed file to a fresh server,
2026-12-26): `Class` (206 = 50 IAM + 58 AWS Resource Ontology + 40 anonymous
restrictions + anonymous unions + xsd and OWL types), `Property` (85),
`Ontology` (1), `type` (274),
`domain` (74), `range` (74), `subClassOf` (147 = 107 hierarchy + 40 to
restrictions), `unionOf` (293), `onProperty` (40), `allValuesFrom` (40),
`IAM_ONTOLOGY_UnknownResource` (0). Each restriction is an anonymous `Class`
document typed `Restriction`. Before the restrictions were added (2026-07-14
state): `Class` 143, `Property` 83, `type` 212, `subClassOf` 103, `unionOf` 170, and no `onProperty` /
`allValuesFrom`.
Re-uploads use `overwrite_graph=True` against the existing database, so the
visualizer assets (theme, saved queries, viewpoint) survive rebuilds.

## Visualizer theme (added 2026-07-13)
`scripts/install_ontology_theme.py` installs theme **"IAM Ontology"** in the
IAM_ONTOLOGY database's `_graphThemeStore` (isDefault: false — select it via
the Legend). To view: in the Graph Visualizer switch the **database** to
`IAM_ONTOLOGY`, open graph `IAM_ONTOLOGY`, pick the theme.
- Nodes: Class = Arango green cube, Property = charcoal link, Ontology = brand
  green shapes, UnknownResource = muted gray warning. Labels from `_label`
  (PGT's RDF local name; anonymous `owl:unionOf` classes are unlabeled by design).
- Edges: `domain` green / `range` charcoal (the Property→Class semantics),
  `type`/`unionOf` muted thin (structural plumbing).
- Teardown: `scripts/teardown_ontology_theme.py` (removes exactly the one theme
  doc; reversibility verified by a remove+reinstall cycle).

## Visualizer saved queries (added 2026-07-13)
`scripts/install_ontology_queries.py` installs 7 edge-returning queries in the
IAM_ONTOLOGY database's `_queries` (keys `iam_ont_q01..q07`), linked to the
viewpoint via `_viewpointQueries`. Each is execution-verified (edge-shaped,
non-empty) before being saved:

Edge counts for the committed file (2026-12-26):

| Key | Query | Edges |
|---|---|---|
| iam_ont_q01 | Schema map (domain & range) | 40 |
| iam_ont_q02 | Full schema map (objects + attributes) | 318 |
| iam_ont_q03 | Which properties can point at S3 buckets? | 9 |
| iam_ont_q04 | What can an IAM role do? | 14 |
| iam_ont_q05 | Property profile: MAY_ASSUME | 4 |
| iam_ont_q06 | Class hierarchy (subClassOf) | 107 |
| iam_ont_q07 | Attributes of S3 buckets (incl. inherited) | 37 |

(q01/q04 filter to ObjectProperty-typed sources so the object-relationship maps
stay uncluttered now that attribute `domain`/`range` edges exist; q02 is the
*full* map and deliberately includes datatype properties with their xsd-type
ranges; q07 walks the `subClassOf` chain so inherited broad-domain attributes
appear too.)

q06 and q07 skip `subClassOf` edges that lead to a restriction node: those carry
endpoint pairs, not ancestry. The theme draws `onProperty` / `allValuesFrom` in
the domain / range colors, thinner. q02 likewise leaves out the 123 `unionOf`
edges of unions that only a restriction points at; they would be drawn attached
to nothing.

`unionOf` edges run anonymous-union-class → member-class, so q03/q04 check
domain/range edges hitting the class directly AND via a union class. Exemplar
literals (`aws_s3_bucket`, `aws_iam_role`, `MAY_ASSUME`) are inlined for
panel-editing rather than bind variables.
- Teardown: `scripts/teardown_ontology_queries.py` (reversibility verified).

## Reproduce / reverse
```
pip install -r requirements.txt
pip install -r requirements-optional.txt     # optional: arango-schema-analyzer inventory
python scripts/build_ontology.py             # regenerate the .owl from live schema
python scripts/upload_ontology_pgt.py        # create IAM_ONTOLOGY db + PGT graph
python scripts/install_ontology_theme.py     # visualizer theme for the PGT graph
python scripts/install_ontology_queries.py   # the 7 saved queries
python scripts/teardown_ontology_queries.py  # remove just the queries
python scripts/teardown_ontology_theme.py    # remove just the theme
python scripts/teardown_ontology_pgt.py      # drop the whole IAM_ONTOLOGY db
```

`build_ontology.py` overwrites `ontology/iam-ontology.owl` by default. On the
synthetic graph it samples 14 datatype properties instead of the committed
file's 54, so use `--out` to compare without replacing it. Every count above
for the uploaded graph comes from uploading the committed file, and it
reproduces on a fresh server.

