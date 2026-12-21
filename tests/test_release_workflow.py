"""Exercise the protected version PR and release workflow with a local remote."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from scripts.ci import release_version
from scripts.docs import localize


ROOT = Path(__file__).resolve().parents[1]


def test_publication_requires_dispatch_and_only_pushes_tags():
    config = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(config["on"]) == {"workflow_dispatch"}
    assert config["on"]["workflow_dispatch"]["inputs"]["prepare_only"]["default"] == "true"
    publication = next(step for step in config["jobs"]["publish"]["steps"] if step.get("name") == "Publish validated version")
    assert publication["if"] == "${{ inputs.prepare_only == false }}"
    job = config["jobs"]["publish"]
    assert job["permissions"]["actions"] == "read"
    assert [
        line.strip()
        for step in job["steps"]
        for line in step.get("run", "").splitlines()
        if "git push" in line
    ] == ['git push origin "refs/tags/$TAG"']
    uploaded = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact"))
    assert "${{ github.run_attempt }}" in uploaded["with"]["name"]


@pytest.fixture
def version_tree(tmp_path):
    tree = tmp_path / "tree"
    for name in (localize.GLOSSARY, "docs/releases/initial-release.md"):
        destination = tree / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    version = "0.1.0.dev0"
    (tree / "pyproject.toml").write_text(f'[project]\nname = "fetchcore"\nversion = "{version}"\n', encoding="utf-8")
    readme = f"# FetchCore\n\nFetchCore is at `{version}`.\n"
    (tree / "README.md").write_text(readme, encoding="utf-8")
    localized = localize.header(
        "README.md", localize.sha(readme.encode("utf-8")),
        localize.sha((tree / localize.GLOSSARY).read_bytes()),
        "reviewed-manual", "test-fixture", f"# FetchCore\n\nO FetchCore está na versão `{version}`.\n",
    )
    (tree / "README.pt-BR.md").write_text(localized, encoding="utf-8")
    return tree


def test_prepare_updates_package_and_both_readmes_with_current_localization(version_tree):
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        release_version.version_files(version_tree)
    assert release_version.version_files(version_tree, "0.0.1") == "0.0.1"
    assert release_version.version_files(version_tree, "0.0.2") == "0.0.2"
    assert release_version.version_files(version_tree) == "0.0.2"
    assert localize.check_generated(version_tree)["stale"] == 0

    translation = version_tree / "README.pt-BR.md"
    original = translation.read_bytes()
    release_version.version_files(version_tree, "0.0.2")
    assert translation.read_bytes() == original


@pytest.mark.parametrize("mismatch", ["stale-source", "localized-version", "source-version", "stale-fingerprint"])
def test_prepare_and_publish_reject_inconsistent_localization(version_tree, mismatch):
    release_version.version_files(version_tree, "0.0.1")
    original = version_tree / "README.md"
    localized = version_tree / "README.pt-BR.md"
    if mismatch == "stale-source":
        original.write_text(original.read_text() + "\nNew section.\n")
    elif mismatch in {"localized-version", "source-version"}:
        metadata, body = localize.split_generated(localized.read_text())
        if mismatch == "source-version":
            original.write_text(original.read_text().replace("`0.0.1`.", "`0.0.2`."))
        else:
            body = body.replace("`0.0.1`.", "`0.0.2`.")
        localized.write_text(localize.header(
            original.name, localize.sha(original.read_bytes()), metadata["glossary_sha256"],
            metadata["provider"], metadata["model"], body,
        ))
    else:
        metadata, body = localize.split_generated(localized.read_text())
        metadata["fingerprint"] = "0" * 64
        localized.write_text(localize.HEADER + json.dumps(metadata) + " -->\n" + body)
    before = [p.read_bytes() for p in (original, localized, version_tree / "pyproject.toml")]
    mismatch_file = r"README\.md" if mismatch == "source-version" else r"README\.pt-BR\.md"
    for target in (None, "0.0.2"):
        with pytest.raises(ValueError, match=mismatch_file):
            release_version.version_files(version_tree, target)
    assert before == [p.read_bytes() for p in (original, localized, version_tree / "pyproject.toml")]


MOCK_GH = '''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
path = Path(os.environ["TEST_GITHUB_STATE"])
state = json.loads(path.read_text())
with path.with_name("calls").open("a") as calls:
    calls.write(json.dumps(args) + "\\n")
if args[0] == "api":
    route = next(arg for arg in args if arg.startswith("repos/"))
    if route.endswith("/git/ref/heads/master"):
        print(state["master"])
    elif route.endswith("/actions/runs/123"):
        print(json.dumps(state["ci"]))
    elif route.endswith("/pulls"):
        print("[]")  # Match gh --paginate's stream of JSON pages.
        print(json.dumps(state["prs"]))
    elif "/releases?" in route:
        print(json.dumps(state["releases"]))
    elif route.endswith("/releases/generate-notes"):
        print("Generated notes")
    else:
        sys.exit(98)
elif args[:2] == ["release", "view"]:
    sys.exit(1)
elif args[0] == "release":
    command, tag = args[1:3]
    if command == "create":
        assert "--draft" in args and "--verify-tag" in args
        if state.get("fail") == "create":
            sys.exit(42)
        state["releases"].append({"tag_name": tag, "draft": True})
    elif command == "upload":
        assert "--clobber" not in args
        if state.get("fail") == "upload":
            sys.exit(42)
    elif command == "edit":
        assert "--draft=false" in args
        state["releases"][-1]["draft"] = False
    else:
        sys.exit(99)
    path.write_text(json.dumps(state))
else:
    sys.exit(99)
'''


def git(tree, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Release test", "-c", "user.email=release-test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgSign=false", *args],
        cwd=tree, text=True,
    ).strip()


@pytest.fixture
def release_fixture(version_tree, tmp_path):
    if not all(shutil.which(tool) for tool in ("bash", "git", "jq")):
        pytest.skip("Release workflow requires Bash, Git and jq")

    remote = tmp_path / "remote"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    hook = remote / "hooks/pre-receive"
    hook.write_text('#!/bin/sh\nwhile read -r old new ref; do\n  case "$ref" in refs/tags/*) ;; *) exit 1;; esac\ndone\n')
    hook.chmod(0o700)
    git(version_tree, "init", "-q", "-b", "master")
    git(version_tree, "remote", "add", "origin", str(remote))
    git(version_tree, "add", ".")
    git(version_tree, "commit", "-qm", "Previous source")
    gh = tmp_path / "gh"
    gh.write_text(MOCK_GH)
    gh.chmod(0o700)
    return version_tree, tmp_path


def candidate(release_fixture, version, *, previous=None, labels=()):
    tree, _ = release_fixture
    if previous:
        git(tree, "tag", "-am", "Previous release", previous)
    release_version.version_files(tree, version)
    git(tree, "add", ".")
    git(tree, "commit", "-qm", "Version PR")
    sha = git(tree, "rev-parse", "HEAD")
    state = {
        "master": sha,
        "ci": {"path": ".github/workflows/ci.yml", "head_sha": sha, "head_branch": "master",
               "head_repository": {"full_name": "example/fetchcore"}, "event": "push", "conclusion": "success"},
        "prs": [{"merged_at": "2026-12-15", "base": {"ref": "master"}, "merge_commit_sha": sha,
                 "labels": [{"name": label} for label in labels]}],
        "releases": [{"tag_name": previous, "draft": False}] if previous else [],
    }
    stage_assets = tree / "release-assets"
    stage_assets.mkdir()
    (stage_assets / "SHA256SUMS").write_text("candidate verified by previous steps\n")
    return state


def run_step(release_fixture, name, state=None, **overrides):
    tree, temp = release_fixture
    path = temp / "state.json"
    if state is not None:
        path.write_text(json.dumps(state))
    sha = git(tree, "rev-parse", "HEAD")
    config = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    step = next(step for step in config["jobs"]["publish"]["steps"] if step.get("name") == name)
    return subprocess.run(
        ["bash", "-c", step["run"]], cwd=tree, capture_output=True, text=True, check=False,
        env={
            **os.environ,
            "PATH": os.pathsep.join((str(temp), str(Path(sys.executable).parent), os.environ["PATH"])),
            "PYTHONPATH": str(ROOT),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "TEST_GITHUB_STATE": str(path),
            "GITHUB_REF": "refs/heads/master",
            "GITHUB_SHA": sha,
            "GITHUB_REPOSITORY": "example/fetchcore",
            "GITHUB_OUTPUT": str(temp / "decision"),
            "RUNNER_TEMP": str(temp),
            "RELEASE_SHA": sha,
            "CI_RUN_ID": "123",
            **overrides,
        },
    )


@pytest.mark.parametrize(("version", "previous", "labels"), [
    ("0.0.2", None, ()),
    ("0.0.3", "v0.0.2", ()),
    ("0.1.0", "v0.0.8", ("release:minor", "documentation")),
    ("2.0.0", "v1.5.0", ("release:major",)),
])
def test_approved_version_from_protected_pr_can_publish(release_fixture, version, previous, labels):
    state = candidate(release_fixture, version, previous=previous, labels=labels)
    result = run_step(release_fixture, "Verify the approved release", state)
    assert result.returncode == 0, result.stderr
    tree, temp = release_fixture
    assert (temp / "decision").read_text() == f"tag=v{version}\n"

    result = run_step(release_fixture, "Publish validated version", TAG=f"v{version}")
    assert result.returncode == 0, result.stdout + result.stderr
    assert git(temp / "remote", "cat-file", "-t", f"refs/tags/v{version}") == "tag"
    assert git(temp / "remote", "rev-list", "-n", "1", f"v{version}") == git(tree, "rev-parse", "HEAD")
    assert json.loads((temp / "state.json").read_text())["releases"][-1] == {"tag_name": f"v{version}", "draft": False}


@pytest.mark.parametrize(("field", "value"), [
    ("path", ".github/workflows/other.yml"),
    ("head_sha", "a" * 40),
    ("head_branch", "topic"),
    ("head_repository", {"full_name": "fork/fetchcore"}),
    ("event", "pull_request"),
    ("conclusion", "failure"),
])
def test_rejects_ineligible_ci(release_fixture, field, value):
    state = candidate(release_fixture, "0.0.2")
    state["ci"][field] = value
    result = run_step(release_fixture, "Verify the approved release", state)
    assert result.returncode != 0
    assert "No successful master CI" in result.stderr


@pytest.mark.parametrize(("failure", "message"), [
    ("master-advanced", "current approved SHA"),
    ("wrong-ref", "current approved SHA"),
    ("direct-push", "Expected one merged version PR"),
    ("skip", "labeled release:skip"),
    ("conflict", "Conflicting release labels"),
    ("wrong-bump", "policy expects v0.1.0"),
    ("previous-tag-only", "Reconcile the latest release"),
    ("tag-points-elsewhere", "not annotated at the approved SHA"),
])
def test_rejects_stale_sha_and_inconsistent_release_policy(release_fixture, failure, message):
    labels = {"skip": ["release:skip"], "conflict": ["release:minor", "release:major"],
              "wrong-bump": ["release:minor"]}.get(failure, ())
    state = candidate(release_fixture, "0.0.3", previous="v0.0.2", labels=labels)
    if failure == "master-advanced":
        state["master"] = "a" * 40
    elif failure == "direct-push":
        state["prs"] = []
    elif failure == "previous-tag-only":
        state["releases"] = []
    elif failure == "tag-points-elsewhere":
        git(release_fixture[0], "tag", "-am", "Unrelated commit", "v0.0.3", "HEAD^")
    dispatch = {"GITHUB_REF": "refs/heads/topic"} if failure == "wrong-ref" else {}
    result = run_step(release_fixture, "Verify the approved release", state, **dispatch)
    assert result.returncode != 0
    assert message in result.stderr


@pytest.mark.parametrize("version", ["0.0.2", "0.0.3"])
def test_retry_after_tag_only_failure_and_refuse_duplicate_release(release_fixture, version):
    state = candidate(release_fixture, version, previous="v0.0.2" if version == "0.0.3" else None)
    tree, temp = release_fixture
    state["fail"] = "create"
    tag = f"v{version}"
    result = run_step(release_fixture, "Publish validated version", state, TAG=tag)
    assert result.returncode == 42
    original_tag = git(temp / "remote", "rev-parse", f"refs/tags/{tag}")

    git(tree, "fetch", "-q", "origin", "tag", tag)
    state.pop("fail")
    assert run_step(release_fixture, "Verify the approved release", state).returncode == 0
    assert run_step(release_fixture, "Publish validated version", TAG=tag).returncode == 0
    assert git(temp / "remote", "rev-parse", f"refs/tags/{tag}") == original_tag

    rerun = run_step(release_fixture, "Verify the approved release")
    assert rerun.returncode != 0
    assert "Release already exists" in rerun.stderr


def test_upload_failure_leaves_draft_and_rerun_does_not_touch_assets(release_fixture):
    state = candidate(release_fixture, "0.0.2")
    _, temp = release_fixture
    state["fail"] = "upload"
    result = run_step(release_fixture, "Publish validated version", state, TAG="v0.0.2")
    assert result.returncode == 42
    assert json.loads((temp / "state.json").read_text())["releases"][-1]["draft"] is True
    assert run_step(release_fixture, "Verify the approved release").returncode != 0
    assert run_step(release_fixture, "Publish validated version", TAG="v0.0.2").returncode != 0
    calls = [json.loads(line)[:2] for line in (temp / "calls").read_text().splitlines()]
    assert [call for call in calls if call[0] == "release"] == [["release", "create"], ["release", "upload"]]


def test_master_advancing_after_validation_prevents_creating_tag(release_fixture):
    state = candidate(release_fixture, "0.0.2")
    _, temp = release_fixture
    assert run_step(release_fixture, "Verify the approved release", state).returncode == 0
    state["master"] = "a" * 40
    result = run_step(release_fixture, "Publish validated version", state, TAG="v0.0.2")
    assert result.returncode != 0
    assert "Master advanced" in result.stderr
    assert git(temp / "remote", "tag", "--list") == ""


@pytest.mark.parametrize("legacy_exists", [False, True])
def test_retired_identity_cannot_be_reissued(release_fixture, legacy_exists):
    state = candidate(release_fixture, "0.0.1")
    tree, temp = release_fixture
    remote = temp / "remote"
    if legacy_exists:
        git(tree, "tag", "-am", "Retired preview", "v0.0.1", "HEAD^")
        git(tree, "push", "-q", "origin", "refs/tags/v0.0.1")
        state["releases"] = [{"tag_name": "v0.0.1", "draft": True}]
    original_refs = git(remote, "show-ref", "--tags") if legacy_exists else ""
    result = run_step(release_fixture, "Verify the approved release", state)
    assert result.returncode != 0
    assert "permanently retired" in result.stderr
    result = run_step(release_fixture, "Publish validated version", TAG="v0.0.1")
    assert result.returncode != 0
    assert "Retired version" in result.stderr
    if legacy_exists:
        assert git(remote, "show-ref", "--tags") == original_refs
    else:
        assert git(remote, "tag", "--list") == ""
    assert json.loads((temp / "state.json").read_text())["releases"] == state["releases"]
    calls = (temp / "calls").read_text().splitlines()
    assert all(json.loads(call)[0] != "release" for call in calls)


@pytest.mark.parametrize(("version", "previous", "legacy_draft"), [
    ("0.0.2", None, False),
    ("0.0.2", None, True),
    ("0.0.3", "v0.0.2", True),
])
def test_preserved_legacy_tag_allows_successor_without_mutation(
    release_fixture, version, previous, legacy_draft,
):
    tree, temp = release_fixture
    git(tree, "tag", "-am", "Retired preview", "v0.0.1")
    git(tree, "push", "-q", "origin", "refs/tags/v0.0.1")
    remote = temp / "remote"
    historical_tag = git(remote, "rev-parse", "refs/tags/v0.0.1")
    state = candidate(release_fixture, version, previous=previous)
    if legacy_draft:
        state["releases"].append({"tag_name": "v0.0.1", "draft": True})
    result = run_step(release_fixture, "Verify the approved release", state)
    assert result.returncode == 0, result.stderr
    assert (temp / "decision").read_text() == f"tag=v{version}\n"
    assert git(remote, "tag", "--list") == "v0.0.1"
    assert json.loads((temp / "state.json").read_text())["releases"] == state["releases"]

    result = run_step(release_fixture, "Publish validated version", TAG=f"v{version}")
    assert result.returncode == 0, result.stderr
    assert git(remote, "rev-parse", "refs/tags/v0.0.1") == historical_tag
    assert git(remote, "rev-list", "-n", "1", f"v{version}") == git(tree, "rev-parse", "HEAD")
    assert json.loads((temp / "state.json").read_text())["releases"] == [
        *state["releases"], {"tag_name": f"v{version}", "draft": False},
    ]


def test_successor_rejects_public_legacy_release_during_validation_and_publication(release_fixture):
    state = candidate(release_fixture, "0.0.2")
    assert run_step(release_fixture, "Verify the approved release", state).returncode == 0
    state["releases"] = [{"tag_name": "v0.0.1", "draft": False}]
    result = run_step(release_fixture, "Verify the approved release", state)
    assert result.returncode != 0
    assert "Retire the public v0.0.1 release" in result.stderr
    result = run_step(release_fixture, "Publish validated version", TAG="v0.0.2")
    assert result.returncode != 0
    assert "Retire the public v0.0.1 release" in result.stderr
    assert git(release_fixture[1] / "remote", "tag", "--list") == ""
