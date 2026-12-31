# Schema analysis of IAM_AWS compared with the AWS ontology

Generated 2026-12-26 by `scripts/compare_schema_analysis.py` from graph `IAM_AWS` in database `IAM_AWS`, analysed with arango-schema-analyzer 0.17.0 (collection-per-entity mode, no language model). Regenerate it instead of editing it.

The database and the ontology agree. Every difference below is expected.

## Summary

| What | Ontology and mapping | Analyzer | Result |
|---|---|---|---|
| Classes with data | 50 | 50 entities | 50 match by name |
| Parent links | 64 (15 superclasses, up to 5 levels) | 0 proposed | stored on 50 of 50 classes; 0 recovered |
| Properties (relationships) | 30 | 30 relationships | 30 match by edge collection |
| Relationship ends | 60 | 30 named, 30 `Any` | 30 exact |
| Vertex attributes | 15 distinct | 15 | 7 AWS datatype properties, 5 extension, 3 relationships |

## Expected differences

1. **The analyzer recovers 0 of the 64 parent links by name.** The links are in the data: every vertex lists its class and ancestors in `classes`. The analyzer reports that attribute on 50 of 50 entities and marks it multi-valued on 0, but it does not read a list of classes as a hierarchy. It proposes subclass links only from a type field inside one collection, from labels carried by some documents of a collection, or from one collection's keys being contained in another's.
2. **30 relationship names are spelled differently.** The analyzer writes a relationship type in capitals (`HASEFFECTIVEACCESS`). Its physical mapping keeps the edge collection name, which is the ontology's property name, so every relationship still pairs with its property.
3. **30 relationship ends are reported as `Any`.** The analyzer names one entity per end; where several classes share an end it says `Any`. The stored hierarchy names what those classes have in common: of the 30 ends, 13 are exactly the class the ontology declares, 5 are narrower than it, and 12 meet a domain or range that is a union or is not declared. The pairs themselves (171 of them) are not in the analyzer's output either.
4. **3 attributes are relationships in the ontology.** `kmsMasterKeyId` (aws:encryptedWith), `region` (aws:belongsToRegion), `tags` (aws:hasTag). The ontology links a resource to a node there; this graph keeps the value on the vertex, because an edge from every resource to a handful of region or tag nodes would only create hubs. Recorded in attributes.csv with status `relationship`.
5. **5 attributes sit on edges.** `destinationClass`, `lastModifiedDate`, `tenantId`, `sourceClass`, `isRetired`. OWL has no attributes on relationships, so these have no counterpart in the ontology. `sourceClass` and `destinationClass` repeat the class of each end for the vertex-centric indexes.
6. **Datatypes are not inferred.** Without a language model the analyzer reports every attribute as `string`. The ontology gives 9 of the 12 datatype properties in use a different range (boolean, integer, dateTime).
7. **152 ontology classes and 169 object properties have no data.** The ontology and its extension define 217 classes and 199 object properties. The source data covers 50 collections; a schema read from a database can only show what is stored.

## Class hierarchy

Stored: every vertex carries `classes`, its class followed by that class's ancestors, nearest first. All documents of a collection carry the same list, and 50 of 50 collections carry the list the ontology implies.

Superclasses (15): AWSResource, ComputeResource, DatabaseResource, EC2LoadBalancer, IAMEntity, IAMIdentity, IAMPolicy, IdentityResource, InlinePolicy, IntegrationResource, ManagedPolicy, NetworkingResource, Principal, SecurityResource, StorageResource.

## Relationships against domain and range

For each property: the ends the analyzer names, what the data holds (one class, or the nearest class the stored hierarchy gives the classes at that end), and what the ontology declares.

| Property | Analyzer | Data, through the stored hierarchy | Ontology domain → range |
|---|---|---|---|
| `attachedTo` | Any → Any | AWSResource (6 classes) → AWSResource (6 classes) | AWSResource → AWSResource |
| `belongsToVPC` | Any → VPC | AWSResource (12 classes) → VPC | AWSResource → VPC |
| `canAssumeRole` | Any → IAMRole | IAMEntity (2 classes) → IAMRole | IAMEntity → IAMRole |
| `canManagePermissions` | Any → Any | IAMEntity (2 classes) → AWSResource (11 classes) | not declared → not declared |
| `canRead` | Any → Any | IAMEntity (2 classes) → AWSResource (12 classes) | not declared → not declared |
| `canWrite` | Any → Any | IAMEntity (2 classes) → AWSResource (14 classes) | not declared → not declared |
| `contains` | Any → Any | AWSResource (4 classes) → AWSResource (9 classes) | not declared → not declared |
| `controls` | EC2SecurityGroup → Any | EC2SecurityGroup → AWSResource (4 classes) | not declared → not declared |
| `createdFrom` | Any → Any | StorageResource (2 classes) → AWSResource (2 classes) | AWSResource → AWSResource |
| `dependsOn` | AutoScalingGroup → Subnet | AutoScalingGroup → Subnet | not declared → not declared |
| `encryptedWith` | Any → KMSKey | AWSResource (8 classes) → KMSKey | AWSResource → KMSKey |
| `hasEffectiveAccess` | Any → Any | IAMEntity (2 classes) → AWSResource (12 classes) | Principal → AWSResource |
| `hasExecutionRole` | Any → IAMRole | ComputeResource (4 classes) → IAMRole | AWSResource → IAMRole |
| `hasInstanceProfile` | EC2Instance → IAMInstanceProfile | EC2Instance → IAMInstanceProfile | EC2Instance → IAMInstanceProfile |
| `hasNodeGroup` | EKSCluster → EKSNodeGroup | EKSCluster → EKSNodeGroup | EKSCluster → EKSNodeGroup |
| `hasPolicy` | Any → Any | IAMIdentity (3 classes) → InlinePolicy (3 classes) | not declared → IAMPolicy |
| `hasPolicyAttachment` | Any → Any | IAMIdentity (3 classes) → ManagedPolicy (2 classes) | IAMIdentity → IAMPolicy |
| `hasRole` | IAMInstanceProfile → IAMRole | IAMInstanceProfile → IAMRole | IAMInstanceProfile → IAMRole |
| `hasSecurityGroupRule` | EC2SecurityGroup → SecurityGroupRule | EC2SecurityGroup → SecurityGroupRule | EC2SecurityGroup → SecurityGroupRule |
| `hasTaskDefinition` | ECSService → ECSTaskDefinition | ECSService → ECSTaskDefinition | ECSService → ECSTaskDefinition |
| `hasTaskExecutionRole` | ECSTaskDefinition → IAMRole | ECSTaskDefinition → IAMRole | ECSTaskDefinition → IAMRole |
| `loadBalances` | Any → Any | EC2LoadBalancer (2 classes) → AWSResource (2 classes) | EC2LoadBalancer → AWSResource |
| `logsTo` | ELBv2LoadBalancer → S3Bucket | ELBv2LoadBalancer → S3Bucket | AWSResource → S3Bucket |
| `proxiedBy` | IAMRole → AccountAdmin | IAMRole → AccountAdmin | IAMRole → AccountAdmin |
| `routesTrafficThrough` | RouteTable → Any | RouteTable → AWSResource (6 classes) | RouteTable → AWSResource |
| `runsOn` | Any → Any | ComputeResource (2 classes) → ComputeResource (2 classes) | ComputeResource → ComputeResource |
| `sendsToQueue` | SQSQueue → SQSQueue | SQSQueue → SQSQueue | AWSResource → SQSQueue |
| `targetKeyId` | KMSAlias → KMSKey | KMSAlias → KMSKey | KMSAlias → KMSKey |
| `trusts` | IAMRole → IAMRole | IAMRole → IAMRole | IAMRole → IAMEntity |
| `uses` | Any → Any | ComputeResource (2 classes) → ComputeResource (2 classes) | not declared → not declared |

## Attributes

- AWS datatype properties (7): `arn`, `creationDate`, `encrypted`, `isAdministrator`, `isPubliclyAccessible`, `lastModifiedDate`, `resourceName`
- Extension datatype properties (5): `defaultEncryptionType`, `recordState`, `tenantId`, `sensitiveData`, `isRetired`
- Relationships in the ontology (3): `kmsMasterKeyId`, `region`, `tags`
- On edges (5): `destinationClass`, `lastModifiedDate`, `tenantId`, `sourceClass`, `isRetired`
- Plus `classes` on every vertex (the hierarchy above).

## Unexpected differences

None.
