# Public demo: FetchCore v0.0.2

After publication, this walkthrough uses the `v0.0.2` wheel and a fixed public source revision:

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
  mkdir -p "$HOME/.cache/fetchcore-v0.0.2-demo/downloads"
  cd "$HOME/.cache/fetchcore-v0.0.2-demo/downloads"

  WHEEL=fetchcore-0.0.2-py3-none-any.whl
  curl -fL "https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/$WHEEL" -o "$WHEEL"

  curl -fL "https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/SHA256SUMS" -o SHA256SUMS
  CHECKSUM_ENTRY="$(awk -v file="$WHEEL" '$2 == file || $2 == "*" file {print; ++n} END {if (n != 1) exit 1}' SHA256SUMS)"
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s\n' "$CHECKSUM_ENTRY" | sha256sum --check
  else
    printf '%s\n' "$CHECKSUM_ENTRY" | shasum -a 256 --check
  fi

  uv tool install --python "$(command -v python3)" "./$WHEEL[mcp]"
)
```

The block exits before running uv if the download or checksum verification fails.

The same release provides the [SHA-256 manifest](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/SHA256SUMS), [source distribution](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-0.0.2.tar.gz) and [release evidence](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/release-evidence.json). For non-Python structural grammars, install the `structure` extra as well; this Python demo does not require it.

**Verification caveat:** the SHA-256 manifest checks downloaded bytes. Confirm that the annotated tag and the release evidence identify the same validated source revision. Use the v0.0.2 release's own evidence; the retired v0.0.1 artifacts and evidence belong to the original private archive.

## 2. Materialize the pinned public repository

```bash
cd "$HOME/.cache/fetchcore-v0.0.2-demo"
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
STATE="$HOME/.cache/fetchcore-v0.0.2-demo/state"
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

The pre-publication v0.0.2 candidate was exercised on 2026-12-18 from independent wheel and source-distribution installations, outside the FetchCore checkout, using CPython 3.11.16 and SQLite 3.53.1. Both full clones used the pinned upstream revision.

| Check | Observed for both candidate installations |
| --- | --- |
| Index | 116 documents; ready and current |
| Search | 5 lexical results |
| Symbol | `src/itsdangerous/encoding.py:20–25` |
| Source checksum | `sha256:c304f3e6aff7ccb71a01dba793afef4a84adc06a9859edf4ed997f53ceda4453` |
| Local call and external binding | `want_bytes` resolved; external call unresolved |
| Package imports | 17 edges |
| Exact source | Returned lines match the pinned Git file |

This rehearsal is candidate evidence. Final release validation identifies the approved source SHA and its artifacts.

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

Both candidate installations initialized MCP stdio and advertised six tools. Search, symbol, call/import navigation and the exact source matched the CLI on the same SQLite state. Separate wrong-revision and wrong-checksum source requests returned tool errors. The repository allowlist remains part of the demonstrated configuration.

## What this demo proves — and does not prove

It demonstrates release-wheel installation, local repository registration, SQLite indexing, lexical search, Python symbol extraction, bounded relation navigation, checksum/revision-guarded source reads and scoped MCP stdio calls.

It does **not** establish universal language coverage, ranking superiority, semantic correctness, token savings, task satisfaction or execution authority. SQLite does not provide graph navigation. Graph knowledge maps are optional and backend-capability-dependent; federated multi-repository retrieval is not part of v0.0.2.

### Release validation evidence

The v0.0.2 GitHub release provides its own install and container smoke reports and SHA-256 manifest once approved and published. The exact source revision is recorded in the new release evidence. The operational and dogfood results are independently observed against that revision.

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
