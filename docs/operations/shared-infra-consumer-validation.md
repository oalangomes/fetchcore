# Shared infrastructure consumer validation (PR #183)

This report covers the branch after merging the current `master`. The initial
[consumer audit](shared-infra-consumer-audit.md) was written before implementation.
`PASS` means the stated surface was verified at the named boundary. `BLOCKED`
means the external execution prerequisite is absent; it is not a green runtime
claim. `NOT APPLICABLE` means no separate live service exists at that boundary.

| Consumer | Configuration migrated | Tests | Real smoke | Compatibility |
| --- | --- | --- | --- | --- |
| Compose | PASS: app overlay attaches API/MCP to the existing environment network; web keeps project private DNS; DEV/BENCH ports and resources differ. | PASS: routing, ownership, network and Compose rendering. | PASS: one shared Solr instance, separate DEV/BENCH app projects; restart retained the BENCH snapshot and fingerprint. | PASS: root and explorer legacy entry points remain for CI. |
| Search Lab | PASS: authorized environment, backend, repository, revision, resource, capabilities, readiness checks and fingerprints are exposed. | PASS: Vitest and Playwright, including unavailable target behavior. | PASS: BENCH and DEV pages used their own API targets; BENCH search returned a source; absent OPERATIONAL snapshot remained not ready. | PASS: no arbitrary browser endpoint or repository selection. |
| Repository learning | PASS: FetchCore wrapper inherits the explicit Solr BENCH endpoint/resource and rejects unsupported backend selection. | PASS: wrapper routing and existing protocol tests. | BLOCKED: end-to-end study requires a fresh external Codex and ai-memory run, which was not launched as infrastructure smoke. | PASS: historical default and artifacts remain available. |
| Hosted CI | PASS: self-dogfood and explorer retain run-owned ephemeral Solr and existing triggers. | PASS: workflow structure and gate execution tests. | PASS: `runnerctl ci watch . --pr 183 --json` reported all three observed workflows successful on commit `8300793`. | PASS: no local developer endpoint became a hosted dependency. |
| Operational Actions | PASS: isolated URL/resource, `reuse_only`, no implicit creation, compatible existing snapshot gate before sync. | PASS: workflow caller and pass/fail gate tests. | BLOCKED: the isolated operational Solr instance has no indexed core/snapshot; explicit operator provisioning and migration are required. | PASS: ephemeral hosted caller does not enable the persistent snapshot gate. |
| Documentation | PASS: daily DEV/BENCH/OPERATIONAL paths, Search Lab, benchmark policy, self-hosted migration and legacy scope are documented. | PASS: link and documentation checks. | NOT APPLICABLE: operational commands above were exercised at their respective surfaces. | PASS: frozen and migration documents retained. |

## Live boundaries

The corresponding private-corpus evidence is retained in the restricted archive.

## Validation commands

`make compose-config`, Ruff, mypy (178 source files), Python package wheel/sdist
build and `scripts/check_docs.py` (63 Markdown files) passed. `python -m pytest -q`
passed with 1,021 tests and 7 skips. The frontend passed 61 Vitest tests,
TypeScript/Vite build and 8 Playwright tests against a real BENCH Solr core.
`git diff --check` passed. The live BENCH output and sidecar were written outside
the repository under `/tmp/fetchcore-bench-routed-183/V0.1/`; no frozen artifact
was overwritten. Repository-mapped runner preflight passed. The remote PR watcher
reported success for all three observed workflows on commit `8300793`; the
OPERATIONAL deployment workflow remains separately blocked by its absent snapshot.
