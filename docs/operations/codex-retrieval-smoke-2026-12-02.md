# Codex retrieval smoke, 2026-12-02

The mandatory CLI smoke for [#119](https://github.com/oalangomes/fetchcore/issues/119) passed against the existing SolrCloud hybrid serving deployment. Reproduce the run with the [Codex guide](../guides/codex-retrieval-skill.md).

## Codex CLI

| Check | Observation |
| --- | --- |
| Client | Codex CLI `0.172.0`, Linux x86_64 on WSL 2, model `gpt-6.2-sol` |
| Base and serving revision | `31f82decc1a6883babb60282089fb398db169ba6` |
| Policy | v1.0.0, `sha256:7f8c825201b06af23abb443f6cab9969ea8ccb6fbda3ed9b6c1277f9c1be3db5` |
| Discovery | `skills/list` returned one enabled repo entry resolving to the canonical `SKILL.md`. Copilot CLI `1.0.114` still listed one `fetchcore-retrieval` entry. |
| Activation | The Codex session injected a `<skill>` block with the canonical path and matching body before the first `search`. The recorded `SKILL.md` read also matched the verified policy. |
| MCP | `fetchcore-issue119`, Streamable HTTP, protocol `2025-11-25`. The deployed server listed `search`, `get_source`, `find_symbol`, `get_related`, and `navigate_graph`. The session exposed `search` and `get_source`. |
| SolrCloud | API readiness was `ready` in `hybrid` mode. The operational alias resolved to one active collection. The API and MCP shared the same read-only source and runtime mounts, and the mounted Git revision matched the indexed and requested revisions. |
| `search` | One call, `limit=3`, `knowledge_types=["documentation"]`. `item_2` completed with three candidates from `oalangomes/fetchcore`. |
| Hybrid execution | Solr schema reported `BM25SimilarityFactory`. The result recorded three lexical and three dense candidates, embedding via Ollama `embeddinggemma` at 768 dimensions, and RRF with `k=60`. `lexical_fallback=false`. |
| `get_source` | `item_3` completed with `context_lines=0`, lines 1–3 of 5, and `truncated=true`. The response matched the exact Git blob range. |
| Result | **PASS** |

The selected reference was `repository://oalangomes/fetchcore/docs/architecture/serving.md` at the revision above. The tool call used `metadata.source_checksum`, `sha256:9144c60272ff437e42bb35865b988affeb462e3400ea7baa513ab2198ccaf32f`. An independent Git blob read matched that full-file checksum and all three returned lines. The client used Streamable HTTP. The selected source describes the application boundary through the stdio transport.

An initial CLI run required interactive approval for `search`. The session then used explicit approval settings for the two allow-listed read tools. One subsequent run repeated the same search to access the full-file checksum, and a single-search trial stopped because the visible tool result truncated the checksum. The recorded passing run projected the necessary candidate fields in the original tool execution and made one call to each MCP tool. Its final prose omitted the retrieval mode, which was confirmed as `hybrid` in the raw search response.

## Failure and removal controls

| Control | Observed result |
| --- | --- |
| Search with an unbound repository | `unauthorized_repository` |
| Read at a deliberately different revision | `source_revision_mismatch` |
| Read with a deliberately incorrect full-file checksum | `source_revision_mismatch` |
| Read a missing source | `source_missing` |
| Capability outside the allowed tools | Codex reported `navigate_graph` unavailable and made no substitute call. A separate deterministic MCP fixture verified `unsupported_capability` for a backend without graph capability. |
| Required MCP connection at an invalid loopback path | Handshake returned HTTP 404. Codex exited `1` before the model turn. |
| Disable and remove the skill | The app-server catalog showed `enabled=false` with the session override. A separate temporary project's entry disappeared after its symlink was removed. |
| Disable and remove the connection | `codex mcp list --json` showed the entry enabled, disabled, and then absent after removal of the session override. The entry was absent from the user's regular catalog. |

The negative Codex session returned the four tool errors without source content, retries, broader scope, or a substitute backend.

## Codex Desktop

**PASS.** Codex Desktop `26.1120.6357.0` on Windows opened a fresh chat in the WSL project. The session identified itself as `Codex Desktop` with agent version `0.172.0` and the FetchCore WSL working directory. The project-local configuration exposed `fetchcore-issue119` over Streamable HTTP. The Desktop session resolved `$fetchcore-retrieval` by name and recorded the verified canonical skill body before the first search.

The Desktop made one search and one source read through the project server. Its search recorded Solr in hybrid mode with RRF and `lexical_fallback=false`. The selected source matched the CLI's reference, revision and full-file checksum. The Desktop read lines 1–5 with `context_lines=0` and `truncated=false`. An independent Git blob comparison verified those lines and the checksum. The temporary project configuration was removed after the run. The private Desktop session record has SHA-256 `ceb0b2b9b8588c2b8792ce22dd946e4442a80a664fdf4947f22add4fcaefaeee`.

## Measurement points for #122

The passing CLI run used one user turn, four model responses and two MCP calls. Codex reported 125,717 input tokens, including 97,536 cached, and 848 output tokens. Search returned three candidates with 1,937 characters of evidence. The search response reported 29 ms of retrieval time and the complete CLI process took 27.1 seconds. These are observations from one run. The 3,366-byte policy body was verified, and its incremental token cost would require a controlled run without skill activation.

Retain tool identifiers, normalized query parameters, returned evidence and source bytes, separate model and tool timings, usage, and scope or capability errors for comparison. The raw session data is private. The SHA-256 of the passing `codex exec --json` stream is `223598ed16c688915cb99656c2bac3cce87666d20b664f221c74a93889ad97b0`. The negative session stream is `b2e882034304fd0081b9eb3d3b4556a8035c2670e8e7fc64de5f711c72933391`.
