"""Publication gates must reject partial validation and substituted artifacts."""

from __future__ import annotations

import hashlib
import importlib.util
from itertools import combinations
import json
import os
from pathlib import Path
import shutil
import subprocess
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[1]
CONTAINER_FLAGS = ("container-smoke", "image", "image-id", "container-archive")


def release_module():
    spec = importlib.util.spec_from_file_location(
        "release_evidence", ROOT / "scripts/ci/release-evidence.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def candidates(tmp_path):
    module = release_module()
    dist = tmp_path / "dist"
    reports = tmp_path / "reports"
    dist.mkdir()
    reports.mkdir()
    artifacts = []
    for kind, filename in (("wheel", "candidate.whl"), ("sdist", "candidate.tar.gz")):
        (dist / filename).write_bytes(kind.encode())
        artifacts.append({"kind": kind, "filename": filename,
                          "sha256": hashlib.sha256(kind.encode()).hexdigest()})
    for runtime in sorted(module.SUPPORTED_PYTHONS):
        smoke = {"version": "0.0.1", "python": runtime + ".0",
                 "checks": dict.fromkeys(module.CHECKS, True),
                 "dependencies": [{"name": "fetchcore", "version": "0.0.1"}]}
        report = {"schema_version": 1, "kind": "fetchcore.release-artifacts",
                  "source_sha": "a" * 40, "version": "0.0.1",
                  "artifacts": [{**a, "smoke": smoke} for a in artifacts]}
        (reports / f"python-{runtime}.json").write_text(json.dumps(report))
    return module, dist, reports


def test_exact_candidates_are_traceable_and_deterministic(tmp_path):
    module, dist, reports = candidates(tmp_path)
    result = module.verify(dist, reports, "0.0.1", "a" * 40)
    assert result == module.verify(dist, reports, "0.0.1", "a" * 40)
    assert result["tag"] == "v0.0.1"
    assert len(result["artifacts"]) == 2
    assert len(result["python_validation"]) == len(module.SUPPORTED_PYTHONS)


@pytest.mark.parametrize(("change", "error"), [
    ("source", "source/version mismatch"),
    ("version", "Incomplete installed-artifact smoke"),
    ("entrypoint", "Incomplete installed-artifact smoke"),
    ("checksum", "Candidate checksums differ"),
    ("matrix", "Incomplete supported Python artifact matrix"),
    ("mixed_runtime", "Inconsistent or duplicate Python smoke evidence"),
    ("duplicate_runtime", "Inconsistent or duplicate Python smoke evidence"),
    ("mislabelled_runtime", "Python smoke evidence does not match report filename"),
    ("swapped_kind", "Candidate types differ"),
])
def test_publication_rejects_incomplete_or_mismatched_evidence(tmp_path, change, error):
    module, dist, reports = candidates(tmp_path)
    path = reports / "python-3.11.json"
    report = json.loads(path.read_text())
    if change == "source":
        report["source_sha"] = "b" * 40
    elif change == "version":
        report["artifacts"][0]["smoke"]["version"] = "0.0.2"
    elif change == "entrypoint":
        report["artifacts"][0]["smoke"]["checks"]["mcp_initialize"] = False
    elif change == "checksum":
        (dist / "candidate.whl").write_bytes(b"substituted after CI")
    elif change == "mixed_runtime":
        report["artifacts"][0]["smoke"]["python"] = "3.12.0"
    elif change == "duplicate_runtime":
        path = reports / "python-duplicate.json"
    elif change == "mislabelled_runtime":
        path.rename(reports / "python-3.10.json")
    elif change == "swapped_kind":
        report["artifacts"][0]["kind"], report["artifacts"][1]["kind"] = (
            report["artifacts"][1]["kind"], report["artifacts"][0]["kind"],
        )
    elif change == "matrix":
        path.unlink()
    if change not in ("matrix", "mislabelled_runtime"):
        path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match=error):
        module.verify(dist, reports, "0.0.1", "a" * 40)


def test_ci_support_matrix_agrees_with_metadata_and_release_gate():
    import tomllib
    import yaml
    from packaging.specifiers import SpecifierSet

    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    runtimes = set(ci["jobs"]["test"]["strategy"]["matrix"]["python"])
    assert runtimes == set(ci["jobs"]["artifact-smoke"]["strategy"]["matrix"]["python"])
    assert runtimes == release_module().SUPPORTED_PYTHONS
    requires = SpecifierSet(metadata["requires-python"])
    assert all((runtime + ".0") in requires for runtime in runtimes)
    assert "3.10.0" not in requires
    assert "3.16.0" not in requires


@pytest.mark.skipif(
    any(shutil.which(command) is None for command in ("bash", "git", "jq")),
    reason="The workflow gate requires Bash, Git and jq",
)
@pytest.mark.parametrize(("case", "expected_action"), [
    ("approved", "publish"),
    ("automatic", "skip"),
    ("missing_input", None),
    ("stale_sha", None),
    ("unversioned", None),
    ("pr_ci", None),
    ("failed_ci", None),
    ("other_workflow", None),
    ("tagged_automatic", "skip"),
    ("tag_only_retry", "publish"),
])
def test_first_release_decision_requires_approved_master_and_exact_ci(tmp_path, case, expected_action):
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    decision = next(step["run"] for step in workflow["jobs"]["publish"]["steps"] if step.get("id") == "decide")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "master")
    git("config", "user.name", "Release test")
    git("config", "user.email", "release-test@example.invalid")
    git("config", "commit.gpgsign", "false")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.0.1"\n')
    (tmp_path / "README.md").write_text("FetchCore is at `0.0.1`.\n")
    git("add", "pyproject.toml", "README.md")
    git("commit", "-qm", "chore(release): prepare v0.0.1")
    git("remote", "add", "origin", ".")
    sha = git("rev-parse", "HEAD")
    if case in {"tagged_automatic", "tag_only_retry"}:
        git("-c", "tag.gpgSign=false", "tag", "-am", "release", "v0.0.1")
    if case == "unversioned":
        (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0.dev0"\n')

    gh = tmp_path / "gh"
    gh.write_text(
        '#!/bin/sh\ncase "$2" in\n'
        '  */actions/runs/123) printf "%s\\n" "$TEST_RUN" ;;\n'
        '  */releases/tags/v0.0.1) printf "false\\n" ;;\n'
        '  *) exit 99 ;;\nesac\n',
    )
    gh.chmod(0o700)
    output = tmp_path / "decision"
    result = subprocess.run(
        ["bash", "-c", decision], cwd=tmp_path, capture_output=True, text=True,
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "EVENT": "workflow_run" if case in {"automatic", "tagged_automatic"} else "workflow_dispatch",
            "GITHUB_REF": "refs/heads/master",
            "GITHUB_SHA": sha,
            "GITHUB_REPOSITORY": "example/fetchcore",
            "GITHUB_OUTPUT": str(output),
            "CI_SHA": sha,
            "BOOTSTRAP_SHA": "a" * 40 if case == "stale_sha" else sha,
            "BOOTSTRAP_CI_RUN": "" if case == "missing_input" else "123",
            "TEST_RUN": json.dumps({
                "path": ".github/workflows/other.yml" if case == "other_workflow" else ".github/workflows/ci.yml",
                "head_sha": sha,
                "head_repository": {"full_name": "example/fetchcore"},
                "head_branch": "master",
                "event": "pull_request" if case == "pr_ci" else "push",
                "conclusion": "failure" if case == "failed_ci" else "success",
            }),
        }, check=False,
    )
    if expected_action is None:
        assert result.returncode == 1, result.stderr
        assert not output.exists()
    else:
        assert result.returncode == 0, result.stderr
        outputs = output.read_text().splitlines()
        assert f"action={expected_action}" in outputs
        if expected_action == "publish":
            assert outputs == ["action=publish", "tag=v0.0.1", "ci_run_id=123"]


def test_changed_candidate_cannot_produce_conflicting_manifest_and_checksums(tmp_path, monkeypatch):
    import sys

    module, dist, reports = candidates(tmp_path)
    verify = module.verify

    def verify_then_replace(*args):
        evidence = verify(*args)
        (dist / "candidate.whl").write_bytes(b"substituted after verification")
        return evidence

    output = dist / "release-evidence.json"
    monkeypatch.setattr(module, "verify", verify_then_replace)
    monkeypatch.setattr(sys, "argv", [
        "release-evidence.py", "--dist", str(dist), "--reports", str(reports),
        "--version", "0.0.1", "--source-sha", "a" * 40, "--output", str(output),
    ])
    with pytest.raises(ValueError, match="Candidate changed while composing release evidence"):
        module.main()
    assert not output.exists()
    assert not (dist / "SHA256SUMS").exists()


@pytest.mark.parametrize("flags", [
    pytest.param(flags, id="+".join(flags) or "python-only")
    for count in range(len(CONTAINER_FLAGS) + 1)
    for flags in combinations(CONTAINER_FLAGS, count)
])
def test_release_evidence_requires_complete_container_arguments(tmp_path, monkeypatch, flags):
    import sys

    module, dist, reports = candidates(tmp_path)
    smoke = json.loads((reports / "python-3.11.json").read_text())["artifacts"][0]["smoke"]
    smoke["non_root"] = True
    container_smoke = reports / "container.json"
    container_smoke.write_text(json.dumps(smoke))
    archive = dist / "container.tar"
    archive.write_bytes(b"exact exported image")
    output = dist / "release-evidence.json"
    values = {
        "container-smoke": str(container_smoke),
        "image": "fetchcore:v0.0.1",
        "image-id": "sha256:" + "b" * 64,
        "container-archive": str(archive),
    }
    monkeypatch.setattr(sys, "argv", [
        "release-evidence.py", "--dist", str(dist), "--reports", str(reports),
        "--version", "0.0.1", "--source-sha", "a" * 40,
        "--output", str(output),
        *(argument for flag in flags for argument in (f"--{flag}", values[flag])),
    ])
    if 0 < len(flags) < len(CONTAINER_FLAGS):
        verify = Mock(wraps=module.verify)
        monkeypatch.setattr(module, "verify", verify)
        with pytest.raises(ValueError, match="Container evidence arguments must be provided together"):
            module.main()
        verify.assert_not_called()
        assert not output.exists()
        assert not (dist / "SHA256SUMS").exists()
        return

    module.main()
    evidence = json.loads(output.read_text())
    expected_kinds = {"candidate.whl": "wheel", "candidate.tar.gz": "sdist"}
    if flags:
        assert evidence["container"] == {
            "image": values["image"], "image_id": values["image-id"], "smoke": smoke,
        }
        assert "registry_digest" not in evidence["container"]
        expected_kinds[archive.name] = "docker-image-archive"
    else:
        assert "container" not in evidence
    expected_hashes = {name: hashlib.sha256((dist / name).read_bytes()).hexdigest()
                       for name in (*expected_kinds, output.name)}
    assert {a["filename"]: a["kind"] for a in evidence["artifacts"]} == expected_kinds
    assert all(a["sha256"] == expected_hashes[a["filename"]] for a in evidence["artifacts"])
    assert (dist / "SHA256SUMS").read_text() == "".join(
        f"{digest}  {name}\n" for name, digest in sorted(expected_hashes.items())
    )
    if flags:
        smoke["non_root"] = False
        container_smoke.write_text(json.dumps(smoke))
        with pytest.raises(ValueError, match="Container smoke incomplete"):
            module.main()
