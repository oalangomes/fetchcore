# Component-aware index invalidation · #335

## First implementation

The [producer manifest](../../../src/fetchcore/repository/snapshot_dependencies.py) records the canonical fingerprint inputs, versions of the known parser distributions, and a positive admission observation when available. The observation comes from the full canonical text scan. It binds the producing component set and includes languages eligible for dispatch even if the indexer emitted no chunks for a source. The admission digest covers ordered path and source-checksum pairs. A projection language summary provides weaker evidence because it only describes emitted documents.

The rule allows exactly the C# extractor `4:0.13.0` → `5:0.13.0` transition. All other fingerprint inputs and parser versions must match. The built-in import-bound resolver qualifies because it consumes canonical Python and JS/TS observations. Additional resolvers, interpreters, enrichers, custom extractors and the document extraction channel have no proof of source-local isolation in this slice. API sanitizer activity and incomplete or partial admission also preclude selective reuse. Git revision, branch and admitted source bytes must match during lifecycle operations. Plan and status are read-only. Sync returns a no-op for the same generation and cannot publish a delta across the compatible fingerprint mismatch.

Set `component_snapshot_reuse: true` in the SQLite or SolrCloud backend configuration to opt in. The default lifecycle continues to use exact fingerprint checks, so merging the change keeps matching legacy snapshots usable without a rebuild. An opted-in lifecycle requires an explicit rebuild for a missing or unusable manifest. Keep the setting consistent between the indexer and serving processes of the test deployment. SQLite adds a dependency row in the transaction that publishes its head and projections. SolrCloud stores the manifest in the existing canonical snapshot payload and publishes with the existing alias and recovery protocol. Search resolves the physical SolrCloud collection before reading its manifest and data. The original publication identity, scope, checksums, projection and vector guards remain in force. Existing graph generations continue to reference the original producer fingerprint.

### Qualification of the implementation

The [integration suite](../../../tests/integration/test_snapshot_component_compatibility.py) exercises the known producer transition on SQLite lexical and hybrid and on disposable SolrCloud lexical and hybrid. It substitutes the extractor version marker to produce the two manifests without rerunning the historical #322 experiment. The hybrid profiles use a deterministic 768-dimensional provider to count embedding inputs while exercising real vector persistence and retrieval. The historical comparison below used the actual #322 revisions and grammar implementations.

| Profile | Plan / status / sync reuse in ms | Clean rebuild in ms | Rebuild work avoided |
| --- | --- | --- | --- |
| SQLite lexical | 20.4 / 20.4 / 17.8 | 28.7 | 2 source extractions, 3 canonical inserts |
| SQLite hybrid | 25.6 / 20.2 / 18.0 | 36.1 | 2 source extractions, 3 embedding inputs, 3 canonical inserts |
| SolrCloud lexical | 78.0 / 85.2 / 87.5 | 1549.9 | 2 source extractions, 3 document writes, one generation cutover |
| SolrCloud hybrid | 49.6 / 60.7 / 53.0 | 1606.5 | 2 source extractions, 3 embedding inputs, 3 document writes, one generation cutover |

These are observations on two source files and three canonical documents. Each profile avoided one rebuild. Each reused generation had zero source extractions, embedding inputs and index writes. The tests compare complete canonical mappings (excluding the generation-time stamp), typed relations, provenance, corpus checksum, semantic digest, scored hits, exact symbols and checksum-bound source rereads. SQLite checks the transaction and snapshot bytes. Live SolrCloud checks the original physical alias target, stored records, existing graph traversal and graph equivalence against a clean rebuild. Timings include admission verification and backend reads.

Run with the existing development environment, the `structure` and `sqlite-vector` extras, language pack 0.13.0 and disposable SolrCloud with both repository configsets installed.

```bash
FETCHCORE_SOLR_CLOUD_LIFECYCLE_URL=http://127.0.0.1:8983/solr \
FETCHCORE_GRAPH_TEST_SOLR_URL=http://127.0.0.1:8983/solr \
python -m pytest -qs tests/integration/test_snapshot_component_compatibility.py \
  tests/integration/test_solrcloud_operational_lifecycle.py \
  tests/integration/test_graph_publication_live.py
```

A separate SQLite process pair used the actual C# grammar wheels 0.24.0 and 0.25.0. The second process reported `parser_runtime_changed` and retained the generation with the identical global fingerprint. The suite also exercises a shared resolver whose output depends on the producer, malformed and legacy manifests, mismatched embedding deployments, new C# input, transactional rollback on SQLite, and SolrCloud alias restoration after interrupted promotion.

**Operational NO-GO for general rollout.** The new code qualifies only this producer transition and the tested backend profiles. Performance in the deployed environment remains unmeasured. Hybrid tests used a deterministic provider. With opt-in enabled, legacy snapshots still require an explicit rebuild before lifecycle reuse. The current rebuild path covers source changes after selective reuse, affected components and indeterminate dependencies.

### Review on pinned repositories

The review used isolated SQLite lexical databases and real repository contents. It measured seven warm admission scans per repository, including the admission digest. The extractor version marker was varied only inside the test process. Existing operational snapshots and infrastructure were outside this measurement.

| Repository and revision | Sources / bytes read | Admission median | Selective result |
| --- | --- | --- | --- |
| FetchCore `e01dfd73e186ffeff7578202a86d213fae5a4157` | 759 / 7,206,186 | 196 ms | Five API artifact observations made the corpus ineligible. The driver required an explicit rebuild before attempting re-admission. |
| AgentsOrchNext `75e1b3dc2290399f0dfee22b9c99faedec419736` | 847 / 9,866,440 | 268 ms | Median status 5.76 s, sync 5.65 s and clean rebuild 33.65 s. |

AgentsOrchNext kept the original SQLite generation and database bytes. Its 10,177 complete canonical mappings, corpus checksum and semantic digest matched the clean rebuild after excluding indexing timestamps. Sync performed zero source extractions, embedding inputs and index publications. Admission took 293–308 ms inside the status calls. Most of the observed status time was outside admission, including loading and validating the canonical corpus. These are local lexical measurements. The hybrid and graph evidence remains the controlled fixture evidence above.

The new manifest was absent in the operational format that preceded this change. Bootstrapping it with the current C# v5 producer does not create a v4 proof. The single qualified transition therefore yields no immediate rebuild avoidance for existing unversioned snapshots. A concurrent change of Git HEAD during admission now requires an explicit rebuild even when the file bytes are identical. Activation and subsequent production rollout remain separate decisions.

## Historical precheck

The [#322](https://github.com/oalangomes/fetchcore/pull/322) invalidation was reproduced before the implementation. The precheck selected a versioned dependency record and a narrow compatibility decision for the same publication.

## Pinned SQLite reproduction

The [offline reproducer](../../../scripts/bench/component_invalidation.py) exports `src/` from the parent of #322 (`e3aea343ffc2e7885725cc4709363027e388bd33`) and its merged commit (`4d531369c6515d867d93f06908b9ecad2d2057d5`). It uses one CPython 3.11.16 environment with SQLite 3.53.1, Tree-sitter 0.26.0, language pack 0.13.0 and C# grammar 0.25.0. It uses isolated Git repositories and a private SQLite lexical publication per case. The fixtures contain two Python files with an import-bound call, and a mixed-language variant with the same two files plus a C# file-scoped namespace.

| Control | Python only | Python + C# |
| --- | --- | --- |
| Pinned fixture revision | `faca6243fa93805ec4dc2cf0ded1e62bbc3f5875` | `8e31fe5270a83166843111589ab7d2efeb46ac19` |
| Actual C# extractor invocations during v4/v5 full rebuild | 0 / 0 | 1 / 1 |
| New runtime on v4 snapshot | `plan/status: rebuild_required`; `sync`, search, symbol and source read rejected | Same result |
| Old generation and database bytes after refusal | Identical | Identical |
| Documents in fresh v4/v5 rebuild | 3 / 3 | 4 / 5 |
| Canonical payload, corpus checksum and semantic digest | All equal | All different |
| Lexical retrieval, exact symbol, typed call relation and checksum-bound source read | Same combined payload | Combined payload differs with the changed publication |
| Matching-runtime same-revision plan/sync | `noop` in both versions | `noop` in both versions |

Both corpora move from `sha256:67b47d40d20385d131a9cef19f19b555de2a8f3135fa8c757331b2a6f4c2901c` to `sha256:1a743d456fecf76fe4bd35c0405079eeb8aa34c744104baefb34c1421a2c4436`. Repository, revision, metadata, config, Python identity, document source contract and structural lookup are held fixed within each pair. Re-hashing the materialized component dictionary matched the actual `indexing_fingerprint` on each side. The only change in that dictionary is `extractors.csharp.version`, `4:0.13.0` → `5:0.13.0`.

The v4 mixed corpus with grammar 0.25.0 reports `Demo.Demo.Foo.Bar` and emits one namespace chunk spanning lines 1–2. v5 reports `Demo.Foo.Bar` and emits a line-1 namespace chunk plus the line-2 type chunk. The mixed corpus could not safely reuse the v4 publication. The Python-only corpus had the same complete stored document mappings after omitting `indexed_at`, including typed relations, producer evidence and source provenance. Retrieval equality omitted only generation and duration/telemetry from freshly built publications. It retained ranked hits, scores, citations, checksums, revisions, typed relations, source bytes and lookup diagnostics. The fixture exercised one typed Python call in each arm.

**Negative grammar control.** With C# grammar 0.24.0 versus 0.25.0, v4 used the same global fingerprint but produced different mixed-corpus semantic digests and different chunk counts (5 vs 4). v5 produced equal mixed-corpus digests in this fixture under those two grammar versions. This demonstrates both the limits of the legacy hash and the need to bind the grammar used by an affected component. Equivalence of one fixture under v5 does not establish general grammar interchangeability.

The reference Python rebuild processed two source files and published three documents, three FTS rows and 29 structural keys. The v5 mixed rebuild processed three source files and published five documents, five FTS rows and 52 structural keys. One example run spent 10 ms on canonical extraction and 10 ms on publication in the Python v5 rebuild, and 14/13 ms respectively in the mixed v5 rebuild. Stage timings describe these small fixtures. Embedding work is zero by lexical configuration. Avoided extraction or writes from an implemented reuse path have yet to be measured.

### How to reproduce

Use the existing development dependencies, including Tree-sitter language pack 0.13.0, and install both C# wheels into separate temporary targets. The job reads Git objects and creates disposable fixtures under the temporary directory. It requires no service or model.

```bash
proof_dir=$(mktemp -d)
uv pip install --no-deps --target "$proof_dir/csharp-025" 'tree-sitter-c-sharp==0.25.0'
uv pip install --no-deps --target "$proof_dir/csharp-024" 'tree-sitter-c-sharp==0.24.0'
.venv/bin/python scripts/bench/component_invalidation.py \
  --grammar-025 "$proof_dir/csharp-025" \
  --grammar-024 "$proof_dir/csharp-024" > "$proof_dir/report.json"
```

The report includes the complete input dictionaries, storage and payload hashes, operation outcomes, invocation counters and stage timings. Rebuilding creates a new generation with its own timestamp, so storage hashes and wall-clock timings vary across reruns.

## Fingerprint and dependency inventory

The global fingerprint hashes canonical JSON with sorted keys. [Implementation and producer diagnostics](../../../src/fetchcore/repository/index_fingerprint.py).

| Hashed input | Effective contract and possible influence |
| --- | --- |
| `contract_version` | Global canonical producer contract `31`. Implementation changes outside declared component identities must advance it. Treat a delta here as global. |
| `config` | Resolved `RepositoryIndexConfig`. Includes admission patterns and budgets, classification, chunking, corpus purpose, source origin and technical role. Omits repository/branch/revision, which stay pinned independently in the publication. KnowledgePack policy can flow into effective config. |
| `extractors` | Registry keyed by language, with producer type, version and capabilities. Every selected extractor participates even if it did no work. The extraction path resolves language after admission and uses the actual selected extractor. A tree-sitter language-pack version participates through extractor version strings. Individual grammar package versions can be reported without being hashed, as the C# control shows. |
| `python_extraction` | Native policy ID, interpreter name, exact implementation release and Python language release. Applies even if the Python structural extractor is disabled because tokenization and other AST consumers can still contribute. Retain [ADR-0008](../../adr/ADR-0008-python-extraction-identity.md). |
| `document_sources` | Document policy and extractor contract. The semantic layer adds ordered source interpreters, enrichers and corpus resolver identities when enabled. KnowledgePacks select and configure those components. Resolvers can operate on all documents or admitted sources, including inputs with no corresponding document. Closure of influence must include these dependencies and recomposition. |
| `structural_lookup` | Versioned derived key contract for symbols and incoming relations, independent of direct source extraction. Also persisted and validated separately in SQLite. |

[Runtime assembly](../../../src/fetchcore/application/index_operations.py#L137) selects the registry, document policy, active KnowledgePacks and import-bound resolver. [Dispatch](../../../src/fetchcore/repository/indexing.py#L759) is based on admitted sources and language detection. The [semantic pipeline](../../../src/fetchcore/repository/semantic_indexing.py#L225) distinguishes source-local observations from corpus-wide resolution. Structural coverage is derived from produced documents, so a missing language in that summary does not prove an extractor or resolver was never consulted. `extraction_runtime` diagnostics list installed parser distributions and KnowledgePacks, but the diagnostic report alone is neither a bound dispatch record nor an authoritative manifest attached to every published snapshot.

Independent contracts must keep their gates:

- **Canonical identity and provenance** bind repository, branch where applicable, published revision and source scope, source and chunk checksums, canonical IDs, and the versioned semantic corpus digest. The corpus checksum hashes IDs and content checksums. For semantic evidence equivalence also compare typed records/provenance and the semantic digest. [Integrity contract](../../architecture/semantic-corpus-integrity.md).
- **Backend publication** binds SQLite database identity, generation, projection version/fingerprint, structural lookup, counts and schema. [SQLite snapshot guard and publication](../../../src/fetchcore/adapters/retrieval/sqlite/store.py#L424). Solr persists producer and coverage metadata in its index-contract snapshot, with alias and generation managed by the existing lifecycle. [Solr snapshot contract](../../../src/fetchcore/adapters/retrieval/solr/index_contract.py#L24).
- **Embedding/projection** has its own identity for serializer, model/provider/deployment, vector format/dimensions and effective configuration. SQLite vectors require matching generation, corpus checksum and vector fingerprint. Equal canonical extraction identity is insufficient to admit a changed vector deployment. [SQLite vector gate](../../../src/fetchcore/adapters/retrieval/sqlite/vectors.py#L183).
- **Serving and graph** apply compatibility and snapshot checks through plan, readiness, lexical discovery, structural lookup, source reading, impact and graph paths. Graph binds to active Knowledge revision, checksums, semantic digest and the original indexing fingerprint. A future decision must preserve that binding and avoid divergence among entry points. [Serving use](../../../src/fetchcore/application/service.py#L345) · [Graph binding](../../../src/fetchcore/application/graph_publication.py#L135).

## Smallest safe slice to qualify

| Option | Assessment |
| --- | --- |
| Set the old snapshot fingerprint to the current value | **Reject.** This erases producer identity and accepts unknown impact. The grammar control proves the legacy value alone can be ambiguous. |
| Filter the fingerprint by filename suffix or persisted structural coverage | **Reject.** Neither shows which producers ran, which input was excluded or inconclusive, or whether a shared resolver read it. Policy, grammar and dependency closure would remain implicit. |
| Versioned positive dependency record and same-publication compatibility check | **Select for qualification.** Reuses canonical admission, dispatch, persisted metadata and existing publication guards. First allow only a known source-local C# extractor change with a proven empty influence set. |
| Full per-document dependency graph and targeted recomposition | **Defer.** Adds finer-grained reuse but requires resolver and projection equivalence under source changes and mixed-language dependencies first. |

1. Capture a versioned producer/component manifest and complete effective participation during explicit canonical admission/extraction. Record stable component identities and relevant parser/runtime contracts, including successful, unsupported, failed or unobserved dispatch where relevant. Preserve ordered shared document producers, resolvers and dependency scope. Bind the manifest to the published repository, source policy, branch/revision, corpus/semantic digest and generation. Capture at the existing publication boundary. Keep the published producer fingerprint unchanged.
2. Add a pure, deterministic compatibility decision in the repository/application boundary used by diagnostics. For the first slice, evaluate only a known source-local C# extractor revision delta, at the same pinned scope and revision. Require the positive completeness record, compatible old/current dependency manifests, unchanged global/shared components and zero admitted calls or indirect dependencies on the changed component. Otherwise report incompatible or indeterminate with a reason. Persisted metadata uses versioned serialization and current transactions. Plan/status can expose changed components, effective participation and the compatibility reason without writing, extracting or embedding. A compatible read must preserve the entire original publication rather than publish a cosmetic new generation.
3. Keep existing decisions for changed or indeterminate source coverage, unrecognized version transitions, relevant parser/runtime drift, changed resolver order, inconsistent metadata, projection/vector disagreement and generation races. Legacy snapshots missing the dependency record keep the conservative mismatch behavior. An explicit rebuild under an upgraded producer can bootstrap metadata. Do not synthesize missing provenance from the current checkout or reuse a historical artifact by changing its stamp.
4. Qualify SQLite lexical first through real plan/status/serving. Keep cross-revision production behavior conservative until the same checks prove new files and incremental recomposition safe. Before admission in SQLite hybrid or SolrCloud, verify vector schema/identity, readiness, source bindings, graph manifests, previous clients, atomic publication and recovery. Keep the compatibility decision shared and the storage serializers adapter-specific.

### Acceptance gates defined before implementation

| Gate | Required proof |
| --- | --- |
| Same revision, unaffected | Compatibility-decision result plus successful serving on the old generation, matching the full clean rebuild for canonical mappings, typed relationships, source provenance, digests, search/symbol/related/source results. Record extraction, embedding inputs and writes at their execution boundaries with zero work for reuse. |
| Affected and unknown | Mixed C# and shared resolver cases remain closed. Include unknown or incomplete dependency manifests, grammar/runtime changes with equal legacy hash, old schema, changed lexical/vector/embedding projection and changed binding. Verify explicit rebuild succeeds where supported. |
| Source changes and recovery | Introduce a C# file after the compatible read. Validate explicit incremental/rebuild behavior, recomposition and no-op against clean rebuild, concurrent generation changes and interrupted publication. Verify legacy reader/rollback behavior and SolrCloud Knowledge and Graph generation binding. |

The precheck demonstrated conservative false invalidation on its fixed lexical fixture. The implementation evidence above covers the accepted first slice independently of the completed [#117 cycle](https://github.com/oalangomes/fetchcore/issues/117) and the roadmap's postponed release.

The existing SQLite adapter, repository index contract, snapshot recovery, graph publication and operational readiness suites passed all 96 local tests at precheck time with the optional SQLite vector extension present.
