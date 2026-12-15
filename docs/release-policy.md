# FetchCore release and versioning policy

**Status:** active versioning policy for the initial `v0.0.1` bootstrap and subsequent releases.

## First release: a single baseline

- Prior commits and merged PRs remain traceable in Git. Do **not** create retroactive version tags for each previous merge.
- The maintainer runs `python -m scripts.ci.release_version prepare 0.0.1` in a branch and opens a version-only PR. The command updates `pyproject.toml`, both READMEs and the PT-BR localization metadata. Leave release labels unset for bootstrap and squash-merge the PR through the normal `master` protections. The resulting `master` commit is the release candidate.
- The first publication requires deliberate `workflow_dispatch` of **Publish FetchCore release** with that exact SHA and its successful `master` CI run ID. Merging the version PR and passing its post-merge checks leave publication pending.
- Initial notes combine the curated [v0.0.1 technical overview](releases/initial-release.md) with GitHub-generated merged PR history. The workflow pins links into the repository to the approved SHA.

### First publication checklist

1. The release owner confirms public repository visibility, MIT license, the installed-artifact Developer Local walkthrough and the scope of the initial notes. Review the target `master` SHA and confirm that `v0.0.1` and its release are absent for a fresh run.
2. Merge the version-only PR and record the resulting full SHA, successful **CI** run ID, successful **FetchCore self dogfood** run, and any observational evaluation misses. Both runs must refer to that `master` SHA. Verify the Python artifact reports for that run and record explicit owner approval to publish `v0.0.1` from that SHA.
3. With approval, dispatch the publication workflow on `master`. Set `release_sha` to the approved SHA and `release_ci_run` to the recorded CI run ID. The workflow rejects a stale SHA, an ineligible CI run or an unversioned tree before processing candidates.

   ```bash
   gh workflow run release.yml --repo oalangomes/fetchcore --ref master \
     -f release_sha="$release_sha" -f release_ci_run="$ci_run_id"
   ```

4. Observe the run. Confirm the annotated tag resolves to the approved SHA and the public release contains the wheel, sdist, Docker archive, `release-evidence.json` and `SHA256SUMS`. Download the five assets and verify `sha256sum --check SHA256SUMS`. Record the final SHA, run and release URL before announcing it.

## After the bootstrap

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
default when the PR has no release label. Use the same SHA and CI approval
procedure as for the first release.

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
