# Mapping the IAM_DEMO schema onto the AWS Resource Ontology

`IAM_DEMO` uses the source system's own vocabulary: collections named
`aws_s3_bucket`, edge verbs such as `LINKED_TO`. This mapping says which term
of the [AWS Resource Ontology](https://github.com/arango-solutions-org/aws-ontology)
each collection, relationship and attribute becomes, so a graph can be built
whose schema *is* that ontology. `scripts/generate_aws_graph.py` builds that
graph from the tables (see [Generating the graph](#generating-the-graph)).

Status: **reviewed** 2026-12-26 (see [Points reviewed](#points-reviewed)), against
aws-ontology commit `7d67a17`, which is newer than the `v0.6.0` tag.
The generator follows the tables, so a change to a row changes the graph.

## Where it lives

Four tables under `ontology/aws-mapping/`. Edit them directly; they are the
source of truth.

| Table | One row per | Rows |
|---|---|---|
| `classes.csv` | vertex collection | 50 |
| `relationships.csv` | recorded from→to pair (`scripts/_schema.py`) | 171 |
| `attributes.csv` | document attribute | 60 |
| `extension.csv` | term the AWS ontology lacks | 35 |

Terms carry a prefix: `aws:` is the AWS Resource Ontology, `iamx:` is the
extension.

A fifth table is generated, not edited: `hierarchy.csv` (64 rows) holds the
ontology's class → parent links for every mapped class, up to `aws:AWSResource`
and `aws:Principal`.
`scripts/build_aws_extension.py` copies it from the ontology, so that building
the graph needs no ontology checkout, and the checks fail if it drifts from the
ontology or from `extension.csv`. The script writes it only after the checks
pass, and not at all when `--out` sends the extension elsewhere (unless
`--hierarchy-out` names a file for the table too).

## Missing terms go in an extension ontology

The AWS ontology is not edited. `ontology/iam-aws-extension.ttl` is a separate
ontology in its own namespace (`http://iam.demo/ontology/aws-ext#`) that
`owl:imports` the AWS one and declares only what is missing. Each new class is a
subclass of an AWS class and each new property takes AWS classes as its domain
and range, so the additions hang off the existing hierarchy.

The file is generated from `extension.csv`:

```bash
python scripts/build_aws_extension.py           # check the mapping, write the extension
python scripts/build_aws_extension.py --check   # check only; fail if the file is out of date
```

It needs a checkout of the AWS ontology (`AWS_ONTOLOGY_TTL`, default
`../aws-ontology/ontology/aws.ttl`) and touches no database. Use commit
`f430039` (2026-12-25) or later; the tables were checked against `7d67a17`.
Older commits, including the `v0.6.0` tag, lack `aws:Principal`, the second
parent of `aws:IAMIdentity`, so the checks fail on them. The ontology's
`owl:versionInfo` reads 0.6.0 throughout and can't tell these commits apart.
When upstream changes a parent link, the checks fail until
`build_aws_extension.py` has rewritten `hierarchy.csv`. CI's unit-test job
checks out `7d67a17` (`.github/workflows/ci.yml`) and runs these checks; its
end-to-end job has no checkout.

One rule follows from extending by import. Where an AWS property exists but is
declared for a narrower class, the extension defines its own property and does
not reuse the AWS one. `aws:dnsName`, for example, is declared for
`Route53RecordSet`; putting it on a load balancer would let a reasoner conclude
the load balancer is a record set. Adding a second `rdfs:domain` from outside
does not widen it, because several domains mean "all of them". For the same
reason an extension property may only be a sub-property of an AWS property that
declares no domain or range.

## Columns and statuses

**`classes.csv`**: `collection`, `class`, `status`, `note`

| Status | Meaning | Count |
|---|---|---|
| `name` | the AWS class has the same name (`aws_s3_bucket` → `aws:S3Bucket`) | 33 |
| `alias` | an AWS class under a different name (`aws_eni` → `aws:NetworkInterface`) | 11 |
| `merged` | several collections become one class | 0 |
| `extension` | no AWS class; defined in the extension | 6 |

**`relationships.csv`**: `edge`, `from_collection`, `to_collection`,
`subject_class`, `property`, `object_class`, `direction`, `status`, `note`

`direction` is `inverse` where the ontology states the fact the other way round
(the data says a key `SEALS` a volume; the ontology says the volume is
`encryptedWith` the key). `subject_class` and `object_class` are the classes as
the property reads, after applying the direction.

| Status | Meaning | Count |
|---|---|---|
| `exact` | an AWS property with the edge's own name (`MAY_READ` → `aws:canRead`) | 82 |
| `mapped` | an AWS property under a different name, or the inverse | 82 |
| `extension` | no AWS property; defined in the extension | 7 |

**`attributes.csv`**: `attribute`, `on` (vertex or edge), `holders` (collections,
`*` for all), `term`, `status`, `target_name` (what the attribute is called in
the mapped graph; empty when dropped), `convert` (how its value changes),
`synthetic` (does the generator produce it), `note`

`convert` is empty, or one of `epoch-ms-to-datetime` (the ontology's dates are
`xsd:dateTime`, stored as ISO 8601 UTC strings), `string-to-integer`, and
`endpoint-class` (an edge attribute that holds the collection name of one end
of the edge, which is a class name in the mapped graph).

| Status | Meaning | Count |
|---|---|---|
| `exact` | an AWS datatype property of the same name | 13 |
| `mapped` | an AWS datatype property under a different name (`resource_uid` → `aws:arn`) | 10 |
| `extension` | defined in the extension | 24 |
| `relationship` | the ontology models it as an edge to another node (`region` → `aws:belongsToRegion`); the mapped graph stores it as an attribute | 5 |
| `physical` | an edge attribute; OWL has no attributes on relationships, so it stays a storage detail | 5 |
| `drop` | source-system bookkeeping no query reads | 3 |

**`extension.csv`**: `term`, `kind` (class, object, datatype), `parent`
(superclass, or super-property), `domain`, `range`, `comment`

## What the checks guarantee

`scripts/build_aws_extension.py` and the tests in
`scripts/test_aws_mapping.py` fail unless:

- every collection and every one of the 171 recorded pairs has exactly one row,
  and no row names a pair the data does not have;
- every `aws:` term exists in the AWS ontology as the right kind of thing, and
  every `iamx:` term is defined in `extension.csv` and used;
- every use of a property fits its declared domain and range, following the
  class hierarchy (171 of 171 pairs fit);
- every attribute's property is declared for every class that holds it;
- no extension term duplicates an AWS term that would have fitted;
- no two source pairs land on the same subject, property and object;
- no two attributes would be stored under one name on the same collection, and
  no two terms would share a collection name;
- no dropped attribute is read by a query;
- `ontology/iam-aws-extension.ttl` is what the tables produce;
- `hierarchy.csv` states exactly the ontology's parent links for the mapped
  classes, without duplicates or cycles.

The ontology checks are skipped where there is no AWS ontology checkout.

## What the mapped graph looks like

The 20 edge verbs become 30 properties. `LINKED_TO`, the vaguest verb, splits
into 12 (`hasInstanceProfile`, `hasExecutionRole`, `hasTaskDefinition`, …), and
`SEALS` folds into `encryptedWith`. An edge definition per property would
allow 249 subject→object combinations against the 171 real pairs; the current
graph's definitions allow 436.

## Generating the graph

```bash
python scripts/generate_aws_graph.py            # builds graph IAM_AWS in database IAM_AWS
python scripts/generate_aws_graph.py --reset    # drops and rebuilds it
python scripts/teardown_aws_graph.py            # drops the graph and its collections
```

The target database is `ARANGO_AWS_DATABASE` (default `IAM_AWS`), created if
missing. The application database is not touched, and the generator needs
neither it nor an AWS ontology checkout: it reads only the tables.

It takes the documents `generate_synthetic_data.py` produces for the same
`SYNTHETIC_SEED` and reshapes them:

- **Vertices**: one collection per class, named after it (`S3Bucket`,
  `IAMRole`, `ClassicLoadBalancer`): 50 collections, as in the source.
- **Edges**: one collection per property (`canRead`, `hasExecutionRole`): 30.
  An `inverse` row turns the edge round, so every `encryptedWith` edge runs
  from the resource to its key whichever way the source stated it.
- **Attributes**: renamed to `target_name`, converted per `convert`, dropped
  where the table says so. `sourceClass` / `destinationClass` on each edge hold
  the class names of its ends.
- **Class hierarchy**: every vertex carries `classes`, its class followed by
  that class's ancestors, nearest first: `["S3Bucket", "StorageResource",
  "AWSResource"]`. The 50 classes have 15 superclasses, up to five levels. The
  list stops at `AWSResource`: its own parent, `prov:Entity`, belongs to another
  vocabulary. A class with two parents lists both, level by level: users, groups
  and roles are an `IdentityResource` and a `Principal`, so a role carries
  `["IAMRole", "IAMEntity", "IAMIdentity", "IdentityResource", "Principal",
  "AWSResource"]`. `Principal` is a root of its own, because upstream it also
  covers principals that are not AWS resources, such as a service or the public. A superclass can then stand in for a list of collections:
  `FILTER "ComputeResource" IN v.classes` on the vertices a traversal reaches.
- **`_key`s are unchanged**, so any vertex or edge can be compared between the
  two graphs directly.
- **Indexes**: the source graph's baseline indexes, on the mapped collections
  and field names (the vertex-centric indexes of `HAS_ACCESS` are on
  `hasEffectiveAccess` as `[_from, destinationClass]` / `[_to, sourceClass]`).

The generator refuses to run if the tables are inconsistent, and stops with the
offending name if the data holds an attribute or a pair the tables do not cover.

Verified by `scripts/test_generate_aws_graph.py` (no database) and
`tests/e2e/test_aws_graph.py`: the mapped graph holds the same 784 vertices and
579 edges; a scan of its edges finds exactly the 171 mapped pairs; and the q03
and q05 scenarios, asked in each vocabulary, return the same keys.

## Querying the graph

The 13 queries of `queries/pg/` are ported in [`queries/aws/`](../queries/aws/),
one file per source query under the same name.
[`queries/aws/RESULTS.md`](../queries/aws/RESULTS.md) lists what changed in each.

```bash
python scripts/eval_indexes.py --suite aws    # read-only: explain plan + row count per query
```

- **Same answers.** `tests/e2e/test_aws_graph.py` runs both suites, translates
  the source rows through the tables, and compares them vertex by vertex and
  edge by edge.
- **Fewer class filters.** A query on the source graph says which of
  `LINKED_TO`' 15 relationships it means with `target_kind`. Here the
  property name says it, so the filter stays only where a property has several
  target classes.
- **`inverse` rows change a traversal's direction.** q09 follows every edge into
  a role; a policy attachment, a node group and VPC membership now point the other
  way, so the query follows `hasPolicyAttachment`, `hasNodeGroup` and
  `belongsToVPC` `OUTBOUND`.
  `INBOUND` on the whole `IAM_AWS` graph would return 82 rows instead of 91.
- **"Who has access?" needs four properties.** `hasEffectiveAccess` does not
  include every `canRead`, `canWrite` or `canManagePermissions` edge (see
  [point 5](#points-reviewed)). To find everyone with any kind of access, name
  all four:
  `FOR p IN 1..1 INBOUND bucket hasEffectiveAccess, canRead, canWrite, canManagePermissions`.
- **Tied to the tables.** `scripts/test_aws_queries.py` checks, without a
  database, that the queries use only mapped names, that each `WITH` clause
  lists what its traversals can reach, and that q09's property list and
  directions are the ones the tables imply.

The Visualizer assets (theme, saved queries, canvas actions) are installed for
`IAM_AWS` with `--suite aws`; the theme's colours and icons are carried over
through the tables. See [`visualizer.md`](visualizer.md#the-same-assets-for-iam_aws-aws-ontology-vocabulary).

## Comparing a schema analysis with the ontology

The point of this graph is that a schema read back from the database lines up
with the ontology. `scripts/compare_schema_analysis.py` checks that: it runs
[arango-schema-analyzer](https://github.com/arango-solutions-org/arango-schema-analyzer)
against `IAM_AWS` (read-only) and compares its output with the tables and the
ontology. The report is [`aws-schema-comparison.md`](aws-schema-comparison.md).

```bash
python scripts/compare_schema_analysis.py --out docs/aws-schema-comparison.md
```

It exits 1 on any *unexpected* difference: a class without an entity, a
relationship end the data does not have, an attribute outside the mapping, a
vertex whose `classes` list is not the one the ontology implies. On the
synthetic graph there are none.

What matches:

| | Ontology and mapping | Analyzer |
|---|---|---|
| Classes with data | 50 | 50 entities, same names |
| Properties | 30 | 30 relationships, one per edge collection |
| Relationship ends | 60 | 30 named exactly |
| Vertex attributes | 15 in the synthetic data | 15, on the classes the mapping allows |

What differs, and why (the report gives the detail):

1. **The hierarchy is stored but not recovered.** All 64 parent links are in the
   data, in `classes`. The analyzer reports the attribute and does not read it
   as a hierarchy: it proposes subclass links only from a type field inside one
   collection, from labels on some documents of a collection, or from one
   collection's keys being contained in another's.
2. **30 relationship ends come back as `Any`.** The analyzer names one entity per
   end. With the stored hierarchy those ends have a name: `canAssumeRole` runs
   from `IAMEntity` (the ontology's domain), `hasEffectiveAccess` from
   `IAMEntity` to `AWSResource`. For 13 of the 30 that is exactly the class the
   ontology declares, 5 are narrower, and 12 meet a domain or range that the
   ontology leaves open.
3. **Three attributes are relationships in the ontology**: `region`, `tags`,
   `kmsMasterKeyId` (see `attributes.csv`, status `relationship`).
4. **Five attributes sit on edges**, which OWL cannot express.
5. **Datatypes are not inferred** without a language model: every attribute is
   reported as `string`.
6. **Relationship names are in capitals** in the analyzer's conceptual schema;
   its physical mapping keeps the property name.
7. **152 classes and 169 object properties of the ontology have no data.**

The committed report was made with the analyzer the optional requirements
install (0.17.0). Two other runs on 2026-12-20, against the same database:

- **Analyzer 0.22.0** (source checkout on `PYTHONPATH`): the same result, and it
  also marks `classes` as multi-valued on all 48 entities.
- **Analyzer 0.22.0 with `--discover-taxonomy`** (needs the
  `conceptual-taxonomy` package): it groups classes by the attributes they share
  and proposes two abstract classes under names of its own. `ClassByArn`
  gathers all 48 classes, the same ones as `AWSResource`. The other,
  `ClassByIsPubliclyAccessible`, gathers `EC2Instance`, `LambdaFunction` and
  `S3Bucket`, a group the ontology has no class for. So it finds the root by
  membership and none of the other superclasses. (Both runs predate
  `Principal` and the three inline-policy subclasses, hence 48 classes.)

## Points reviewed

These are judgment calls, not facts from the data. All ten were reviewed on
2026-12-26; points 1, 3, 5 and 8 were decided or changed then.

1. **`aws_account_admin` → `iamx:AccountAdmin`**, placed under
   `aws:IdentityResource`, with `FRONTED_BY` → `iamx:proxiedBy`. AWS has no such
   thing, so it belongs in the extension ontology, which imports the AWS one. The
   source uses the collection for an account's root user and for an unnamed
   stand-in for outside administrators, which is what roles are proxied by. That
   reading comes from the data; the owner of the source has not confirmed it. If
   it is someone who holds access, rather than a resource, `aws:Principal` would
   fit as a parent too.
2. **Load balancers**: two extension subclasses of `aws:EC2LoadBalancer` keep
   classic and v2 apart. The alternative is one class with a type attribute.
3. **Inline policies**: three extension subclasses of `aws:InlinePolicy` keep a
   group's, a role's and a user's apart. One merged class would rely on the
   `hasPolicy` edge to say which kind it is, and not every inline policy has one.
   `FILTER "InlinePolicy" IN v.classes` still finds all three.
4. **`aws_iam_policy` → `aws:CustomerManagedPolicy`**, not the broader
   `aws:IAMPolicy`, because AWS-managed policies have their own collection.
5. **`HAS_ACCESS` → `aws:hasEffectiveAccess`**, the parent of `canRead` and
   `canWrite`. Most of the demo queries traverse this edge. In the ontology a
   `canRead`, `canWrite` or `canManagePermissions` implies `hasEffectiveAccess`,
   and it advises recording both. The source does not, and the mapped graph
   keeps the source's edges as they are: adding the implied ones would end the
   edge-by-edge comparison of the two graphs. **A query on `hasEffectiveAccess`
   alone can therefore miss a principal that can read or write.**
6. **Snapshots**: `BOUND_TO` and `LINKED_TO` from a snapshot to its source
   become `aws:createdFrom`, a reading of the data, not its literal verb.
7. **`aws_sqs_queue` → `aws_sqs_queue`** is read as a dead-letter redrive
   (`aws:sendsToQueue`).
8. **Generic properties**: `aws:attachedTo`, `aws:contains`, `aws:dependsOn` and
   `aws:uses` are used where nothing more specific exists. They are what keeps
   the mapped graph's definition looser than the data. VPC membership is not one
   of them: `VPC CONTAINS x` becomes `x belongsToVPC VPC`, as a route table's
   link to its VPC already did, so the fact is stated one way for all 12 classes.
9. **Relationships stored as attributes**: `region`, `tags` and
   `kms_master_key_id` are edges to other nodes in the ontology. The mapped
   graph keeps them as attributes: the queries read them that way, and an edge
   from every resource to a handful of region nodes would only create
   supernodes. They are the attributes a schema analysis will report that the
   ontology does not list as datatype properties.
10. **The namespace** `http://iam.demo/ontology/aws-ext#` is a placeholder; it is
    one constant in `scripts/_aws_mapping.py`.
