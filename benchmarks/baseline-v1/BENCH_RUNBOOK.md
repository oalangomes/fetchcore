# baseline-v1 — BENCH run and publication runbook

The restricted archive contains the original runbook, inputs, observed backend identities and frozen output. Use the restored original checkout for an authorized replay.

Public CI uses synthetic fixtures for comparison and contract coverage.
For authorized frozen-artifact tests, set `FETCHCORE_PRIVATE_BENCHMARK_ROOT`
to the root of a restored private checkout before running pytest. The
variables and artifact paths in the archived runbook apply to that checkout.
