# GitHub Copilot retrieval smoke on 2026-12-02

This report records independent [#120](https://github.com/oalangomes/fetchcore/issues/120) sessions using the [Copilot setup and smoke guide](../guides/copilot-retrieval-skill.md). Both clients passed the operational SolrCloud hybrid smoke after automatic index synchronization and serving reconciliation. The earlier local stdio results are retained below.

## Baseline

- Base `master` and its remote both pointed to `06a7a5460025ef600ee47a82b1a9e95c134cc147`. The development checkout had a pre-existing modification to `CONTRIBUTING.md`. The smoke read scope was limited to the unmodified `docs/architecture/serving.md`.
- WSL 2 hosted Copilot CLI and `fetchcore-mcp` from the existing FetchCore virtual environment. The Windows VS Code desktop ran the independent Agent Mode session against the WSL workspace.
- The CLI user MCP inventory contained Context7 and ai-memory plus plugin and built-in entries. The VS Code Windows profile had Context7 and GitHub MCP entries. No pre-existing FetchCore entry or conflicting skill was found in the inspected project and user scopes. The CLI used a temporary config home and a session flag. VS Code used native workspace `.mcp.json` in a temporary folder under the trusted checkout.
- Both project discovery links resolved to `skills/fetchcore-retrieval/`. Each runtime's `skill.invoked` event contained the same canonical Markdown body. The manifest check passed for all three files in policy **1.0.0**, fingerprint `sha256:7f8c825201b06af23abb443f6cab9969ea8ccb6fbda3ed9b6c1277f9c1be3db5`.

## Independent local stdio results

| Evidence | GitHub Copilot CLI | VS Code Agent Mode |
| --- | --- | --- |
| Consumer | 1.0.114 in WSL 2 | 1.148.0, bundled Copilot Chat 0.76.0, Remote WSL 1.104.7 |
| Policy discovery | `copilot skill list` showed the project skill | The slash invocation attached the project skill from the WSL workspace |
| Activation | `skill.invoked` with trigger `agent-invoked` | `skill.invoked` with trigger `user-invoked`, and a completed skill read in the chat activity |
| Connection | Tool events name the session-local `fetchcore-issue120` stdio entry | Agent Host logged the workspace connection, and tool events name the workspace `fetchcore-issue120` stdio entry |
| `search` | Query `MCP`, limit 3, one candidate on lines 2–5 | Same query and limit, one candidate on lines 2–5 |
| `get_source` | Document checksum and lines 2–5 in the request, lines 2–5 returned | Document checksum and lines 1–20 in the request, complete file returned on lines 1–5 |
| Failure | `navigate_graph` returned `unsupported_capability` | `navigate_graph` returned `unsupported_capability` |
| Local result | **PASS** | **PASS** |
| Operational Solr result | **BLOCKED** by the deployed revision mismatch | **BLOCKED** by the deployed revision mismatch |

Both real sessions reported repository `oalangomes/fetchcore`, revision `06a7a5460025ef600ee47a82b1a9e95c134cc147`, and `source_ref` `repository://oalangomes/fetchcore/docs/architecture/serving.md`. The `get_source` arguments used file checksum `sha256:9144c60272ff437e42bb35865b988affeb462e3400ea7baa513ab2198ccaf32f`. The returned lines and the full-file checksum matched the Git blob at that revision. Earlier CLI attempts recorded a permission denial on an external linked reference and a source read rejected when given the slice checksum. The successful run permitted the exact canonical directory for the session and supplied the document checksum.

The isolated stdio probe rejected a runtime file with `version: 0` at initialization. The valid runtime rejected an out-of-scope repository with `unauthorized_repository` and a mismatched revision with `source_revision_mismatch`. Both clients reported the graph error from the real server. Their traces showed no backend or tool substitution for that failed request.

After the smoke, unlinking the CLI workspace entry removed it from a fresh skill inventory. The session-scoped MCP was absent from the CLI inventory without its flag. The VS Code workspace MCP file and isolated skill link were removed. The canonical manifest still verified after both removals.

## Initial operational observation

The Docker Desktop Linux engine and operational loopback endpoints were initially down. After the engine returned, the existing Streamable HTTP MCP initialized and listed all five tools. Its `search` call failed with `snapshot_revision_mismatch`. The serving YAML and its clean, read-only source mount were pinned to `d7a68ee7642b42a1f038434af905f9a197739ec8`. A read-only Solr alias query returned one active snapshot for `oalangomes/fetchcore` at `06a7a5460025ef600ee47a82b1a9e95c134cc147`. The positive local smoke used the existing local backend as a separate test profile.

## Operational SolrCloud acceptance

The successful [master CI run](https://github.com/oalangomes/fetchcore/actions/runs/46986507616) triggered [operational run 46986738011](https://github.com/oalangomes/fetchcore/actions/runs/46986738011) for `db99e44dae22234e15ecdd76fd7280ef80333f0a`.

- Attempt 1 failed in **Bootstrap FetchCore Solr schema** with `embedding request timeout after 3 attempt(s)`. The Ollama host log shows the provider listening again at 19:47:43 Brasília time, after the first attempt's timeout at 19:44:37 and before attempt 2. The retry used the same configured endpoint and passed bootstrap. [Attempt 1 index job](https://github.com/oalangomes/fetchcore/actions/runs/46986738011/job/143842419325)
- Attempt 2 passed both **operational-index / index** and **reconcile-serving**. The delivered manifest records incremental synchronization from `06a7a54`, with 19 documents added, 28 updated and 5,939 unchanged. The workflow skipped the explicit rebuild step. Reconciliation reported `status=activated`, `mode=hybrid` and `readiness=ready`. [Index job](https://github.com/oalangomes/fetchcore/actions/runs/46986738011/job/143848919177) · [Reconciliation job](https://github.com/oalangomes/fetchcore/actions/runs/46986738011/job/143855993348) · [Index and readiness artifact](https://github.com/oalangomes/fetchcore/actions/runs/46986738011/artifacts/15665250678)
- The live SolrCloud alias `fc-operational-fetchcore-635ab7352c2850f2-cloud` resolved to generation `fcg-0226c0ce8a-1e535262fcce`. Its 5,986-document snapshot, the serving runtime and the clean operational Git workspace all matched the indexed SHA. The API and MCP used the same read-only workspace and runtime mounts. API readiness was `ready` in `hybrid` mode.
- The Search Lab proxy returned 502 because its existing container was attached to the former Compose network while the API used the current project network. Recreating only the stateless Lab service with its existing image restored HTTP access to `/api/readiness`. Container IDs confirmed that this repair did not recreate Solr, API or MCP. Readiness through the repaired proxy reported the same SHA and hybrid mode.

### Independent consumer evidence

Both clients used the deployed Streamable HTTP MCP at the loopback endpoint in the guide. The CLI added it for one session and VS Code used a temporary Remote WSL workspace MCP configuration. Each client discovered the policy link and recorded a `skill.invoked` event whose path and body matched the canonical policy 1.0.0 and manifest above.

| Check | Copilot CLI 1.0.114 | VS Code Agent Mode 1.148.0, Copilot Chat 0.76.0 |
| --- | --- | --- |
| Activation | `agent-invoked` | `user-invoked` |
| MCP connection | Independent HTTP session, `fetchcore-solr-operational` | Independent HTTP session, `fetchcore-solr-operational` |
| `search` | Three Solr candidates, hybrid mode | Three Solr candidates, hybrid mode |
| Retrieval execution | Embedding, lexical, dense and RRF fusion stages observed | Embedding, lexical, dense and RRF fusion stages observed |
| `get_source` | Lines 1–20 returned after retry with the full-file checksum | Lines 1–20 returned on the first call |
| Operational result | **PASS** | **PASS** |

Both clients sent query `FetchCore MCP stdio RetrievalApplicationService serving boundary` with limit 3. The first candidate covered lines 1–24 of `repository://oalangomes/fetchcore/docs/guides/mcp.md`. The successful source calls preserved repository `oalangomes/fetchcore`, revision `db99e44dae22234e15ecdd76fd7280ef80333f0a`, the source reference and the full-file checksum `sha256:a1709152b34646a56890a3ca67aa34da00ad6415045934b57d07a426abcb993e`. The returned lines and checksum matched the Git blob independently for each trace. The embedding stage used Ollama `embeddinggemma` with 768 dimensions. The CLI's large result was saved to a temporary file. Its first source read reused the evidence checksum and was rejected with `source_revision_mismatch`; re-reading the candidate's `metadata.source_checksum` fixed the call in the same session.
