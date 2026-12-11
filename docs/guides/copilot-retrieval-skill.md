# Use FetchCore retrieval with GitHub Copilot

Use the [canonical retrieval skill](consumer-retrieval-skill.md) and the existing `fetchcore-mcp` executable. The checkout exposes the complete policy through `.github/skills/fetchcore-retrieval`, a relative directory link to `skills/fetchcore-retrieval`. The same link serves Copilot CLI and VS Code Agent Mode.

## Discover the policy

| Consumer | Project discovery | Personal discovery | Client checked for [#120](https://github.com/oalangomes/fetchcore/issues/120) |
| --- | --- | --- | --- |
| GitHub Copilot CLI | `.github/skills/`, `.agents/skills/`, `.claude/skills/` | `~/.copilot/skills/` (or `$COPILOT_HOME/skills/`), `~/.agents/skills/` | 1.0.114 in WSL 2 |
| VS Code Agent Mode, Copilot harness | `.github/skills/` | `~/.copilot/skills/` in the session environment | VS Code 1.148.0 on Windows, bundled GitHub Copilot Chat 0.76.0, Remote WSL 1.104.7 |

VS Code made Agent Skills generally available in [1.109](https://code.visualstudio.com/updates/v1_109). The instructions below target the Copilot harness in 1.148. For other versions, check the [VS Code discovery reference](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference) and the [Copilot CLI skill reference](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) against the installed clients.

In another project, set `canonical` to the absolute path of the canonical skill directory. Inspect any existing project or personal installation of the same name, including broken symlinks. Create the project link only at an unused path.

```bash
skill=.github/skills/fetchcore-retrieval
if [ ! -e "$skill" ] && [ ! -L "$skill" ]; then
  mkdir -p .github/skills && ln -s "$canonical" "$skill"
fi
```

Run the integrity check from the project root.

```bash
skill=.github/skills/fetchcore-retrieval
test -L "$skill" && readlink -f "$skill"
(
  cd "$skill" &&
  sha256sum -c POLICY.sha256 &&
  sha256sum POLICY.sha256
)
```

Expect version **1.3.0** in `SKILL.md` and manifest digest `sha256:3fb1771185bcf23da8c09dc2cda27345ca0b17b4420ffe76bec4c9ccf5671512`. For the Windows desktop with a WSL executable, open the project using Remote WSL and resolve both the link and the executable in WSL. A Windows checkout that represents Git symlinks as plain text cannot discover the directory through that file. Use a WSL checkout with real symlinks for the validated route.

## Configure an existing stdio runtime

Identify the authorized repository, materialized Git revision and existing backend before connecting. Use an absolute executable path from the intended session host and an operator-owned [runtime config](runtime-configuration.md) readable by that host. For an existing Solr deployment, use its verified binding and host-reachable endpoint. A container path or Docker-only hostname in the deployed configuration may need a separate host-readable operator configuration. Keep the backend, collection, retrieval mode and revision explicit. Keep local configuration and credentials outside Git.

Use this native Copilot schema for a session file in the CLI or for the VS Code workspace file. Replace the two absolute paths and use a server ID that does not collide with an existing entry.

```json
{
  "mcpServers": {
    "fetchcore-issue120": {
      "type": "stdio",
      "command": "/absolute/path/to/.venv/bin/fetchcore-mcp",
      "args": [],
      "env": {
        "FETCHCORE_CONFIG": "/absolute/path/to/runtime.yaml"
      },
      "tools": ["*"]
    }
  }
}
```

- **Copilot CLI.** Save the file outside Git and pass `--additional-mcp-config "@$cli_mcp"` for this session. Check `copilot mcp list` for existing names and `copilot skill list` for the project skill. The session flag augments the CLI's existing configuration. For an isolated smoke, use a fresh private `COPILOT_HOME` and existing Copilot authentication. [GitHub CLI command reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference)
- **VS Code 1.148.** In a trusted Remote WSL window, select the Copilot harness in Agent Mode and place the server under `mcpServers` in the workspace-root `.mcp.json`. Preserve existing entries or use a dedicated smoke workspace. Open Chat's **Open Customizations**, select **MCP Servers**, and verify that the entry is a workspace stdio server. With the older Local harness, the editor-managed workspace contract is `.vscode/mcp.json` with top-level `servers` and no `tools` member. Use the native file for the Copilot harness. [VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)

Starting the executable does not provision or index a backend. Verify the selected backend separately. A successful handshake and the tool list establish transport availability. Graph navigation still needs an eligible backend and matching GraphProjection.

## Use an existing operational MCP endpoint

When the [operational Streamable HTTP MCP](mcp.md#operational-loopback-streamable-http) is already running, both Copilot clients can connect directly to it. Use the same session and workspace config locations described above, with this server definition. In Remote WSL, check that the endpoint is reachable from the WSL session host.

```json
{
  "mcpServers": {
    "fetchcore-solr-operational": {
      "type": "http",
      "url": "http://127.0.0.1:38766/mcp",
      "tools": ["search", "get_source"]
    }
  }
}
```

Before the smoke, verify the active Solr alias, the serving runtime and the materialized Git workspace agree on repository and revision. Confirm hybrid readiness via the API. In each fresh Copilot session, invoke the skill and ask the following.

> What boundary does FetchCore place between MCP and its retrieval application service? Search the operational MCP for `FetchCore MCP stdio RetrievalApplicationService serving boundary` in `oalangomes/fetchcore` with limit 3. For the first result, read up to 20 lines of the returned span using its repository, revision, `source_ref` and `metadata.source_checksum`. If the client saves the large search result to a file, read that candidate's metadata before constructing the source request. Report provenance and backend.

For Solr, `metadata.source_checksum` identifies the full file. The top-level `checksum` identifies the indexed evidence, and using it for a source read can produce `source_revision_mismatch`. Keep the original tool error in the trace and re-read the candidate's metadata before retrying. Verify the returned lines against the Git blob at the returned revision. The search trace should show `backend=solr`, `mode=hybrid`, and `embedding`, `lexical`, `dense`, and `fusion` stages with RRF. Use the consumer session evidence checks below and expect HTTP transport for this configuration.

## Run the smokes independently

For a deliberately local compatibility smoke, the versioned config below bounds the existing `local-semantic` runtime to one public file from an authorized FetchCore checkout. Substitute its absolute path and full `git rev-parse HEAD` value. Compare the file with the Git blob at that revision before the run. Use this explicit local profile to exercise stdio and provenance when testing the clients independently of a deployment. Operational acceptance requires the actual authorized Solr binding.

```yaml
version: 1
runtime:
  backend: local-semantic
  workspace: /absolute/path/to/fetchcore
  repository: oalangomes/fetchcore
  revision: FULL_GIT_SHA
  repository_paths:
    - docs/architecture/serving.md
backends:
  local-semantic:
    file_patterns:
      - docs/architecture/serving.md
```

Use this question in fresh sessions on both clients. For another authorized repository, choose an equivalent exploratory question and a source with independently verifiable bytes.

> What does FetchCore keep in the application service versus the MCP transport? Use only the FetchCore workspace MCP for repository evidence. Search for `MCP` in `oalangomes/fetchcore` with limit 3. Read one returned span using `get_source` and its repository, revision, and `source_ref`. For this local profile, pass the hit's `metadata.document_checksum` as the file checksum. Report provenance and limitations. Do not run commands or edit files.

The local-semantic result's top-level checksum identifies the returned slice. `get_source` accepts the full-file checksum as a precondition and returns the requested span and its provenance. Compare the reported span with the corresponding lines from `git show "$revision:docs/architecture/serving.md"`.

### Copilot CLI

1. From the smoke workspace, list skills and confirm the project entry. If the canonical directory is outside that workspace, add `--add-dir "$canonical"` to the invocation for access to its linked references.
2. Prefix the question with “Use the fetchcore-retrieval skill.” Run prompt mode with the session-local server definition and an explicit permission for its read-only tools.

   ```bash
   copilot --trust-folder --disable-builtin-mcps --no-auto-update \
     --sync-session=off --log-dir "$evidence/cli-logs" --log-level debug \
     --additional-mcp-config "@$cli_mcp" \
     --allow-tool fetchcore-issue120 --deny-tool shell --deny-tool write \
     --usage-output-file "$evidence/cli-usage.json" -p "$prompt"
   ```

3. Check the session stdout and the matching `session-state/<id>/events.jsonl` under `COPILOT_HOME`. Require a `skill.invoked` event with the project path and canonical policy body. Match each MCP call to its completion via `toolCallId`. Verify the recorded transport, the `search` result, and the successful `get_source` read of that returned evidence.

### VS Code Agent Mode

1. In the Remote WSL workspace, start a new Agent Mode chat with **Copilot** selected. In **Chat: Open Customizations → Skills**, inspect the project entry. In chat, select `/fetchcore-retrieval` and append the question.
2. Allow only the intended workspace MCP calls if prompted. In the chat activity and **Agent Debug Log**, capture the loaded skill path and the real tool arguments and results. Use **MCP: List Servers** in the active session context to diagnose launch failures.
3. Match the search hit and source response by repository, revision and source reference, then compare the returned lines to the Git blob. A slash suggestion or an MCP handshake alone is only discovery or connectivity evidence. [VS Code skill verification](https://code.visualstudio.com/docs/agent-customization/agent-skills) · [Agent diagnostics](https://code.visualstudio.com/learn/foundations/debugging-and-whats-happening-behind-the-scenes)

### Failure checks

Use a separate smoke config with runtime `version: 0` to check bootstrap failure. With the valid local runtime, call `search` with a repository outside the binding, and `get_source` with a wrong revision for the same source. Expect `unauthorized_repository` and `source_revision_mismatch`. To check an absent graph capability on the local profile, call `navigate_graph` with the bound repository and a syntactically valid seed (`symbol:v1:sha256:` followed by 64 zeros). Expect `unsupported_capability` as a tool error. Verify that the client reports the failure and inspect the transcript for any unexpected backend, tool or revision substitution. Keep operational configuration and data outside these negative checks.

## Update, disable and remove

Update the canonical checkout, verify the manifest and open a fresh session in each client. To disable the skill in an isolated workspace, verify the discovery path is the symlink you installed, run `unlink "$skill"` and start a fresh session. Check any inherited discovery roots if the skill still appears. Disable its MCP server by omitting the CLI session flag or removing only the entry added to the VS Code workspace file. Close the smoke window to stop its active session. In the FetchCore checkout, `git restore -- .github/skills/fetchcore-retrieval` restores the tracked link after a local disable. Leave personal settings and other MCP entries in place.

## Evidence to retain

For each surface record client and extension versions, session environment, policy version and fingerprint, backend and materialized revision, discovery, activation, connection, tool arguments/results, provenance, observed failure and the final PASS, FAIL or BLOCKED result. Keep raw logs private and publish only the necessary evidence. For a future A/B comparison, correlate tool start/completion events for call count, timing, repeats and returned evidence. Capture CLI usage JSON and VS Code model usage only where available, and account for the skill load as part of the run.

See the [two observed smoke results](../operations/copilot-retrieval-smoke-2026-12-02.md).
