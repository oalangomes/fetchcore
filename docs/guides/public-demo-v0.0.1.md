# Public demo: FetchCore v0.0.1

This walkthrough uses the published `v0.0.1` wheel and a fixed public source revision:

- Repository: [pallets/itsdangerous](https://github.com/pallets/itsdangerous)
- Upstream revision: `672971d66a2ef9f85151e53283113f33d642dabd`
- Backend: local SQLite
- Language path exercised: Python's built-in structural extractor
- No hosted backend, vector service, or application is required.

Run the shell commands in one Bash session on Linux, macOS or WSL. You need Git, curl, uv, CPython 3.11–3.15 available as `python3`, and either `sha256sum` or `shasum`. The Python build must link to SQLite 3.35.0 or newer with FTS5 support. Put uv's tool executable directory on `PATH` so Bash can find `fetchcore` and `fetchcore-mcp`.

Run the steps in order and continue after each succeeds. Start with a fresh demo checkout and keep the pinned Git revision.

## 1. Download and verify the published wheel

The release asset is installed directly from GitHub. It is not a PyPI installation.

```bash
(
  set -e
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

  uv tool install --python "$(command -v python3)" "./$WHEEL[mcp]"
)
```

The block exits before running uv if the download or checksum verification fails.

The same release provides the [SHA-256 manifest](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/SHA256SUMS), [source distribution](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/fetchcore-0.0.1.tar.gz) and [release evidence](https://github.com/oalangomes/fetchcore/releases/download/v0.0.1/release-evidence.json). For non-Python structural grammars, install the `structure` extra as well; this Python demo does not require it.

**Verification caveat:** the `v0.0.1` Git tag is annotated but unsigned. The SHA-256 manifest checks downloaded bytes against the published manifest; it is not a detached signature. For provenance, also confirm that the tag targets commit `f8bf72e97ddf2542364c14aabad3f25b59854d7f` and inspect the release evidence.

## 2. Materialize the pinned public repository

```bash
cd "$HOME/.cache/fetchcore-v0.0.1-demo"
git clone https://github.com/pallets/itsdangerous.git
git -C itsdangerous checkout --detach 672971d66a2ef9f85151e53283113f33d642dabd

REPO_ROOT="$(cd itsdangerous && pwd -P)"
REPO_ID=pallets/itsdangerous

test "$(git -C "$REPO_ROOT" rev-parse HEAD)" = \
  "672971d66a2ef9f85151e53283113f33d642dabd"
```

The local Git revision is now the public upstream revision. The remote origin also gives the registry the canonical `pallets/itsdangerous` identity.

## 3. Configure persistent local SQLite

```bash
STATE="$HOME/.cache/fetchcore-v0.0.1-demo/state"
mkdir -p "$STATE"
STATE="$(cd "$STATE" && pwd -P)"
mkdir -p -m 700 "$STATE/sqlite" "$STATE/cache"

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

The SQLite data directory must be an absolute, real directory outside the indexed checkout, owned by the user running FetchCore. Mode `0700` gives only that user access, even when the shell uses `umask 022`. Use real directories along the configured path. Ancestors writable by the group or other users must have the sticky bit set, as on a standard `/tmp`.

`mkdir -p -m 700` leaves existing directories as they are. If an earlier run left `$STATE/sqlite` with wider permissions, verify it is a real directory you own outside the corpus and run `chmod 700 "$STATE/sqlite"` before planning. Existing SQLite database and journal files must be private and owned by the same user. See [Developer Local with SQLite](developer-local-sqlite.md).

Check the installed runtime and SQLite backend. The index plan in step 4 also checks the storage path.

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

printf '%s\n' "$SYMBOL_JSON" | python3 -c '
import json, sys
r = json.load(sys.stdin)["result"]["results"][0]
for key in ("name", "qualified_name", "path", "line_start", "line_end",
            "identity", "revision", "checksum", "source_ref"):
    print(f"{key}={r.get(key)}")
'
```

Navigate calls owned by the symbol:

```bash
SYMBOL_ID="$(printf '%s' "$SYMBOL_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["results"][0]["identity"])')"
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

The relative import `.encoding` resolves to `src/itsdangerous/encoding.py` with an `exact-unique` resolution.

## 7. Recover source with provenance preconditions

Extract the evidence reference, revision, checksum and line span from the symbol result, then pass them back to source retrieval:

```bash
read -r SOURCE_REF REVISION CHECKSUM LINE_START LINE_END < <(
  printf '%s' "$SYMBOL_JSON" | python3 -c '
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

For the pinned upstream file, the symbol is in `src/itsdangerous/encoding.py`, lines `20–25`. The source request takes the whole-file checksum from the symbol result. It checks that checksum and the revision before returning the path, revision and requested lines.

### Captured SQLite output

The following excerpt was captured on 2026-12-17 from the published v0.0.1 wheel installed with uv 0.12.8. The run used a fresh HOME on Ubuntu 24.04.3 LTS (WSL2, x86-64) with `umask 022`, CPython 3.12.3 and SQLite 3.45.1. It cloned the full public repository, checked out the pinned upstream commit and created the SQLite data directory with mode `0700` using step 3.

```text
doctor: healthy (SQLite 3.45.1)
repository: pallets/itsdangerous
provider: local-workspace
indexed upstream revision: 672971d66a2ef9f85151e53283113f33d642dabd
index plan: initial (snapshot_missing)
index rebuild: document_count=116, added=116, updated=0, deleted=0
index status: currentness=current, snapshot.status=ready
snapshot generation: 95fdc3fbf847420b9568d3344995a537
lexical search: success, 5 results; first hit src/itsdangerous/__init__.py:1-17
symbol: itsdangerous.encoding.base64_encode
source_ref: repository://pallets/itsdangerous/src/itsdangerous/encoding.py
span: 20-25
checksum: sha256:c304f3e6aff7ccb71a01dba793afef4a84adc06a9859edf4ed997f53ceda4453
calls: want_bytes -> resolved (exact-unique)
calls: base64.urlsafe_b64encode -> unresolved (import_binding)
imports: 17 resolved edges from src/itsdangerous/__init__.py
imports example: .encoding -> src/itsdangerous/encoding.py (exact-unique)
source: revision/checksum preconditions accepted; returned lines 20-25
```

The returned source matched the six lines at the pinned Git revision. The file's SHA-256 was also checked against the Git blob. In separate negative checks, a mismatched wheel digest stopped installation and an SQLite directory with mode `0755` was rejected during `index plan` with `unsafe_storage_path`.

## 8. Connect MCP to Codex

The `mcp` extra installs the stdio server. Resolve its absolute executable path after installation:

```bash
command -v fetchcore-mcp
```

Add an entry to `~/.codex/config.toml` using the executable printed above and the current values of `$REPO_ROOT`, `$FETCHCORE_CONFIG` and `$FETCHCORE_REPOSITORY_CACHE` for the corresponding paths:

```toml
[mcp_servers.fetchcore]
command = "/absolute/path/to/fetchcore-mcp"
args = [
  "--repo", "pallets/itsdangerous",
  "--allowed-root", "/absolute/path/to/itsdangerous",
]

[mcp_servers.fetchcore.env]
FETCHCORE_CONFIG = "/absolute/path/to/state/runtime.yaml"
FETCHCORE_REPOSITORY_CACHE = "/absolute/path/to/state/cache"
```

Restart or reload the MCP client. Ask the coding agent:

> Locate `base64_encode`, inspect its source evidence, and trace its local calls and imports. Report the repository revision and checksum with every source claim. Treat unresolved external calls as unresolved.

The MCP server exposes retrieval, source access, symbol lookup and relation navigation when those capabilities are available; the coding agent remains responsible for interpreting evidence and deciding whether it satisfies the task.

### Captured MCP stdio checks

A direct client using MCP SDK 2.3.0 launched the installed `fetchcore-mcp` with the args and environment above and negotiated MCP protocol `2025-11-25`. It reused the CLI's SQLite state and repository allowlist.

| Tool and request | Observed result |
| --- | --- |
| `search` for `base64 url safe encoding` (limit 5) | Same five ordered hits as the CLI. |
| `find_symbol` for `base64_encode` | One exact declaration with the CLI's identity, revision, span and checksum. |
| `get_related` for that symbol's calls and the package entry point's imports | Same call and import edges as the CLI, including the unresolved external call. |
| `get_source` with the symbol's reference, revision, checksum and lines 20–25 | Same source response and snapshot generation as the CLI. |
| `get_source` with a wrong revision or, separately, a wrong checksum | Both returned `source_revision_mismatch`. |
| `search` for another repository or `get_source` with a foreign repository reference | Both returned `unauthorized_repository`. |
| `get_source` for the bound repository's `.git/HEAD`, outside the indexed content | Returned `unauthorized_source`. |

All five rejected requests returned MCP tool errors without source or search evidence. The recorded checks cover protocol calls. The Codex configuration is provided for readers to try with their client.

## What this demo proves — and does not prove

It demonstrates release-wheel installation, local repository registration, SQLite indexing, lexical search, Python symbol extraction, bounded relation navigation, checksum/revision-guarded source reads and scoped MCP stdio calls.

It does **not** establish universal language coverage, ranking superiority, semantic correctness, token savings, task satisfaction or execution authority. SQLite does not provide graph navigation. Graph knowledge maps are optional and backend-capability-dependent; federated multi-repository retrieval is not part of v0.0.1.

### Release validation evidence

The published release workflow installed the exact v0.0.1 wheel with the `mcp` extra and built the validated container from that wheel: [release workflow](https://github.com/oalangomes/fetchcore/actions/runs/49651193856).

The full FetchCore repository was also indexed at release commit `f8bf72e97ddf2542364c14aabad3f25b59854d7f` in the [self-dogfood run](https://github.com/oalangomes/fetchcore/actions/runs/49632447200). That run used the Solr backend, indexed 7,217 documents, initialized MCP, advertised six tools and verified source retrieval. Its diagnostic evaluation passed 5 of 6 scenarios; `targeted-incremental-sync` did not recover its expected path. This is useful evidence, not a claim that every retrieval scenario passes.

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
