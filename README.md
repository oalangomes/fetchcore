# FetchCore

<p align="center"><a href="README.md">English</a> · <a href="README.pt-BR.md">Português (Brasil)</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/lockup-horizontal-inverse.svg">
    <img src="assets/brand/lockup-horizontal.svg" alt="FetchCore — Repositories into evidence" width="420">
  </picture>
</p>
<p align="center">Code intelligence and repository knowledge infrastructure for AI-assisted software engineering.</p>

<p align="center">
  <a href="pyproject.toml"><img alt="Python 3.11–3.15" src="https://img.shields.io/badge/Python-3.11–3.15-2563EB"></a>
  <a href="docs/release-policy.md"><img alt="Technical preview" src="https://img.shields.io/badge/status-technical%20preview-F59E0B"></a>
  <a href="docs/guides/mcp.md"><img alt="MCP support" src="https://img.shields.io/badge/interface-MCP-0D9488"></a>
  <a href="docs/architecture/overview.md"><img alt="Backend neutral" src="https://img.shields.io/badge/design-backend--neutral-475569"></a>
</p>

<p align="center">
  <a href="https://oalangomes.github.io/fetchcore/">Official website</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/guides/public-demo-v0.0.2.md">Public demo</a> ·
  <a href="#how-it-works">Architecture</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="docs/benchmarks/baseline-v1.md">Benchmarks</a>
</p>

---

FetchCore turns software repositories into **canonical, typed and traceable technical knowledge**. It preserves repository identity, revision, path, span and checksums in evidence; lexical, vector and graph indexes are rebuildable projections. CLI, Python SDK and MCP expose bounded retrieval to developer tools and coding agents.

**One repository knowledge boundary. Multiple retrieval backends. Any consumer.**

## Public release: v0.0.2

FetchCore is at `0.0.2`.

The sanitized technical preview is distributed on GitHub after release approval. Its artifacts are a Python wheel, source distribution, validated container archive, SHA-256 manifest and release evidence. FetchCore is **not published to PyPI or GHCR**; install from the GitHub release assets.

- [Release notes and all assets](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2)
- [Download the Python wheel](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-0.0.2-py3-none-any.whl)
- [Source distribution](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-0.0.2.tar.gz)
- [Validated container archive](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/fetchcore-v0.0.2-container.tar)
- [SHA-256 manifest](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/SHA256SUMS)
- [Release evidence](https://github.com/oalangomes/fetchcore/releases/download/v0.0.2/release-evidence.json)

Verify the wheel against the v0.0.2 release manifest once the release is published.

Follow the [pinned v0.0.2 public demo](docs/guides/public-demo-v0.0.2.md) to reproduce registration, SQLite indexing, search, symbols, relations, provenance and MCP integration.

## Why FetchCore?

| | What it means |
| --- | --- |
| **Evidence, not guesses** | Results carry source identity and provenance so consumers can inspect where technical context came from. |
| **Canonical first** | Repository Knowledge is independent of the index; lexical and vector stores are rebuildable projections. |
| **Retrieval without lock-in** | Backend adapters and capabilities keep the application contract separate from Solr, OpenSearch, Qdrant and local implementations. |
| **Measurable changes** | Frozen benchmark inputs and retrieval telemetry make quality and efficiency changes testable. |
| **Headless by design** | CLI exposes repository registration, explicit indexing, scoped `search`/`source` and diagnostics; MCP and Python services serve retrieval to tools. |

## How it works

```mermaid
flowchart LR
    A["Git / local repositories"] --> B["Registry + RepositoryIndexer"]
    B --> C["Canonical Repository Knowledge"]
    C --> D["Projection v3"]
    C --> I["GraphProjection v1"]
    I --> J["Optional bounded knowledge map"]
    J --> G
    D --> E["Lexical / vector stores"]
    E --> F["Backend-neutral retrieval"]
    F --> G["CLI / MCP / Python consumers"]
    B -. "Operations" .-> H["FetchCore CLI"]
```

**Repository knowledge is canonical; search, vector and graph indexes are replaceable projections.** Graph navigation uses exact resolved relations, within explicit budgets and a compatible SolrCloud generation. Backend scores describe candidate ranking, not semantic authority.

> **retrieval ≠ satisfaction ≠ authority**  
> FetchCore acquires evidence. Consumers decide whether it satisfies their task and what to do with it.

## What FetchCore is — and is not

FetchCore is **repository knowledge and retrieval infrastructure**. It registers repository sources, acquires canonical typed knowledge with repository/revision provenance, maintains rebuildable retrieval projections, and returns bounded evidence candidates.

It is **not** an agent framework, a task planner, an artifact-approval system or an execution authority. Backend relevance scores are ranking signals, not the truth of the consumer's task.

## Quick start

Use CPython 3.11–3.15, Git and the published wheel. Run these commands in Bash (Linux, macOS or WSL):

```bash
(
  set -e
  WHEEL=fetchcore-0.0.2-py3-none-any.whl
  BASE="https://github.com/oalangomes/fetchcore/releases/download/v0.0.2"
  curl -fL "$BASE/$WHEEL" -o "$WHEEL"
  curl -fL "$BASE/SHA256SUMS" -o SHA256SUMS
  CHECKSUM_ENTRY="$(awk -v file="$WHEEL" '$2 == file || $2 == "*" file {print; ++n} END {if (n != 1) exit 1}' SHA256SUMS)"
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s\n' "$CHECKSUM_ENTRY" | sha256sum --check
  else
    printf '%s\n' "$CHECKSUM_ENTRY" | shasum -a 256 --check
  fi
  uv tool install "fetchcore[mcp] @ file://$(pwd)/$WHEEL"
)
fetchcore repo add .
fetchcore search "authenticate" --repo owner/project
```

The wheel is a release asset, not a PyPI install. For additional non-Python structural grammars, install the `structure` extra as well. The [public demo](docs/guides/public-demo-v0.0.2.md) uses a fixed public repository revision and a persistent SQLite profile.

Replace `owner/project` with the identity printed by registration and `authenticate` with a term found in the repository. Copy the command under `Open source` to read the exact lines. The default `local-semantic` backend scans the workspace lexically on each request and needs only the registered source. It sees workspace edits on the next search.

Configure a stdio MCP client with the absolute `fetchcore-mcp` executable and arguments `--repo owner/project --allowed-root /absolute/path/to/project`. The registry supplies the workspace and repository identity. The client can use `search` and `get_source` immediately.

For a persistent index with incremental sync, select [Developer Local with SQLite](docs/guides/developer-local-sqlite.md) or use a [Server profile with an owned Solr resource](docs/guides/developer-local.md#server-with-an-owned-solr-resource). Publish the initial index explicitly with `fetchcore index rebuild owner/project`. SQLite uses lexical retrieval by default and offers exact dense and hybrid/RRF as opt-in modes.

## Current vs planned

| Area | Availability | Product boundary |
| --- | --- | --- |
| Repository registry | **Current** | Local/Git registration, materialization, safe roots; no implicit indexing |
| Canonical knowledge | **Current** | Typed evidence, source/revision provenance, symbols and relations |
| Indexing | **Current with SQLite and compatible Server backends** | Projection v3, explicit initial rebuild, compatible incremental sync |
| Retrieval | **Current, capability-dependent** | Local workspace lexical scan, indexed SQLite lexical with optional exact dense and hybrid/RRF, and modes advertised by Server backends |
| CLI | **Current** | `repo`, `index`, scoped `search`/`source`, `config`, `doctor`, `readiness`, `capabilities` |
| MCP stdio | **Current** | `search` and `get_source` with an authorized repository binding |
| Dedicated symbol tools | **Current** | `find_symbol` and `get_related` 1-hop with canonical identity and coverage |
| Federated multi-repository retrieval | **Planned** | Bounded repository routing and cross-repository fusion with source provenance |
| Graph knowledge maps | **Current, optional SolrCloud** | `navigate_graph` composes up to three hops from an exact canonical seed; unavailable or stale graph fails explicitly |

Backend indexes are rebuildable projections, not semantic authorities. **retrieval ≠ satisfaction ≠ authority**. The consumer retains task satisfaction, approvals and execution decisions.

## Known limitations

- Structural coverage depends on the available language extractor; responses expose partial or unknown coverage rather than implying universal AST support.
- SQLite is a local persistent profile with lexical retrieval by default and opt-in exact dense/hybrid modes; graph navigation is not a SQLite capability.
- Graph knowledge maps are optional, bounded and currently tied to a compatible SolrCloud generation.
- Federated multi-repository retrieval remains planned.
- Search scores rank candidates. They do not establish semantic correctness, task satisfaction or execution authority.

## Roadmap

Start with [local adoption on existing repositories](docs/guides/developer-local-sqlite.md#adopt-across-existing-repositories) using the installed version. Use the [frozen SQLite Vector v2 baseline](benchmarks/sqlite-vector-feasibility/product-baseline.md) as the reference for the delivered opt-in modes.

Collect evidence gaps from real coding tasks before selecting the next increment. Focus on flow mapping with traceable relationships, impact analysis with visible coverage and gaps, and federated search with bounded scope and repository provenance. Prioritize reproducible cases that recur across tasks or repositories. Track implementation and acceptance in the corresponding issues.

## Explore the project

- [Getting started](docs/guides/getting-started.md) — install, configure and run the supported development paths.
- [Developer Local installation contract](docs/guides/developer-local.md) — isolated installation, explicit indexing and first evidence sequence.
- [Architecture](docs/architecture/overview.md) — canonical knowledge, projections and component boundaries.
- [Contracts and capabilities](docs/reference/contracts.md) — the typed API surface and backend negotiation model.
- [MCP integration](docs/guides/mcp.md) — connect a consumer and retrieve bounded source evidence.
- [Consumer retrieval skill](docs/guides/consumer-retrieval-skill.md) — versioned guidance and a shared installation source for MCP clients.
- [Benchmarks](docs/benchmarks/baseline-v1.md) — read the baseline protocol and its distribution status.
- [Release policy](docs/release-policy.md) — technical preview, initial bootstrap and versioning rules.
- [Documentation index](docs/README.md) — guides, references, ADRs, migrations and historical extraction records.
- [Visual identity](assets/brand/README.md) — SVG marks, GitHub avatar, palette, accessibility and asset provenance.
- [MIT license](LICENSE) · [Contributing](CONTRIBUTING.md) · [Security reporting](SECURITY.md) — reuse, contributions and responsible disclosure.

## Project status

FetchCore `v0.0.2` is the sanitized **technical preview**; published assets are available through its release page after approval. APIs are evolving and backend capabilities vary; start with the [release](https://github.com/oalangomes/fetchcore/releases/tag/v0.0.2) and [reproducible demo](docs/guides/public-demo-v0.0.2.md).

**Built for reusable repository evidence — not another agent framework.**
