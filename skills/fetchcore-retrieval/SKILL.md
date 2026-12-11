---
name: fetchcore-retrieval
description: Acquire bounded, traceable repository evidence with FetchCore MCP. Use for repository questions when FetchCore tools are available; keep task sufficiency and authority with the consumer.
---

# FetchCore consumer retrieval policy

Policy version: **1.3.0**. The SHA-256 manifest in `POLICY.sha256` fingerprints this skill and its references. Verify it before packaging or comparing runs; the installation guide explains the command.

Use only tools actually offered by the connected FetchCore MCP server. See [MCP contracts](references/mcp-contract.md) for current arguments and limits and [worked calls](references/examples.md) for bounded examples. An older deployment may expose fewer tools; an unavailable tool or capability is a visible limitation, not a reason to invent equivalent results.

1. Establish the authorized repository and, where available, its materialized revision. `search` has no revision argument: its repository binding controls the searched revision. Keep the returned `source_ref`, revision, checksum, spans, typed evidence and match observations attached to each candidate. Missing provenance stays missing.
2. If an exact `source_ref` is already known, prefer `get_source` with its repository and known revision/checksum. For a known symbol, use `find_symbol` when exposed; retain distinct identities for homonyms. Use `get_related` for an observed relation from a returned identity or source reference. Use `navigate_graph` for an exact canonical symbol ID or an exact registered HTTP method and path when the connected tool exposes that selector and a compatible graph generation is available. Graph traversal is optional. Use `analyze_impact` when the task starts from a diff or exact changed paths/spans. Treat its impact paths and related tests as evidence for the consumer.
3. For an exploratory question, start with a relevant `search` and a small, justified `limit` within the server bound. Inspect candidate identity, scope, revision, checksum, spans, `query_matches`/observations and any partial or truncated information. Scores and ranks are acquisition signals, not semantic truth or authority.
4. Read deeper only where needed: call `get_source` on selected candidates, using returned repository, `source_ref`, revision and checksum when present. Request a bounded span. A revision mismatch, authorization failure, missing source or capability error must remain visible; do not silently change revision, scope, backend or query mode.
5. If evidence is insufficient, state the new retrieval hypothesis and broaden the consumer query explicitly. Record which scope or terms changed. Do not silently relax required anchors or replay equivalent calls without a new reason. Direct authorized filesystem inspection, `rg`, edits and tests remain appropriate when a path is known or retrieval coverage is incomplete.
6. Interpret `partial`, `unsupported`, `unknown`, diagnostics, `limit_reached` and truncation as limits on the observation. An empty limited result does not prove absence. The consumer decides whether the evidence suffices for its task and whether to stop or act; FetchCore grants no approval or execution authority.

`limit`, source spans and graph ceilings constrain **one FetchCore request**. A consumer's tool-call count, context/token budget and task deadline are separate choices. This policy sets no universal call or token quota and makes no unmeasured token-savings claim. It is guidance for the consumer, not an enforced resource quota or an agent planner.
