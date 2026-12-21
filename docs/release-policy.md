# FetchCore release and versioning policy

**Status:** active versioning policy after the retirement of the original technical preview.

## Sanitized successor

- The v0.0.1 release identity is retired. Preserve the existing annotated tag as a historical reference and retain the legacy draft and original evidence in their existing custody. The workflow rejects any publication under v0.0.1 and blocks successor publication while a public v0.0.1 release exists.
- Prepare v0.0.2 in a patch version PR based on sanitized `master`. Use `python -m scripts.ci.release_version prepare 0.0.2` and the reviewed [technical overview](releases/initial-release.md). The workflow excludes the historical v0.0.1 tag from release version selection. With no other eligible release tag, the expected successor is v0.0.2 with the default patch behavior.
- The release workflow requires a protected merge for the candidate, an exact successful master CI run and functional self-dogfood at the same SHA. If a release-readiness PR advances `master` after the version PR, qualify the corrective merge with the declared version and rerun all release checks on its SHA.

### Candidate verification and publication

1. Merge the approved version PR through the protected path and record its resulting master SHA, CI run and dogfood outcome.
2. Dispatch the existing release workflow with `prepare_only=true` to validate and retain the candidate artifacts and evidence without creating a tag or public release.

   ```bash
   gh workflow run release.yml --repo oalangomes/fetchcore --ref master \
     -f release_sha="$release_sha" -f release_ci_run="$ci_run_id" \
     -F prepare_only=true
   ```

3. Review the candidate evidence and obtain explicit approval for publication. Dispatch the same workflow with the still-current master SHA, the corresponding successful CI run ID and `prepare_only=false`. The workflow verifies the inputs again.
4. Observe the run. Verify the annotated tag, all five downloaded assets, their new SHA-256 manifest and the source binding in the new release evidence. The retired version's checksums and proof are not eligible as v0.0.2 evidence.

## Subsequent versions

The maintainer prepares each subsequent version in its own PR using
`python -m scripts.ci.release_version prepare VERSION`, with a concrete version
such as `0.0.2`. Refresh any stale README translation before running the command.
Carry the release label from the changes selected for that
version to the version PR. A change labeled `release:skip` does not call for a
version PR on its own. Record the changes selected for a grouped release in the
version PR.

The workflow runs only through explicit dispatch after the version PR passes the
protected merge path. It checks the label on the merged version PR against the
previous published version and the declared package version. Patch is the
default when the PR has no release label. Use the same SHA and CI approval procedure.

| PR label | Version behavior | Use |
| --- | --- | --- |
| None | Patch (e.g., `v0.0.1` → `v0.0.2`) | Ordinary changes, including fixes and compatible functionality |
| `release:minor` | Minor (e.g., `v0.0.2` → `v0.1.0`) | Deliberately grouped/new product capability |
| `release:major` | Major (e.g., `v0.1.0` → `v1.0.0`) | Explicitly authorized major compatibility milestone |
| `release:skip` | No release | Purely administrative changes that do not change user-visible behavior or contracts |

**Choose labels before merging.** Use at most one of `release:skip`, `release:minor` or `release:major`. The workflow rejects conflicts. The protected merge and CI requirements apply to every label.

Use `release:skip` for changes such as housekeeping-only documentation formatting, issue templates, labels, or CI metadata that do not affect the tested product. **Do not** skip when the PR changes CLI/MCP/SDK behavior, retrieval semantics, indexing results, persistent schemas, compatibility, security, packaging, installation, or benchmarks that establish product claims. If uncertain, retain the default patch release.

GitHub-generated release notes group PRs using [`.github/release.yml`](../.github/release.yml) and omit `release:skip` PRs from the generated changelog. A skipped merge remains visible in Git history, and its changes are included in subsequent source snapshots.

## Release gates and provenance

- A version is an immutable, annotated tag pointing at a specific validated release commit, not a label for all work that happened since the last PR.
- Publication requires a single identifiable merged version PR, a matching `master` commit and a successful CI result for the corresponding SHA. The workflow also checks the version in both READMEs and verifies the PT-BR localization hashes before downloading candidates.
- Keep canonical repository/revision/source provenance and backend-neutral contracts intact; any retrieval improvement needs comparative evidence against the baseline.
- Do not force-push or silently publish from an incompatible schema, ambiguous commit, failed CI or tag/version mismatch.
- The release process never owns agent lifecycle, result satisfaction or authority.

## Candidate artifacts and publication

For a release commit, the publication workflow downloads `python-distributions`
and the complete installed-artifact matrix from the successful CI run selected
at dispatch. It rejects source/version mismatches, inconsistent runtime reports,
failed console/MCP checks, and candidate filenames, types or checksums that disagree
with the installed-artifact evidence. A successful functional self-dogfood run
for the same SHA is also required.

The release container uses `Dockerfile.release`: it installs the verified wheel
without rebuilding FetchCore from source, includes the MCP extra, carries OCI
source/revision/version labels and runs as UID 10001. Before publication it
must pass the same import/version/CLI/runtime/MCP/configset smoke as the Python
artifacts, plus the non-root check.

All three candidates are published as GitHub Release assets using the job-scoped
`GITHUB_TOKEN`. The container is a Docker image archive
`fetchcore-v<version>-container.tar`, tagged `fetchcore:v<version>`; consumers use
`docker load --input <archive>`. The exported archive is loaded and smoked before
publication. No new package registry or publication secret is required.
The image ID reported by Docker, archive/Python artifact SHA-256 checksums,
runtime versions, dependency inventories and smoke observations are retained in
`release-evidence.json`, with `SHA256SUMS`. Both files record the same verified
candidate digests. An image ID is not a registry manifest
digest; this pipeline does not claim or fabricate a registry digest. This evidence
establishes traceability, not artifact trust or retrieval quality.

The GitHub Release stays draft until all assets are attached. A failed validation
or upload cannot mark it complete. A retry encountering an existing release stops before downloading candidates
and preserves its assets. A partial publication can leave a tag or draft. The
release owner first verifies the tag SHA and inspects the existing draft and the
`release-candidate-v<version>-attempt-<attempt>` artifact from the failed run.
If only the correct tag exists and the approved SHA is still `master`, retry
with the same SHA and CI run ID. If a draft exists,
compare every uploaded asset with the validated candidate, then attach only
missing assets and publish the draft after all checksums match. A mismatched tag
or asset calls for explicit reconciliation by the owner. Preserve the tag and
existing assets for investigation. Publication does not deploy or modify
OPERATIONAL backend resources.

Source implementation and local smoke evidence do not close the operational
acceptance of #132/#135/#136: the approved first publication still needs an actual
successful workflow run and a GitHub Release containing the validated assets.

The publication workflow is [`.github/workflows/release.yml`](../.github/workflows/release.yml).
