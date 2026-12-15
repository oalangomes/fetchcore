"""Publication gates must reject partial validation and substituted artifacts."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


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


def test_container_evidence_hashes_exact_export_and_rejects_root(tmp_path, monkeypatch):
    import sys

    module, dist, reports = candidates(tmp_path)
    smoke = json.loads((reports / "python-3.11.json").read_text())["artifacts"][0]["smoke"]
    smoke["non_root"] = True
    container_smoke = reports / "container.json"
    container_smoke.write_text(json.dumps(smoke))
    archive = dist / "container.tar"
    archive.write_bytes(b"exact exported image")
    output = dist / "release-evidence.json"
    monkeypatch.setattr(sys, "argv", [
        "release-evidence.py", "--dist", str(dist), "--reports", str(reports),
        "--version", "0.0.1", "--source-sha", "a" * 40,
        "--container-smoke", str(container_smoke), "--image", "fetchcore:v0.0.1",
        "--image-id", "sha256:" + "b" * 64, "--container-archive", str(archive),
        "--output", str(output),
    ])
    module.main()
    evidence = json.loads(output.read_text())
    expected_kinds = {"candidate.whl": "wheel", "candidate.tar.gz": "sdist",
                      "container.tar": "docker-image-archive"}
    expected_hashes = {name: hashlib.sha256((dist / name).read_bytes()).hexdigest()
                       for name in (*expected_kinds, output.name)}
    assert {a["filename"]: a["kind"] for a in evidence["artifacts"]} == expected_kinds
    assert all(a["sha256"] == expected_hashes[a["filename"]] for a in evidence["artifacts"])
    assert "registry_digest" not in evidence["container"]
    assert (dist / "SHA256SUMS").read_text() == "".join(
        f"{digest}  {name}\n" for name, digest in sorted(expected_hashes.items())
    )
    smoke["non_root"] = False
    container_smoke.write_text(json.dumps(smoke))
    with pytest.raises(ValueError, match="Container smoke incomplete"):
        module.main()
