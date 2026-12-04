# GraphProjection v1

FetchCore derives a separate, rebuildable structural projection from canonical
`KnowledgeDocument` evidence. It does not infer a link from text, names, scores,
or Solr responses. A graph record is one `SemanticRelationEvidence` with
`resolution` of `resolved` or `exact-unique`, an explicit target identity, and
a target document containing that declaration in the same repository revision.
The projector checks target source reference and path against the canonical
document. A missing target after removal or rename is excluded. Other
observations stay in canonical knowledge for `get_related`.

The logical contract is `GraphEdge` and `GraphProjection` in
`src/fetchcore/knowledge/graph_projection.py`. Edge IDs hash the complete
observation, including repository, revision, document IDs, checksums, source
line, relation kind and target identity. Input order and identical duplicate
observations do not affect the serialized artifact. Different source lines or
evidence remain separate records. The projection fingerprint includes its
version, semantic revision, and edge fields; it is separate from Projection v3.

The SolrCloud adapter persists edge documents and one manifest in a distinct
physical collection using `fetchcore-graph-v1`. Its explicit schema has no
content body or embedding field. Indexed exact fields support source or target
adjacency queries; `canonical_payload` preserves the complete edge. Reads
verify the schema and every indexed field against the payload and reject
incompatible version, fingerprint or scope. The graph collection is a
projection, never a source of canonical truth.

## Extraction coverage at this boundary

The current canonical model can supply declarations, source references,
imports, observed calls/references/tests, and semantic relations resolved by
the existing extractor. Projectable links require both canonical identities
and exact target documents. File-owned import observations may use their
canonical source reference as source identity. Unresolved, ambiguous,
unsupported and merely observed relations are not navigable. Route,
persistence, event and test-flow maps are only as complete as the current
extractors and their exact resolution; GraphProjection does not add those
facts. `ExtractionCapabilities` and structural coverage must accompany map
responses so missing extraction is distinguishable from a verified absence.

## M1 verification

`tests/unit/knowledge/test_graph_projection.py` covers input order, parallel
observations, duplicate observations, revision and checksum changes, source
line shifts, repository identity, cycles, homonyms, target rename and
incompatible fingerprints. `tests/integration/test_graph_store_live.py`
creates and cleans up a uniquely named two-shard collection on an explicitly
disposable SolrCloud, verifies the packaged schema, rejects a changed field
type, and round-trips a three-edge fixture including two call sites between
the same symbols. It requires `FETCHCORE_GRAPH_TEST_SOLR_URL` and a preloaded
`fetchcore-graph-v1` configset; it is skipped otherwise.

## Publication and serving

`GraphPublicationService` stages a complete physical graph collection while
holding the existing knowledge writer lock. Its versioned manifest binds the
exact physical knowledge generation and snapshot identity. Only one graph
alias changes at activation. The reader pins physical names, checks graph and
knowledge aliases and manifest before and after reading, and rejects an absent,
stale or incompatible graph. A knowledge-only sync leaves ordinary retrieval
working and causes graph navigation to fail closed until an explicit graph
rebuild. See [ADR-0007](../adr/ADR-0007-bounded-graph-projection-publication.md).

`index graph-rebuild REPOSITORY` is the explicit full rebuild. It re-extracts
canonical knowledge from the registered source and publishes only if its
revision, corpus checksum and indexing fingerprint equal the active knowledge
snapshot. `index graph-status REPOSITORY` is read-only. Staging failures retain
the previous alias; unconfirmed activation and orphan locks require operator
inspection. The publisher does not automatically delete retained generations.

## Bounded knowledge map

`navigate_graph` in the application boundary accepts an exact canonical symbol
seed, optional exact target, direction, relation types, depth (one to three)
and explicit budgets. It
executes bounded exact adjacency queries, then checks each edge against
canonical source and target documents. The response contains entities, edges,
observation-specific paths, inconclusive observations, extraction coverage,
consumed budgets, diagnostics and generation identity. SDK, CLI and MCP expose
the same mapping; `get_related` remains the independent one-hop operation.
The map is evidence of static source relations, not proof of runtime execution
or consumer satisfaction.

## Typed route and persistence maps

Projection v2 uses the same edge fields, SolrCloud configset, manifest and
bounded traversal. A corpus with registered routes or declarative table
mappings uses the v2 fingerprint. Symbol-only projection v1 remains readable.
Stable declaration IDs and graph edge IDs retain their original formats.

The FastAPI knowledge pack activates on a declared `fastapi` dependency in
`pyproject.toml` and uses the repository root or a single literal Hatch
source root. It derives registered routes from direct top-level
`FastAPI`/`APIRouter` bindings, HTTP decorators and literal inclusions. The
route identity includes the application, handler, method and composed path.
Each route carries the decorator span and registration source reference,
checksum and line. Routes colliding within one application remain canonical
ambiguous observations and produce no navigable route edge.

For a router in the same module, each inclusion resolves only decorators
preceding that inclusion. A later inclusion can add newly declared routes.
Omitted prefixes default to the empty string only when the arguments are
known. If an unpacked constructor argument or nonliteral prefix prevents
that proof, the decorator remains a source observation without a composed
route. These rules do not evaluate Python expressions or imports at
indexing time.

The same pack recognizes direct SQLAlchemy declarative bases, models with a
literal `__tablename__`, and a restricted construction-and-add pattern.
A table entity identifies a logical model mapping. Endpoint tests or traces
are required to establish execution, commit, actual database selection or
event delivery. Result mappings expose `resolution_basis: static_source` and
`runtime_observed: false`. The application hydrates route registration and
SQLAlchemy base proofs under the same snapshot and authorization checks.

Indexed route fields supply bounded candidates. Exact identity is determined
from the hydrated canonical method/path pair and optional qualifiers.
Case, path parameters and trailing slash are preserved. The lookup returns
ambiguity or partial coverage when it cannot prove a unique seed. No score is
used to select a handler.

The pack uses conservative recomposition on source deltas. A Python member
call requires a proven module or constructed receiver; the resolver version
is fingerprinted and existing incompatible indexing snapshots require an
explicit rebuild. Graph publication continues to compare canonical evidence
and bind the physical knowledge generation. The separately tracked
[semantic digest](semantic-corpus-integrity.md) can strengthen that binding
when its contract is available.

The M0 `nodes()`/`shortestPath()` spike did not prove a strict server-side
intermediate-node ceiling. The v1 serving decision is therefore exact BFS by
hop: each Solr query uses repository, revision, generation, endpoint and
relation filters, `rows=max_remaining_edges+1`, and the application caps
expansions, nodes, edges, paths, depth and output bytes. A high-degree node can
mark the map partial without processing the remainder. No public Streaming
Expression is exposed. The operation deadline includes preflight, traversal,
hydration and final generation checks; an expired deadline is a typed timeout.
Solr `timeAllowed` rejects partial responses. Traversal can return a partial
bounded map when a node/edge/path/expansion ceiling is met, with exact edges
already examined and an explicit diagnostic. This choice pays more backend
round trips than a single streaming traversal in exchange for a provable
fan-out ceiling. The [ADR](../adr/ADR-0007-bounded-graph-projection-publication.md)
records that trade-off.

For recovery, `index graph-status` inspects the manifest and retained physical
generations without mutation. If graph publication fails before activation,
the previous graph alias remains in place; serving checks its binding against
the current knowledge alias and may still reject it. An uncertain activation,
changed alias, orphan writer lock or missing graph generation requires operator
inspection with existing SolrCloud reconciliation commands and an explicit
`index graph-rebuild` once knowledge is stable. No generation is deleted or
reset automatically. A newly indexed knowledge generation makes old graph
navigation unavailable until its compatible graph is rebuilt. Search and
`get_related` remain independent of graph readiness.

## Independent HTTP and persistence proof

The optional TypeScript composition can publish `http/registered_route@2`.
Each route carries a declaration anchor, an ordered chain of mount anchors,
and a handler anchor. Each anchor identifies a canonical document and source
reference, checksum and line interval. Hydration validates those anchors
within the authorized snapshot and path/type scope. The `handled_by` edge
must name the same handler and canonical handler document. Legacy v1
registrations retain their wire shape and identities.

Express registration currently recognizes top-level app and router instances
from explicit Express imports. It follows literal path patterns in direct
`use` calls whose router binding resolves through supported imports. The
route may have middleware arguments and must end at a handler with a proven
identity. When only the router can be proven, the path is relative to that
router. Its selector requires the explicit application qualifier carried by
the result, and traversal reports `router_scope_only`. Computed paths and
indirect registrations remain outside this coverage. Request dispatch, middleware
outcomes, and selection at runtime require different evidence.

The independent Mongoose resolver recognizes supported model factories and
schema construction. It binds static calls to the imported canonical model
through compiler evidence of the receiver. An explicit collection literal
produces a typed `collection` with its own schema anchor and a `mapped_to`
edge. An implicit collection remains unresolved. The existing SQLAlchemy
table proof keeps its wire shape and identity. The SQLAlchemy pack can
run on its own for a workspace that declares SQLAlchemy. The existing
FastAPI composition delegates to the same storage resolver and retains
its fingerprint and fact ordering. Writes, database selection, and
delivery of async work depend on runtime.

See the [corpus integrity contract](semantic-corpus-integrity.md) for
operator activation and fingerprint behavior.
