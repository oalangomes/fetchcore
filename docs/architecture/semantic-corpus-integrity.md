# Versioned semantic corpus digest

Proposed follow-up to [issue #41](https://github.com/oalangomes/fetchcore/issues/41). It does not change the persisted checksum, projection schema or serializer contract in #41.

## Reachable integrity gap

On the same Git revision, append a blank line after a Python declaration imported by another file. The raw source checksum changes even when its emitted chunks retain their IDs and content. The canonical diff contains an update and the derived GraphProjection changes its edge provenance. The current `corpus_checksum` remains equal. The problem needs no external writer, configuration drift or malformed snapshot.

Before the parity correction, **high correctness impact** applied to Qdrant sync because it could acknowledge the stale source as a no-op. A SolrCloud graph rebuild could also activate graph evidence derived from a different workspace observation under the active knowledge snapshot. This produces incorrect provenance for an explicitly requested graph publication. Standalone Solr staged-core recovery used the same insufficient equality when deciding to reuse an owned stage. The correction uses the full canonical delta in Qdrant, compares recovered Solr stages with the intended corpus and validates proposed graph edges against canonical documents in the pinned knowledge generation under the existing writer lock. Indexing paths that validate only count and content checksum still cannot detect every evidence-only persistence error.

## Contract and rollout

- Define a separate digest with a versioned domain, canonical serialization and deterministic document ordering. Include IDs, chunk discriminators, knowledge type, stable provenance and source spans/checksums, typed evidence, symbols, relationships and semantic metadata. Define the handling of historical observation timestamps and per-record revisions. Bind the digest to repository, active revision, branch and indexing fingerprint in the snapshot envelope.
- Preserve the ordered ID/content-checksum digest as `corpus_checksum`. Give the semantic digest an explicit field and version. Keep existing readers compatible during dual publication. A reader requiring the new guarantee must report unavailable or `rebuild_required` for a missing or unsupported version. Equality across versions conveys no semantic guarantee.
- Validate the digest of hydrated canonical records during staged publication and recovery for Solr, OpenSearch and Qdrant. Derived lookup fields and vectors still need their own projection validation. Bind GraphProjection manifests to the semantic digest and the exact physical knowledge generation, and verify the binding during publish and serving.
- Roll out by capability and backend. Add dual-read and dual-write tests, rehearse an explicit rebuild of an isolated v30 snapshot, compare activation and rollback before and after upgrade, then enable the stronger readiness requirement. Preserve embedding compatibility under the existing serializer and provider rules. Keep cache reuse across builds under #37.

## Acceptance evidence

Fixtures with identical content checksums and different typed evidence, source checksums or relations produce different semantic digests. Observation-only changes allowed by the contract leave the digest stable. Order, backend serialization and round trips give the same digest. Old snapshots serve only under their documented legacy contract, and staging rejects a semantically mismatched generation while the prior alias stays active. A graph built from a different semantic corpus remains unavailable even when revision and content checksum match. Exercise old/new readers, failed cutover, rollback and artifact validation with disposable resources.
