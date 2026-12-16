# Public demo: FetchCore v0.0.1

This walkthrough uses the published `v0.0.1` wheel and a fixed public source revision:

- Repository: [pallets/itsdangerous](https://github.com/pallets/itsdangerous)
- Upstream revision: `672971d66a2ef9f85151e53283113f33d642dabd`
- Backend: local SQLite
- Language path exercised: Python's built-in structural extractor
- No hosted backend, vector service, or application is required.

Run the shell commands in Bash on Linux, macOS or WSL. The repository checkout is intentionally pinned; do not replace the SHA with a moving branch.

## 1. Download and verify the published wheel

The release asset is installed directly from GitHub. It is not a PyPI installation.

```bash
mkdir -p "$HOME/.cache/fetchcore-v0.0.1-demo/downloads"
cd "$HOME/.cache/fetchcore-v0.0.1-demo/downloads"

WHEEL=fetchcore-0.0.1-py3-none-any.whl
curl -fL "https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/$WHEEL" -o "$WHEEL"

EXPECTED_SHA256='914a4070b01af24a3ed0d548f9ad7420753a908aee7db7adbd39a8bc2a97793e'
if command -v sha256sum >/dev/null 2>&1; then
  printf '%s  %s\n' "$EXPECTED_SHA256" "$WHEEL" | sha256sum --check
else
  printf '%s  %s\n' "$EXPECTED_SHA256" "$WHEEL" | shasum -a 256 --check
fi

uv tool install "fetchcore[mcp] @ file://$(pwd)/$WHEEL"
```

The same release provides the [SHA-256 manifest](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/SHA256SUMS), [source distribution](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/fetchcore-0.0.1.tar.gz) and [release evidence](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/release-evidence.json). For non-Python structural grammars, install the `structure` extra as well; this Python demo does not require it.

**Verification caveat:** the `v0.0.1` Git tag is annotated but unsigned. The SHA-256 manifest checks downloaded bytes against the published manifest; it is not a detached signature. For provenance, also confirm that the tag targets commit `f8bf72e97ddf2542364c14aabad3f25b59854d7f` and inspect the release evidence.

## 2. Materialize the pinned public repository

```bash
cd "$HOME/.cache/fetchcore-v0.0.1-demo"
git clone https://github.com/pallets/itsdangerous.git
git -C itsdangerous checkout 672971d66a2ef9f85151e53283113f33d642dabd

REPO_ROOT="$(cd itsdangerous && pwd -P)"
REPO_ID=pallets/itsdangerous

test "$(git -C "$REPO_ROOT" rev-parse HEAD)" = \
  "672971d66a2ef9f85151e53283113f33d642dabd"
```

The local Git revision is now the public upstream revision. The remote origin also gives the registry the canonical `pallets/itsdangerous` identity.

## 3. Configure persistent local SQLite

```bash
STATE="$HOME/.cache/fetchcore-v0.0.1-demo/state"
mkdir -p "$STATE/sqlite" "$STATE/cache"

cat > "$STATE/runtime.yaml" <<EOF
version: 1
runtime:
  backend: sqlite
backends:
  sqlite:
    data_dir: "$STATE/sqlite"
EOF

export FETCHCORE_CONFIG="$STATE/runtime.yaml"
export FETCHCORE_REPOSITORY_CACHE="$STATE/cache"
```

Check the installed runtime and SQLite backend:

```bash
fetchcore doctor --json
```

## 4. Register, plan and index

```bash
fetchcore repo --allowed-root "$REPO_ROOT" add "$REPO_ROOT" --json
fetchcore index --allowed-root "$REPO_ROOT" plan "$REPO_ID" --json
fetchcore index --allowed-root "$REPO_ROOT" rebuild "$REPO_ID" --json
fetchcore index --allowed-root "$REPO_ROOT" status "$REPO_ID" --json
```

The first plan should be an initial build. Rebuild publishes the SQLite projection and a snapshot tied to the pinned Git revision. Keep the returned repository identity and revision in the run log.

## 5. Search for code

```bash
fetchcore search "base64 url safe encoding" \
  --repo "$REPO_ID" --allowed-root "$REPO_ROOT" --limit 5 --json
```

The query is lexical in this SQLite profile. Results include repository source references and line spans; a ranking score is a candidate-ordering signal, not semantic authority.

## 6. Locate a symbol and navigate its relations

Find the `base64_encode` function:

```bash
SYMBOL_JSON="$(fetchcore find-symbol base64_encode \
  --repo "$REPO_ID" --allowed-root "$REPO_ROOT" --json)"

printf '%s\n' "$SYMBOL_JSON" | python -c '
import json, sys
r = json.load(sys.stdin)["result"]["results"][0]
for key in ("name", "qualified_name", "path", "line_start", "line_end",
            "identity", "revision", "checksum", "source_ref"):
    print(f"{key}={r.get(key)}")
'
```

Navigate calls owned by the symbol:

```bash
SYMBOL_ID="$(printf '%s' "$SYMBOL_JSON" | python -c 'import json,sys; print(json.load(sys.stdin)["result"]["results"][0]["identity"])')"
fetchcore get-related "$SYMBOL_ID" \
  --repo "$REPO_ID" --allowed-root "$REPO_ROOT" \
  --relation-type calls --limit 20 --json
```

In the pinned source, `base64_encode` calls the local `want_bytes` function. The observed `base64.urlsafe_b64encode` call is external to the repository and should remain unresolved rather than being presented as a local symbol.

Navigate imports from the package entry point:

```bash
fetchcore get-related \
  "repository://pallets/itsdangerous/src/itsdangerous/__init__.py" \
  --repo "$REPO_ID" --allowed-root "$REPO_ROOT" \
  --relation-type imports --limit 30 --json
```

The relative import `.encoding` resolves to `src/itsdangerous/encoding.py` with an `exact-unique` resolution. In the local three-file validation slice, imports to omitted modules remain observed; the full clone above contains those modules and can resolve additional local edges.

## 7. Recover source with provenance preconditions

Extract the evidence reference, revision, checksum and line span from the symbol result, then pass them back to source retrieval:

```bash
read -r SOURCE_REF REVISION CHECKSUM LINE_START LINE_END < <(
  printf '%s' "$SYMBOL_JSON" | python -c '
import json, sys
r = json.load(sys.stdin)["result"]["results"][0]
print(r["source_ref"], r["revision"], r["checksum"], r["line_start"], r["line_end"])
'
)

fetchcore source "$SOURCE_REF" \
  --repo "$REPO_ID" --allowed-root "$REPO_ROOT" \
  --revision "$REVISION" --checksum "$CHECKSUM" \
  --line-start "$LINE_START" --line-end "$LINE_END" --json
```

For the pinned upstream file, the symbol is in `src/itsdangerous/encoding.py`, lines `20–25`. Its SHA-256 is `c304f3e6aff7ccb71a01dba793afef4a84adc06a9859edf4ed997f53ceda4453`. The full-clone response should report the upstream revision above, that path/span, and the checksum from the symbol evidence. The source request checks the revision and checksum before returning the requested lines.

### Captured SQLite output (curated source slice)

The following is a real run of the published v0.0.1 wheel. It used the exact three source files from the pinned upstream commit, materialized locally because this execution environment could not clone GitHub. The local fixture revision is synthetic; it is deliberately shown so it is not mistaken for the upstream SHA.

```text
doctor: healthy (SQLite 3.46.1)
repository: pallets/itsdangerous
provider: local-workspace
fixture revision: f5478db2ae9754acb660b6ae1d3806f3f2f6f8ad
index rebuild: added=11, updated=0, deleted=0
search: success, 3 results
symbol: itsdangerous.encoding.base64_encode
path: src/itsdangerous/encoding.py
span: 20-25
checksum: sha256:c304f3e6aff7ccb71a01dba793afef4a84adc06a9859edf4ed997f53ceda4453
calls: want_bytes -> resolved (exact-unique)
calls: base64.urlsafe_b64encode -> unresolved (external import binding)
imports: .encoding -> src/itsdangerous/encoding.py (resolved, exact-unique)
source: checksum/revision preconditions accepted; returned lines 20-25
```

The documented full-clone commands use the real upstream revision `672971d66a2ef9f85151e53283113f33d642dabd`; do not reuse the synthetic fixture revision above as upstream provenance.

## 8. Connect MCP to Codex

The `mcp` extra installs the stdio server. Resolve its absolute executable path after installation:

```bash
command -v fetchcore-mcp
```

Add an entry to `~/.codex/config.toml`, replacing the example paths with the absolute paths printed or created above:

```toml
[mcp_servers.fetchcore]
command = "/absolute/path/to/fetchcore-mcp"
args = [
  "--repo", "pallets/itsdangerous",
  "--allowed-root", "/absolute/path/to/itsdangerous",
]
env = {
  FETCHCORE_CONFIG = "/absolute/path/to/state/runtime.yaml",
  FETCHCORE_REPOSITORY_CACHE = "/absolute/path/to/state/cache",
}
```

Restart or reload the MCP client. Ask the coding agent:

> Locate `base64_encode`, inspect its source evidence, and trace its local calls and imports. Report the repository revision and checksum with every source claim. Treat unresolved external calls as unresolved.

The MCP server exposes retrieval, source access, symbol lookup and relation navigation when those capabilities are available; the coding agent remains responsible for interpreting evidence and deciding whether it satisfies the task.

The release MCP protocol smoke initialized successfully, advertised `search`, `get_source`, `find_symbol`, `get_related`, `analyze_impact` and `navigate_graph`, and verified a source read. That smoke used the Solr backend. The Codex snippet above is the SQLite client configuration; this environment did not execute a full Codex task against SQLite, so treat the client wiring as reproducible setup rather than a captured agent-success claim.

## What this demo proves — and does not prove

It demonstrates release-wheel installation, local repository registration, SQLite indexing, lexical search, Python symbol extraction, bounded relation navigation, checksum/revision-guarded source reads and an MCP client configuration.

It does **not** establish universal language coverage, ranking superiority, semantic correctness, token savings, task satisfaction or execution authority. SQLite does not provide graph navigation. Graph knowledge maps are optional and backend-capability-dependent; federated multi-repository retrieval is not part of v0.0.1.

### Release validation evidence

The published release workflow installed the exact v0.0.1 wheel with the `mcp` extra and built the validated container from that wheel: [release workflow](https://github.com/oalangomes/fetchcore/actions/runs/49651193856).

The full FetchCore repository was also indexed at release commit `f8bf72e97ddf2542364c14aabad3f25b59854d7f` in the [self-dogfood run](https://github.com/oalangomes/fetchcore/actions/runs/49632447200). That run used the Solr backend, indexed 7,217 documents, initialized MCP, advertised six tools and verified source retrieval. Its diagnostic evaluation passed 5 of 6 scenarios; `targeted-incremental-sync` did not recover its expected path. This is useful evidence, not a claim that every retrieval scenario passes.

The local SQLite execution check for this guide used the exact v0.0.1 wheel and a curated three-file source slice whose file blobs match the pinned upstream commit. The execution environment could not clone GitHub directly, so that local fixture had a synthetic Git revision. It is **not** the upstream revision and is not used in the commands above; the documented full clone reports the pinned upstream SHA. The source path, span and file checksum above were verified against the exact upstream blobs.

## Feedback and early adoption

No telemetry or new feedback service is required. Use the repository's existing [GitHub Discussions](https://github.com/oalangomes/fetchcore/discussions) for questions and experience reports, and [GitHub Issues](https://github.com/oalangomes/fetchcore/issues) for reproducible defects.

A useful pilot report records:

- installation friction and time to first useful evidence;
- the task and query used, with sensitive source content removed;
- whether the path, span, revision and checksum were sufficient to verify the result;
- symbol/relation coverage and any unresolved or misleading edge;
- MCP client configuration and tool-discovery issues;
- where FetchCore was useful, unnecessary or insufficient.

Do not upload private repositories, proprietary snippets, credentials or unrestricted logs. Share a minimal public reproduction whenever possible.
