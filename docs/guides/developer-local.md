# Developer Local installation

Use an installed wheel to search an authorized repository. Choose Local for
lexical search directly against a workspace, or Server for an explicitly
indexed, persistent projection. Both profiles use the same CLI and stdio MCP
entry points. [ADR-0005](../adr/ADR-0005-developer-local-installation.md) records
the operator responsibilities. For an embedded persistent index, follow
[Developer Local with SQLite FTS5](developer-local-sqlite.md).

## Install a wheel

Use CPython 3.11–3.15, Git and a wheel from an identified FetchCore build. Check
the supplied source revision and wheel SHA-256 before installing. GitHub Actions
builds provide the wheel and source distribution in the `python-distributions`
artifact for the selected CI run. Sign in to GitHub to download an Actions
artifact. For a published version, use the files and `SHA256SUMS` attached to
the [GitHub Release](https://github.com/oalangomes/fetchcore/releases).
Replace `WHEEL_FILENAME.whl` below with the actual filename. Run one of these
installation alternatives.

```bash
uv tool install "fetchcore[mcp] @ file:///absolute/path/to/WHEEL_FILENAME.whl"
pipx install "fetchcore[mcp] @ file:///absolute/path/to/WHEEL_FILENAME.whl"
```

With standard Python tooling, use a dedicated virtual environment:

```bash
python3 -m venv /absolute/path/to/fetchcore-venv
/absolute/path/to/fetchcore-venv/bin/python -m pip install '/absolute/path/to/WHEEL_FILENAME.whl[mcp]'
export PATH="/absolute/path/to/fetchcore-venv/bin:$PATH"
```

The base wheel depends on Click and PyYAML. The `mcp` extra adds the MCP SDK
and its dependencies. CLI-only use can install the wheel without the extra.
The user installation uses neither a FetchCore checkout nor contributor extras.

### Install from the source distribution

To install from the verified `.tar.gz` instead, create a fresh virtual
environment and give the archive directly to pip. Use the actual filename.
Pip builds a wheel from the archive in an isolated build environment and may
need network access to obtain the build and runtime dependencies.

```bash
python3 -m venv /absolute/path/to/fetchcore-venv
/absolute/path/to/fetchcore-venv/bin/python -m pip install '/absolute/path/to/SDIST_FILENAME.tar.gz[mcp]'
export PATH="/absolute/path/to/fetchcore-venv/bin:$PATH"
```

## Local workspace

From the repository you want to query:

```bash
fetchcore repo add .
fetchcore search "authenticate" --repo owner/project
```

Use the identity printed by registration in place of `owner/project`. Run a
search with a term found in the project. Each human-readable hit includes a
**Source command** for exact lines when its source reference is usable. For JSON,
pass `--json`. To select F1 v1, pass `--response-format f1`.

Local is the default backend when there is no operator override. It scans the
authorized workspace at query time with bounded lexical matching and exact
file targeting. Evidence includes source references and checksums for the
observed bytes. A Git revision identifies the observed HEAD, and dirty files
may differ from that commit. For a stricter source read, pass the returned
revision and the whole-file checksum (`metadata.document_checksum` on Local).
A process restart preserves the registry. A later search reads the current
workspace. It does not build a projection or run incremental sync. Use Server
for a persistent, revisioned index and its explicit update lifecycle.

| Capability | Local workspace | Server with compatible Solr |
| --- | --- | --- |
| Dependencies | Python package, Git for Git identity and revision | Python package and an owned Solr resource |
| Retrieval | Bounded lexical workspace scan and exact file targeting | Indexed lexical and targeted retrieval. Dense and hybrid require a configured embedding deployment |
| Evidence | Source refs, spans, observed HEAD and checksums | Canonical typed knowledge and provenance from the snapshot |
| Dedicated symbols and relations | Unavailable | `find-symbol` and one-hop `get-related` with structural coverage |
| Graph navigation | Unavailable | Optional SolrCloud graph projection with its own explicit lifecycle |
| Restart and updates | Registry persists. Each search reads the workspace again | Registry and backend projection persist. Explicit compatible incremental sync |
| MCP, source and F1 | Available | Available under the selected repository and snapshot |

## Connect a stdio client

Configure the client to launch the absolute executable path shown by
`command -v fetchcore-mcp`, using a command and argument list such as:

```json
{
  "command": "/absolute/path/to/fetchcore-mcp",
  "args": ["--repo", "owner/project", "--allowed-root", "/absolute/path/to/project"]
}
```

**Local** needs these settings only. For **Server**, append
`"--config", "/absolute/private/runtime.yaml"` to the arguments. Client
configuration keys vary. The bound repository can be omitted from tool
requests. Use `search` with `response_format: "f1"` when desired and use
`get_source` with the result's source reference, revision and available
whole-file checksum. The shared [consumer skill](consumer-retrieval-skill.md)
is optional guidance for agents that already have an MCP connection.

The registry is read from the same cache for CLI and stdio. If registration
used a custom `--cache-root` or `FETCHCORE_REPOSITORY_CACHE`, configure the
same cache in the client. With `--repo`, an explicit allowed root is useful
because a client may start stdio outside the repository. The default root is
the process working directory. For other source types and explicit workspace
bindings use the [MCP operator configuration](mcp.md#local-stdio-server).

## Server with an owned Solr resource

Use a dedicated compatible Solr resource. Docker Compose is an option for a
local SolrCloud service with persistent storage. The same path works with an
already compatible external resource. The lexical configuration below needs no
embedding provider. See [shared development infrastructure](shared-development-infrastructure.md)
for Compose, or the [owned provisioning example](#owned-provisioning) for an
isolated test.

Keep an operator YAML outside the repository. For example:

```yaml
version: 1
runtime:
  backend: solr
backends:
  solr:
    url: http://127.0.0.1:18983/solr
    collection: fetchcore-my-project
    deployment_mode: solrcloud
```

Replace the connection values with the actual endpoint, resource and
deployment mode. Run from the project or pass the same explicit allowed root
to each registered command. The config precedence is defaults, operator YAML,
environment, then explicit caller overrides.

```bash
export FETCHCORE_CONFIG=/absolute/private/runtime.yaml
fetchcore repo add .
fetchcore index rebuild owner/project
fetchcore search "authenticate" --repo owner/project
```

Optional checks include `fetchcore doctor`, `fetchcore index plan owner/project`
before rebuild, and `fetchcore readiness --repo owner/project` afterward.
These commands use the same settings and still report missing, stale and
incompatible snapshots explicitly. The readiness command observes the current
registered workspace revision. With an explicit operator binding, readiness
can also be called without `--repo`, using the configured workspace, repository
and revision.

After a committed edit in the workspace, run the following explicitly:

```bash
fetchcore index plan owner/project
fetchcore index sync owner/project
fetchcore readiness --repo owner/project
```

A repeated compatible sync with unchanged inputs reports `noop` and zero
document writes. Missing or incompatible snapshots require an explicit
rebuild. Back up the registry and the Server data together. Keep the backend
volume/resource when restarting. For pinned, committed-only materializations,
use [sync for one authorized Git branch](repository-indexing.md#synchronize-one-authorized-branch).

### Owned provisioning

The installed wheel contains the Solr configset. The existing `prepare`
operation defaults to reuse. To create a disposable owned SolrCloud service,
use explicit creation flags and a verified image digest:

```bash
/absolute/fetchcore-venv/bin/python -m fetchcore.operational.solr_runtime prepare \
  --solr-url http://127.0.0.1:18984/solr \
  --deployment-mode solrcloud \
  --resource fetchcore-my-project --repository owner/project \
  --configset fetchcore-projection-v3 \
  --provision-mode provision_if_missing --create-if-missing \
  --owner-token my-local-run \
  --solr-image 'solr:9.10.1@sha256:<verified-64-hex-digest>' \
  --output-json /absolute/private/solr-state.json \
  --output-env /absolute/private/solr-state.env
```

Use the returned endpoint and resource in your YAML. The disposable service
lifetime is separate from the Compose-backed persistent profile. Reusing a
running SolrCloud service requires the compatible configset to be present
before creating a new collection. For recovery use [the lifecycle guide](repository-indexing.md)
and [runtime diagnostics](runtime-configuration.md), keeping repository
admission policy separate from operator endpoints and credentials.
