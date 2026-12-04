# Use FetchCore retrieval with Codex

The FetchCore checkout exposes the [canonical retrieval skill](consumer-retrieval-skill.md) to Codex in `.agents/skills/fetchcore-retrieval`. The link and the Copilot link resolve to the same policy directory. The operational smoke uses Codex CLI `0.172.0` in WSL 2 and the existing [Streamable HTTP MCP](mcp.md#operational-loopback-streamable-http).

## Install and discover the policy

From the FetchCore checkout, verify the shipped link and its integrity.

```bash
skill=.agents/skills/fetchcore-retrieval
test -L "$skill" && readlink -f "$skill"
(
  cd "$skill" &&
  sha256sum -c POLICY.sha256 &&
  sha256sum POLICY.sha256
)
```

Expect policy version **1.1.0** and manifest fingerprint `sha256:92d7157234718c8f56b1fabb2e20f2e31d0738f70e8fec5916aeeda53a839887`. To use the skill in another project, set `canonical` to the absolute path of the complete canonical directory and run this from that project's root.

```bash
skill=.agents/skills/fetchcore-retrieval
if [ ! -e "$skill" ] && [ ! -L "$skill" ]; then
  mkdir -p .agents/skills && ln -s "$canonical" "$skill"
fi
```

For an explicit user-wide installation, use the same check and link under `~/.agents/skills/`. Check project and personal locations for name collisions first. If a path already exists, inspect it before making changes, including when the link target is missing. Use a checkout with real symlinks. For a WSL project, check which environment runs Codex and whether that environment can resolve the link.

Start a new session from the project. In the CLI, check `/skills` or type `$` and look for `fetchcore-retrieval`. The bundled app-server's `skills/list` also reports the enabled entry and resolved `SKILL.md` for the project's working directory. Invoke with `$fetchcore-retrieval`. [Codex skill discovery](https://developers.openai.com/codex/skills) · [Codex app-server protocol](https://developers.openai.com/codex/app-server)

## Connect to the operational MCP

Verify loopback access from the Codex session host. Compare the repository binding, the Git revision mounted in serving, and the revision in `/api/readiness`. Confirm `ready` in `hybrid` mode, the active SolrCloud alias, and the tool catalog through an MCP handshake and `tools/list`.

Use the following configuration for a trusted project if you want a persistent workspace setup in `.codex/config.toml`. Use an unused server ID and preserve existing settings. The example expects the operator's loopback endpoint and authorizes the two read operations for this server. Use the per-session overrides in the smoke for validation without a configuration file.

```toml
[mcp_servers.fetchcore-issue119]
url = "http://127.0.0.1:38766/mcp"
required = true
enabled_tools = ["search", "get_source"]

[mcp_servers.fetchcore-issue119.tools.search]
approval_mode = "approve"

[mcp_servers.fetchcore-issue119.tools.get_source]
approval_mode = "approve"
```

Inspect the effective entry with `codex mcp get fetchcore-issue119 --json` in the intended configuration context. `codex mcp add NAME --url URL` writes a user configuration entry and is an opt-in alternative. Keep credentials in the operator's existing secret storage. If the client has a confirmed Streamable HTTP limitation, use the existing `fetchcore-mcp` stdio entry point only with a host-readable [runtime configuration](runtime-configuration.md) that resolves to the same SolrCloud alias, binding, snapshot revision, and hybrid mode. [Codex MCP configuration](https://developers.openai.com/codex/mcp)

## Reproduce the Codex CLI smoke

Run from the project root with existing Codex authentication. The session uses read-only sandboxing, an explicit loopback connection and a private evidence directory. Project instructions may require a larger `project_doc_max_bytes` for the session, as in this checkout.

```bash
umask 077
evidence=$(mktemp -d)
codex -a never exec --ignore-user-config --sandbox read-only --json \
  -c 'web_search="disabled"' \
  -c 'project_doc_max_bytes=65536' \
  -c 'mcp_servers.fetchcore-issue119.url="http://127.0.0.1:38766/mcp"' \
  -c 'mcp_servers.fetchcore-issue119.required=true' \
  -c 'mcp_servers.fetchcore-issue119.enabled_tools=["search","get_source"]' \
  -c 'mcp_servers.fetchcore-issue119.tools.search.approval_mode="approve"' \
  -c 'mcp_servers.fetchcore-issue119.tools.get_source.approval_mode="approve"' \
  - > "$evidence/codex.jsonl" 2> "$evidence/codex.stderr" <<'PROMPT'
$fetchcore-retrieval

Explain the boundary between FetchCore MCP and RetrievalApplicationService.
Use the FetchCore MCP exclusively for repository evidence. The skill itself may
be read through its normal Codex skill discovery path. Do not edit files.

Call search with query "RetrievalApplicationService MCP serving transport
adapter application service repository binding search get_source" as one line,
repository "oalangomes/fetchcore", limit 3, and knowledge_types ["documentation"].
Select evidence that explains the boundary. Use get_source to read up to five
lines of its span with repository, revision, source_ref, context_lines 0, and
the full-file checksum from metadata.source_checksum. Report the provenance,
backend, and observed limitations. If the tool fails, report the failure.

Make one search call. In Codex code mode, project the structured result in
that same tool execution before printing it. Keep backend, metadata.retrieval_mode,
and each candidate's source_ref, revision, span, excerpt, and
metadata.source_checksum visible. The connection in this session is Streamable HTTP.
PROMPT
```

Verify the following in the evidence.

1. Match `thread.started.thread_id` to the session file under `${CODEX_HOME:-$HOME/.codex}/sessions`. Confirm the injected `<skill>` block names `fetchcore-retrieval`, resolves to the canonical `SKILL.md`, and contains the verified body before the search. A skill selector entry establishes discovery. Activation requires an injection record or a recorded read of the discovered canonical policy before the MCP call.
2. Match each `mcp_tool_call` start and completion by item ID. Require a successful `search` and `get_source` on `fetchcore-issue119`, a relevant candidate, and matching repository, revision, and `source_ref`. The candidate's `metadata.source_checksum` is the full-file hash. The top-level checksum covers the indexed evidence. An approval error or successful process exit with failed tool calls cannot satisfy the smoke.
3. Confirm `backend=solr`, `retrieval_mode=hybrid`, lexical and dense acquisition, RRF, and `lexical_fallback=false` in the search result. Confirm BM25 in the serving collection's schema. Compare `get_source` content with the corresponding lines of the blob, including the observed line bounds and truncation status.

   ```bash
   git -C "$operational_source" show "$revision:$path" | sha256sum
   git -C "$operational_source" show "$revision:$path" | sed -n "${line_start},${line_end}p"
   ```

For Desktop, open the project in its actual Windows or WSL execution environment and verify the project configuration is loaded there. In a fresh chat, select the skill and repeat the same question. Capture discovery, activation and tool results from that chat. Record any unavailable surface or configuration as a separate result.

## Diagnose and remove the integration

- `unauthorized_repository` means the binding rejected the repository. Keep the requested scope and check the configured binding. `source_revision_mismatch` can indicate either a different serving revision or use of the evidence checksum in a full-file read. Compare readiness and use `metadata.source_checksum` from the selected candidate. `source_missing` means the authorized source could not be found. `unsupported_capability` indicates a capability the binding cannot serve. Report these outcomes with the failing call.
- For connection failure, check the endpoint from the Codex host and confirm Streamable HTTP initialization. For an approval error in unattended mode, inspect the effective approval settings for the two read tools. For a missing skill, check the real link, manifest and project catalog, then start a fresh session.
- To update, update the checkout that owns the canonical skill and verify the manifest again. To disable for an isolated CLI run, pass `-c 'skills.config=[{name="fetchcore-retrieval",enabled=false}]'` or disable the skill in the client. To uninstall a manually created link, verify its target and unlink only that link. The shipped project link can be disabled through Codex settings.
- The smoke connection expires with the process. For an entry you added to a project, set its `enabled = false` or remove its TOML table. For an entry you explicitly installed in user settings, use `codex mcp remove NAME` and verify the catalog. Keep the remaining settings and operational services in place.

See the [Codex operational smoke report](../operations/codex-retrieval-smoke-2026-12-02.md) for the run evidence and its limits.
