# Worked retrieval calls

These are contract examples with placeholders, not claims about a populated index. Replace `owner/repo`, revisions, checksums and symbol IDs with values observed in the authorized response. Each JSON block is a tool name and its MCP arguments. A tool error remains an error; a partial response remains inconclusive.

## Known source

Input: a known `repository://owner/repo/src/config.py` and its observed revision/checksum. Read only the relevant lines.

```json
{"tool":"get_source","arguments":{"source_ref":"repository://owner/repo/src/config.py","repository":"owner/repo","revision":"<observed-revision>","checksum":"sha256:<observed-checksum>","line_start":20,"line_end":40}}
```

Expected: matching repository/revision and a bounded span, possibly `truncated`. A changed source or revision fails; do not drop the preconditions to make the call succeed. Contract: `tests/contract/cli/test_repository_retrieval_cli.py` (`test_cli_composition_and_mcp_share_search_and_source_application_semantics`, `test_local_source_rejects_search_revision_after_workspace_advances`).

## Conceptual question and multi-file discovery

Input: “Where is runtime configuration resolved?” Start with a bounded query; inspect distinct `source_ref` values before opening selected files.

```json
{"tool":"search","arguments":{"query":"runtime configuration resolution","repository":"owner/repo","limit":5}}
```

Expected: up to five candidates with whatever revision, checksum, spans and match evidence the backend actually returns. For a multi-file question, retain separate source identities, then read only relevant spans with `get_source` as above. Empty results do not prove complete corpus coverage. Contract: `tests/contract/cli/test_repository_retrieval_cli.py` (`test_cli_composition_and_mcp_share_search_and_source_application_semantics`).

## Known symbol and observed relationship

Input: an exact symbol name. Select one returned canonical `identity`; keep homonyms distinct.

```json
{"tool":"find_symbol","arguments":{"name":"catalog.Client.Fetch","repository":"owner/repo","revision":"<indexed-revision>","limit":5}}
```

```json
{"tool":"get_related","arguments":{"source":"symbol:v1:sha256:<returned-64-hex-id>","repository":"owner/repo","revision":"<indexed-revision>","relation_types":["calls"],"direction":"outgoing","depth":1,"limit":10}}
```

Expected: exact candidates and then observed relations with `coverage`, `status` and provenance. `unsupported`/`partial` and unresolved targets remain visible. Contract: `tests/contract/serving/test_structural_navigation.py` (`test_partial_and_unsupported_are_not_false_misses`, `test_related_output_bound_and_adapter_parity`).

## Possible impact from a changed span

Input: changed lines 20–25 in a file from the authorized target snapshot.

```json
{"tool":"analyze_impact","arguments":{"repository":"owner/repo","target_revision":"<indexed-revision>","changes":[{"path":"src/config.py","line_start":20,"line_end":25}],"relation_types":["calls","tests"],"depth":2,"limit":12,"expansion_budget":16}}
```

Use `changed_symbols`, `possible_impacts` and `related_tests` alongside coverage, truncation and the paths' provenance. The consumer decides the next investigation.

## Optional structural path

Input: an exact canonical seed identity and an available, current Solr graph generation.

```json
{"tool":"navigate_graph","arguments":{"seed":"symbol:v1:sha256:<returned-64-hex-id>","repository":"owner/repo","revision":"<indexed-revision>","depth":2,"max_nodes":20,"max_edges":30,"max_paths":30,"expansion_budget":20}}
```

Expected: a bounded evidence map or an explicit capability/staleness error. `partial` and diagnostics do not prove there is no path. Contract: `tests/contract/serving/test_graph_navigation.py` (`test_sdk_cli_mcp_return_the_same_bounded_map`).

## Deliberate broadening

Input: the first bounded query misses relevant evidence. State the new hypothesis (“configuration may be named runtime settings”) and change the query visibly; keep repository binding.

```json
{"tool":"search","arguments":{"query":"runtime settings loader","repository":"owner/repo","limit":8}}
```

Expected: a new bounded candidate set, not a claim that the first request's required semantics were silently weakened. Contract: `src/fetchcore/serving/mcp.py` (`search_tool`) and `src/fetchcore/application/service.py` (`search`). Consumer broadening is guidance, not a FetchCore-enforced quota.

## Unsupported capability, revision mismatch and incomplete coverage

Input: a requested relation depth of two, a stale source revision, or an unsupported/partial extraction.

```json
{"tool":"get_related","arguments":{"source":"repository://owner/repo/src/config.py","repository":"owner/repo","depth":2}}
```

```json
{"tool":"get_source","arguments":{"source_ref":"repository://owner/repo/src/config.py","repository":"owner/repo","revision":"<known-stale-revision>"}}
```

Expected: `get_related(depth=2)` fails with `unsupported_capability`; a known stale `get_source` revision fails with `source_revision_mismatch`. A `find_symbol` response may be `partial` or `unsupported` even with empty `results`. Report these states directly; do not reinterpret them as successful structural lookup. Contracts: `tests/contract/serving/test_structural_navigation.py` (`test_mcp_and_cli_errors_preserve_category`, `test_partial_and_unsupported_are_not_false_misses`) and `tests/contract/cli/test_repository_retrieval_cli.py` (`test_local_source_rejects_search_revision_after_workspace_advances`).

## Bounded filesystem fallback

Input: a known authorized workspace path `src/config.py` when the requested structural capability is unavailable or direct file inspection is more precise. In that workspace, run `rg -n -F 'runtime_settings' src/config.py` and read only the matched span. Expected: ordinary file evidence from the observed workspace revision, or an explicit missing path; it is not a FetchCore structural observation and carries no invented extraction coverage. Contract: this fallback uses the consumer's ordinary filesystem tools and must respect the same repository authorization and revision requirements as the task.
