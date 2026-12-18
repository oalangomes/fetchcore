# FetchCore v0.0.2 — sanitized technical preview

This patch release prepares the public distribution from the sanitized history following the remediation of archived benchmark evidence. The prior version is retired; its original evidence is retained in restricted custody.

## Included capabilities

- Canonical repository knowledge with identity, revision, spans and checksums.
- Backend-neutral retrieval, typed evidence and rebuildable projections.
- CLI, Python SDK and scoped MCP retrieval, including symbol and relation navigation where supported.
- Developer Local SQLite with lexical retrieval and optional exact vector and hybrid modes. The Server profile supports SolrCloud.

The release does not add retrieval features. It retains the existing contracts, including explicit source provenance and bounded retrieval.

## Validation and distribution

Follow the [public demonstration](../guides/public-demo-v0.0.2.md) on a pinned public corpus and the [release policy](../release-policy.md). The published version requires its own source revision, candidate evidence, checksums and installed-artifact validation. The release provides a wheel, source distribution, container archive, evidence and checksum manifest after approval.
