# Incremental canonical equivalence and dependency resolution

[Issue #41](https://github.com/oalangomes/fetchcore/issues/41) · base `1699cc7d08485d6412382f19f70b1c17c9b2aa83` · [M1 baseline](incremental-canonical-m1.md) integrated in `464ce3a9205644b9fb1c30873e4bec7566a32637`.

## M2 decision

On the base revision, the generic Git delta constructed a `RepositoryIndexer` with the configured symbol extractors. The constructor lost the `_document` overrides that emit typed HTML imports/references/events and Shell commands/source statements. Both regression fixtures reproduced the mismatch in persisted Projection v3 records with identical snapshot corpus checksums. Acquisition of selected paths also applied file and byte budgets only to those paths. A new or enlarged source could exceed a whole-corpus budget while the delta still published.

The generic path reuses the original source-local extraction through its existing `_index` hook. The configured scanner supplies the complete set of currently admitted sources and their raw checksums. Reuse requires an exact path and checksum in the compatible snapshot. Unchanged chunks retain their identity and source observation. When configured, the existing import-bound resolver recomputes cross-file evidence before the canonical diff. A scan that cannot establish complete observation falls back to the full indexing path, whose completeness gate prevents publication.

| Composition | Proven behavior |
| --- | --- |
| Base text and configured structural extractors | Reuses admitted unchanged source groups. Python, JS/TS, HTML, Shell, Markdown and configuration follow the same extraction path as a rebuild. |
| Standalone OpenAPI/Swagger | Uses the [M1 rule](incremental-canonical-m1.md) for previously indexed API paths and compares sanitized units before reuse. |
| Postman, combined API contracts, SAP Commerce, other interpreters/enrichers/resolvers | Uses the full pipeline when the composition has no proven source-local delta. Local API references and SAP resolution can change evidence emitted from an unchanged source. |
| Enabled binary document policy or an indexer overriding the public corpus pipeline | Uses the full pipeline, including binary admission limits and source policy. |
| Incompatible history or incomplete scan | Uses the existing full-scan path. Solr refuses to publish incomplete results. |

The configured pipeline and checksum-based reuse avoid maintaining a second scanner or extractor hierarchy. The trade-off is a full current text acquisition on a generic delta, including reads of unchanged files, to prove the same coverage and global limits as a rebuild. Solr also compares the corpus before declaring a same-HEAD no-op because the active snapshot may reflect earlier dirty content. A verified clean same-HEAD no-op leaves knowledge and snapshot records untouched and stages no SolrCloud generation.

Version 30 of the indexing contract deliberately invalidates prior observations. A previously published delta can already lack typed evidence or include records that a complete budget check would reject. A rebuild creates compatible facts and a new generation. Projection v3 schema, projection fingerprint, document IDs and serializer identities retain their existing definitions. See the [indexing guide](../guides/repository-indexing.md#canonical-text-deltas) for the explicit rebuild path.

## Integrity of `corpus_checksum`

The digest covers the ordered pairs of canonical document ID and content checksum. It detects changes to the represented member/content pairs. Typed evidence, symbol and relation metadata, source checksums, spans, observation provenance and backend fields have no independent representation in that digest. M2 tests compare the complete canonical payload and projected fields, normalizing only timestamps and historical observation revisions. They check the active snapshot revision and both fingerprints independently.

Solr, OpenSearch and Qdrant use this value alongside document counts and snapshot identity during validation or reconciliation. Run manifests carry it as publication evidence. GraphProjection uses it as one binding field alongside repository, revision, indexing/projection fingerprint and active physical generation. Graph publication validates the graph edges separately. SolrCloud raw generation copy also validates projected records independently of this digest.

Solr full-state validation compares the corpus digest with other snapshot fields. This metadata alone can miss an evidence-only change within the same revision and fingerprint. The final parity patch adds canonical comparison for standalone staged-core reuse and checks graph input against the active knowledge evidence. SolrCloud invalidates the graph after knowledge alias promotion, including promotion with identical content. [Integrity scope and follow-up](../architecture/semantic-corpus-integrity.md)

A follow-up should introduce a versioned semantic digest alongside the existing content digest if stage reuse or graph publication requires this stronger guarantee. Its contract should cover canonical identities, typed evidence, stable provenance and relationships. It should sort records deterministically and define observation fields that may vary under sync. Acceptance requires collision fixtures that differ only in evidence, round trips with old/new readers, explicit readiness behavior for missing digests, and a migration and rebuild plan for consumers. M2 preserves the persisted digest contract.

## M3 decision — KEEP_EXISTING

Structural extractors emit local declarations, imports, call observations and test targets. The import-bound resolver groups the complete corpus by path. It visits all documents, publishes imports once per source, and resolves Python module paths and relative JS/TS paths. It checks a unique candidate path, a unique canonical declaration for named targets, and an owner when publishing calls/tests. It removes its own old semantic edges before creating fresh ones. Observations without a resolved target remain available. Candidate path ambiguity and duplicate declaration identities are handled at their respective stages. The resolver visits edges without recursively traversing dependency chains.

The Python and TypeScript fixtures exercise a body edit, import addition/removal, rename, symbol and file deletion, adding a missing target, introducing and removing a competing module path, a cycle, an unrelated edit, and rollback. They compare complete Projection v3 records and bounded outgoing/incoming lookups against independent rebuilds. The competing module case leaves the observed binding present and removes the resolved edge.

A reverse map of resolved incoming edges would miss missing targets and newly competing paths. A viable selective design would need the candidate path keys for unresolved and ambiguous import observations too, plus invalidation when declaration names or owning spans change. It would still pay for acquisition and corpus comparison. The measured global resolver takes about 42 ms in this fixture with 721 documents, against approximately 740 ms across Git discovery, reads, canonical work and persistence for the delta. Keep the existing recomposition until a representative workload identifies resolution as a material end-to-end cost and selective invalidation can match the same adversarial fixtures. No graph store or additional persistence is required by the existing mechanism.

## Measurements

The lexical fixture builds 120 independent Python pairs, 120 TypeScript pairs and one Markdown file. A commit renames one imported Python declaration. Both paths use the same source and revision. The rebuild uses an empty store. The delta starts from the prior published corpus. These are one local Python 3.11 observation on the actual indexer and Solr mapper/store with an in-memory test transport.

| Work | Clean rebuild | Generic delta |
| --- | ---: | ---: |
| Files examined and read | 481 | 481 |
| Files extracted | 481 | 1 |
| Chunks materialized | 721 | 1 |
| Documents revisited by the resolver | 721 | 721 |
| Declaration visits in target and owner lookups | 719 | 719 |
| Input imports/calls/test observations examined | 480 | 480 |
| Semantic edges changed from the previous revision | 2 | 2 |
| Knowledge upserts / deletes | 721 / 0 | 3 / 1 |
| Embedding requests | 0 | 0 |
| Git discovery | — | 15 ms |
| Safe text scan | 58.34 ms | 60.85 ms |
| Local extraction | 302.29 ms | 0.71 ms |
| Global resolution | 42.76 ms | 41.51 ms |
| Canonical comparison | 0.40 ms | 83.98 ms |
| Snapshot / previous corpus load | — | 27 / 281 ms |
| Persistence call | 520.70 ms | 170 ms |

Relation observation counts come from resolver inputs. Declaration visits sum the candidate lists of instrumented calls, including revisits. Changed edges are the symmetric difference across revisions. An empty rebuild has no previous corpus comparison. Scan, extraction, resolution and comparison are substeps of canonical indexing, and instrumented lookup timing is included within resolution. This sample measures synthetic lexical work. There is no memory measurement or operational latency claim.

An isolated timing of the resolver's `defaultdict(list)` grouping loop over the same 721-document fixture and 481 paths measured a median of 0.054 ms per build (0.051–0.074 ms across 11 batches of 100 runs). This measures just the path index in an already loaded corpus. The resolver timings in the table include index construction and candidate resolution.

M1 retains eight reads in both paths, reduces extraction from eight sources to two and materialization from 75 chunks to three, and keeps the final 75 documents with two upserts and one delete. Both paths make zero embedding requests in that lexical fixture.

```sh
.venv/bin/python -m pytest -q -s \
  tests/contract/repository/test_repository_incremental_persistence.py \
  -k 'generic_delta or mixed_corpus or structural_delta or resolution_cost or source_local_delta or openapi_source_delta or same_head_sync'
```

The [SolrCloud lifecycle smoke](../../tests/integration/test_solrcloud_operational_lifecycle.py) compares a real incremental generation with an isolated rebuild and exercises rollback, lexical search, structural lookups and source reads. The [graph publication smoke](../../tests/integration/test_graph_publication_live.py) checks that switching the physical knowledge generation invalidates the graph binding while lexical retrieval continues through the knowledge alias.

## Final reconciliation of issue #41

| Criterion | Status | Evidence or condition |
| --- | --- | --- |
| Safe file-level delta and explicit fallback | DELIVERED | Full canonical and persisted Projection v3 equivalence with bounded acquisition and fallback. |
| Same-HEAD no-op parity | DELIVERED | Solr, OpenSearch and Qdrant base the decision on compatible snapshot identity, complete acquisition and the canonical diff. Restoring a source after a dirty sync is a mutation even when Git reports a clean workspace at the same HEAD. |
| Dependent relations without stale incoming edges | ALREADY IMPLEMENTED | Global import-bound recomposition. M3 extends the proof for Python and TypeScript and keeps the existing algorithm. |
| Selective cross-file recomposition | KEEP_EXISTING | Dependency completeness and the measured end-to-end share of the existing resolver favor keeping the global pass. |
| Region/chunk-level re-extraction | DEFERRED WITH JUSTIFICATION | The measured local extraction cost is material for a large file. Safe partial extraction and narrower provenance invalidation are still unproven. Chunk identity is preserved where its existing discriminator is stable. |
| Projection diff | DELIVERED | Updates/deletions propagate to derived lookup fields. Solr standalone targets changed records. SolrCloud and OpenSearch copy generations and apply the delta. Qdrant carries forward compatible vectors, including updates that only refresh revision metadata. Physical copy and write counts differ from canonical mutation counts. |
| Incremental GraphProjection | DEFERRED WITH JUSTIFICATION | Graph publication is bound to a validated knowledge generation. Evidence is needed to justify independent graph invalidation and publication. |
| Scanning reduction | DEFERRED WITH JUSTIFICATION | An exact admission and budget proof that covers unchanged and quarantined files would be needed to skip reads safely. |
| Semantic integrity digest | DEFERRED WITH JUSTIFICATION | Scoped publication checks compare the evidence directly. Persisted digest compatibility and rollout have separate acceptance criteria. [Versioned semantic digest proposal](../architecture/semantic-corpus-integrity.md) |

The file-level delta, no-op parity and projection consistency meet the proportional acceptance for #41. The issue can remain open for review without making region parsing, graph republishing or #37 prerequisites.

### Focused region cost

The probe extracted the Qdrant, Solr and OpenSearch adapter source files from the original PR head `f5df495ac41c8d49a970525fb79f2efc5a0a6494` into a temporary Git fixture. It added a comment to the Qdrant backend's `import hashlib` line. Across seven local Python 3.11 iterations, the 147,617-byte file took a median of 279.96 ms to extract. The full-sync canonical scan and comparison took 957.86 ms, with 389.24 ms for the file-level Git delta. The clean rebuild and delta each produced 146 chunks, with 62 updates in the edited file because those chunks share its raw source checksum. This measures canonical indexing, with no backend or embedding calls. The example shows material extraction cost without proving safe region boundaries or savings after provenance and publication work.
