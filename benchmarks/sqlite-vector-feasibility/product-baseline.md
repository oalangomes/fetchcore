# Frozen SQLite Vector v2 product baseline

Frozen on 2026-12-11. This record pins the installed product qualification for optional SQLite vector retrieval.

| Product identity | Commit |
| --- | --- |
| Squash on `master` | `2d661b86fdf0095104a4ea812f0b2acb5db331b4` |
| Validated head of [PR #295](https://github.com/oalangomes/fetchcore/pull/295) | `61892b4dd63c59d759ee2fc3412b0705da1ab681` |
| Corpus measurement wheel source | `99055192c04071b673f0016179fb6744cdc226d4` |
| Native smoke wheel source | `2ddab99c46d1973de247900f8979df1d7aaa69ae` |

The squash and validated PR head have identical Git trees. The measurements and native smoke retain their original wheel identities and SHA-256 values in the [product manifest](product-evidence/manifest.json).

## Qualified scope

The product configuration uses sqlite-vec 0.1.9, vec0 chunks of 64 positions, exact vector acquisition, scope filters before the cutoff and deterministic ties. It retains embeddinggemma at 768 dimensions and the existing RRF kernel. SQLite lexical is the default mode. Dense and hybrid require explicit enablement.

| NeuroTrack canonical metric | Frozen product result |
| --- | --- |
| Recovered at K=20, lexical / dense / hybrid | 29/42 / 35/42 / 38/42 |
| Dense acquisition recall vs. exact oracle at K=20 / K=80 | 1.00 / 1.00 |
| SDK vector acquisition p95, dense / hybrid | 35.0 ms / 32.1 ms |
| SDK hybrid without provider, p95 / p99 | 117.8 ms / 246.4 ms |

SDK, CLI and stdio MCP agreed on ranked identities and provenance for the measured cases. The latency limits apply to the SDK. The [qualification report](product-results.md) publishes CLI and MCP wall latency separately and records the executed Linux x86-64 (WSL) and Windows AMD64 smoke matrix.

## Verify the archived evidence

Run from the directory containing this record.

```bash
sha256sum -c artifacts/SHA256SUMS
(cd performance && sha256sum -c artifacts/SHA256SUMS)
sha256sum -c product-evidence/SHA256SUMS
```

The [scalar feasibility result](RESULTS.md) retains **DEFER**. The [exact vec0 BENCH qualification](performance/RESULTS.md) retains **PROMOTE**. The versioned [product aggregate](product-evidence/aggregate.json) and its manifest form the frozen product evidence. Private corpus content, queries, vectors and individual result sets remain in the authorized BENCH workspace.
