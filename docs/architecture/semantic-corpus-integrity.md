# Semantic Corpus Digest v1

[Issue #268](https://github.com/oalangomes/fetchcore/issues/268) adds a
backend-neutral identity for the canonical facts stored in an index snapshot.
[Issue #41](https://github.com/oalangomes/fetchcore/issues/41) established
canonical delta parity. Its existing comparisons and graph edge validation
continue to protect delta calculation, recovered staging cores and graph edges.

## Reproduced gap

At `de6a653`, append a blank line after a Python definition imported from
another file, without moving Git HEAD. The raw source checksum changes, its
chunks keep their IDs and text, and an incoming graph edge carries different
target provenance. The original corpus checksum remains identical. The #265
edge comparison already rejected that graph at publication. A hydrated record
whose evidence differed while its chunk ID and checksum matched could still
pass a count and content-checksum validation.

## Identities in a snapshot

| Identity | What it identifies |
| --- | --- |
| Document content checksum | The chunk content |
| `corpus_checksum` | The existing ordered pairs of document ID and content checksum |
| `semantic_corpus_digest` | Canonical facts and proofs represented by all repository records |
| Extraction policy | Versioned semantics and compatibility class of a producer, including the native Python AST and tokenizer release |
| Indexing fingerprint | Effective acquisition configuration, extraction policies, resolution and admission |
| Extraction runtime manifest | Diagnostic versions and active extraction components reported by the current process |
| Projection fingerprint | The transformation and schema used to materialize retrieval fields |
| Embedding serializer fingerprint | The document/query serialization contract for embedding inputs |
| Embedding deployment identity | Vector provider, model, dimensions and embedding-affecting deployment settings |
| Physical generation | The collection, index or core used for a publication |

The snapshot carries the repository, branch and active revision alongside the
digest and existing fingerprints. The physical binding remains the exact
resource verified by the adapter at publication. Two generations can represent
the same facts. A matching digest neither proves that an alias points at the
right resource nor establishes vector or lookup-field integrity.

## Canonical bytes

Sort records by document ID in Unicode code-point order and reject duplicate
IDs. Hash the ASCII domain `fetchcore:semantic-corpus:v1` followed by LF.
Append each canonical record encoded as UTF-8 JSON followed by LF. JSON object
keys sort by Unicode code point, separators are compact, non-ASCII code points
remain literal, and non-finite numbers are invalid. There is no Unicode
normalization. Persist the lower-case digest as `v1:sha256:<64 hex digits>`.

Each record starts from `KnowledgeDocument.to_mapping()`. The hash covers IDs,
chunk discriminators, classifications, text and checksum, source references
and spans, stable provenance, symbols, declarations, relationships and
resolution, typed evidence, and canonical metadata. The full versioned
`SemanticEvidenceEnvelope` participates, including registered HTTP routes,
SQLAlchemy table mappings, registration and base-class anchors, source
checksums and proof coordinates. Evidence originating in another producer
contributes through the same persisted canonical contract.

The only omitted record fields are `indexed_at`, `branch`, `revision` and
`provenance.revision`. The latter two are per-document historical observation
labels and may differ between delta and rebuild. Repository, path, references,
spans, source checksums and nested proof revisions remain included. Scores,
transport timings, vectors, backend internals, cache facts and physical
resource names are outside the document mapping and the hash. Metadata
emitted by acquisition is included by default.

Evidence envelopes, declarations, documentation observations and lists in
`evidence.relations` are unordered collections of facts. Sort their complete
JSON encodings and preserve multiplicity. Preserve array order everywhere else,
including signature parameters, decorator order, heading ancestry, first-seen
lexical identifiers and nested evidence payloads such as an ordered registration
chain. A future change to these rules requires a new digest version.

## Storage, activation and rollout

- **Solr standalone.** Snapshot metadata shares the existing stored payload.
  Full rebuild preserves the real-time staged-record comparison. The store
  validates hydrated committed records and compensation. The targeted delta
  additionally checks the committed corpus. CoreAdmin SWAP reuses a stage only
  when both the semantic digest and the existing canonical comparison match.
  It verifies the published records and checks a versioned restore.
- **SolrCloud.** The collection manager validates hydrated records of the
  candidate before cutover, confirms the published generation, and verifies
  the prior generation before alias restoration. Standalone-targeted writes
  and Cloud generation validation share the same canonical digest.
- **OpenSearch and Qdrant.** Both verify the snapshot record and hydrate
  canonical records from the physical stage before activation. The alias
  must expose that validated resource and snapshot. Recovery of a prior
  versioned generation validates its stored facts before restoring its
  alias. The existing locks, vector checks and projection checks still apply.
- **GraphProjection.** The edge projection versions and configsets remain
  compatible. The serialized projection gains a digest. Publication manifest
  v2 binds that digest, including its version, and the physical knowledge
  generation to the graph generation, repository, active revision, and
  indexing and projection fingerprints. The publisher retains its independent
  canonical edge comparison. Publication and bounded serving verify both alias
  bindings independently. A stale or legacy graph is unavailable while
  ordinary lexical retrieval remains available.
- **Readiness and reconciliation.** Operational readiness reads and hashes
  the stored corpus at inspection time. Bounded retrieval does not scan the
  corpus. An unknown version or missing digest returns `rebuild_required`
  when v1 assurance is required. A valid digest that disagrees with the stored
  records yields an explicit integrity error. These are consistency checks
  under the publication writer lock and ownership rules. They are not a
  signature against an actor able to rewrite both records and their manifest.

Older readers retain the existing content checksum and schema interpretation.
Legacy snapshots can continue ordinary bounded reads and legacy content-based
no-op checks. A new publication writes both identities. To establish v1 on an
unchanged legacy corpus, rebuild explicitly into an owned compatible resource
or use the existing managed reconciliation path. To re-enable graph serving,
rebuild the graph after the knowledge generation is live. A previously verified
legacy rollback restores its original level of assurance. Projection v3
serializers, vector identities and embedding cache keys are unchanged. The
cache or persisted-vector reuse can reuse compatible inputs across publications.

## Invariants for #267

An optional producer must provide normalized declarations, relations and
versioned evidence envelopes through the existing acquisition boundary.
The effective identity, version and configuration of the producer belong in
the indexing fingerprint. Indexing and serving must bind the same authorized
composition. Bind each observation to its repository and admitted sources,
validate the producer artifact revision, and keep stable source references,
spans and checksums for declaration, registration, mounts, handler and target
proof. Preserve order where it conveys meaning. Keep invocation timestamps
and similar execution-only metadata outside the canonical facts. Ambiguous
or unsupported observations must remain explicit. Rebuild and delta with the
same composition must agree on the semantic digest, including changes to a
target or proof when text is identical.

## Verification

The [digest benchmark](../benchmarks/semantic-corpus-digest.md) describes the
reproduction and isolated comparison. Unit and adapter tests cover the
versioned wire format, evidence-only corruption, ordering, proof changes,
rollback, and graph generation mismatch.

### Optional TypeScript Language Service

Set `FETCHCORE_TYPESCRIPT_REPOSITORIES` to a comma-separated allowlist of
canonical repository IDs and `FETCHCORE_TYPESCRIPT_COMPILER` to the absolute
path of an operator-installed TypeScript `lib/typescript.js`. Pass the same
environment to index, readiness and serving processes. The framework
resolvers require the optional `fetchcore[structure]` dependencies. FetchCore resolves
Node.js on the operator's PATH. Disabled repositories keep their original
indexing composition and require neither Node.js nor TypeScript.

The compiler version, compiler bytes and bundled worker bytes form the
optional resolver identity in the existing indexing fingerprint. The
worker defines a fixed project model and receives the text snapshot already
admitted by the safe scanner. Its virtual host resolves relative imports
from those inputs. Dependency packages, repository compiler configuration,
compiler plugins, project scripts, and runtime application configuration
are outside this host. An unavailable, failed, or incompatible enabled
producer fails indexing explicitly before publication. An incompatible
snapshot fails the serving fingerprint check. For an enabled repository
on a legacy composition, activate the new fingerprint through an explicit
rebuild in an authorized index.

The TypeScript resolver validates the returned repository and revision and
checks source references, source hashes and spans against the admitted corpus.
Line positions in definition evidence start at one. Columns are zero-based
UTF-16 offsets with an exclusive end. Only unambiguous admissible definitions
with canonical declarations become graph edges. The optional resolution
replays all admitted source text on a changed snapshot, including callers with
unchanged text. The publication diff and embedding compatibility rules still
apply. Both rebuild and sync run the same semantic resolution. The replay can
cost more than source-local native incremental resolution.

When the optional compiler can identify a declaration, its link describes
the static source binding. Recognized property writes, replacements and
prototype changes in the admitted corpus can invalidate the target proof.
In that case the worker reports `observed_mutation` on the unresolved fact,
and framework resolvers receive no stable receiver from that observation.
Unknown inputs, out-of-corpus code, and runtime dispatch remain outside
this proof. Express handles known literal registrations with separate
callback and mount spans. Effective deployment URLs require ingress and
request configuration. Mongoose records supported explicit collection
bindings, with dynamic schema options, observed plugins and colliding
model registrations retained as limitations on the proof.
