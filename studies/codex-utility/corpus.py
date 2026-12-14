"""Prepare copied SQLite publications, outside FetchCore's operational lifecycle."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
from zipfile import ZipFile


REPOSITORIES = {
    "fetchcore": ("oalangomes/fetchcore", "f938244cf7b8d6683285e264bfb339147c053f88",
                  "450ffde253a54662bca244aa523e30c6"),
    "runnerops": ("oalangomes/RunnerOps", "5a72fa122d5664e217299e16420fcd7d48b67a92",
                  "3e20c4694a7541949bd82d3fcab1ca87"),
}
WHEEL_SHA256 = "4eea0514cf9e1046acb43a66e4291dbf14d62a2c24ba0630d42fc7ef8aadbc8d"
SKILL = "fetchcore-retrieval"
EXCLUDED = (".agents", ".codex", ".github/skills", "skills", "agents",
            "studies/repository-learning/.artifacts", "docs/audits", "docs/evidence")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def excluded(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in EXCLUDED)


def manifest(root: Path) -> dict[str, str]:
    files = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if ".git" in path.relative_to(root).parts or excluded(name):
            raise ValueError(f"disallowed corpus path: {name}")
        if path.is_symlink():
            raise ValueError(f"symlink in materialization: {name}")
        if path.is_file():
            files[name] = sha256(path)
    return files


def verify_database(
    database: Path, files: dict[str, str], repository: str, revision: str,
    *, allowed_revisions: set[str] | None = None,
) -> dict:
    revisions = allowed_revisions or {revision}
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        snapshot = connection.execute("SELECT * FROM snapshot").fetchone()
        if snapshot is None or (snapshot["repository"], snapshot["revision"]) != (repository, revision):
            raise ValueError("publication repository or revision does not match")
        rows = connection.execute(
            "SELECT DISTINCT path, json_extract(payload, '$.provenance.source_checksum') AS checksum, "
            "json_extract(payload, '$.provenance.revision') AS revision, "
            "json_extract(payload, '$.provenance.repository') AS repository FROM documents"
        ).fetchall()
        violations = {
            row["path"] for row in rows
            if (row["repository"] != repository or row["revision"] not in revisions
                or excluded(row["path"]) or row["path"] not in files
                or "sha256:" + files[row["path"]] != row["checksum"])
        }
        count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if violations or count != snapshot["document_count"]:
        raise ValueError(f"publication/source mismatch ({len(violations)} paths): {sorted(violations)[:10]}")
    indexed_sources = len({row["path"] for row in rows})
    if indexed_sources == 0:
        raise ValueError("publication has no indexed sources")
    return {"snapshot": dict(snapshot), "indexed_sources": indexed_sources, "documents": count,
            "retained_revisions": sorted({row["revision"] for row in rows})}


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")


def git(directory: Path, *arguments: str) -> bytes:
    return subprocess.check_output(
        ["git", "-C", str(directory), *arguments], timeout=120,
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
             "GIT_TERMINAL_PROMPT": "0"},
    )


def materialize(source: Path, revision: str, root: Path, skill_root: Path | None) -> dict[str, str]:
    tracked = git(source, "ls-tree", "-rz", revision)
    from io import BytesIO
    import tarfile

    kept_blobs = {}
    for record in tracked.rstrip(b"\0").split(b"\0"):
        entry, name = record.split(b"\t", 1)
        mode, kind, oid = entry.decode().split()
        path = name.decode()
        if excluded(path):
            continue
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"unexpected object in frozen corpus: {path}")
        kept_blobs[path] = oid
    archive = git(source, "archive", "--format=tar", revision)
    with tarfile.open(fileobj=BytesIO(archive)) as tar:
        for member in tar:
            if member.name not in kept_blobs:
                continue
            if not member.isfile():
                raise ValueError(f"non-regular file in frozen corpus: {member.name}")
            stream = tar.extractfile(member)
            if stream is None:
                raise ValueError(f"cannot read source: {member.name}")
            data = stream.read()
            oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            if oid != kept_blobs[member.name]:
                raise ValueError(f"archive transforms Git blob: {member.name}")
            target = root / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(member.mode & 0o755)
    files = manifest(root)
    if files.keys() != kept_blobs.keys():
        raise ValueError("Git tree and frozen file inventory differ")
    if skill_root is not None:
        for record in tracked.rstrip(b"\0").split(b"\0"):
            entry, name = record.split(b"\t", 1)
            prefix = f"skills/{SKILL}/"
            if name.decode().startswith(prefix):
                target = skill_root / name.decode().removeprefix(prefix)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(git(source, "cat-file", "blob", entry.decode().split()[2]))
        for line in (skill_root / "POLICY.sha256").read_text().splitlines():
            checksum, name = line.split(maxsplit=1)
            if sha256(skill_root / name) != checksum:
                raise ValueError("canonical skill manifest mismatch")
    return files


def prepare(args: argparse.Namespace) -> None:
    from fetchcore.application.indexing import build_index_context
    from fetchcore.application.runtime_config import embedding_provider_settings, load_runtime_config
    from fetchcore.application.composition import EmbeddingProviderRegistry

    t0 = time.monotonic()
    repository, revision, parent_generation = REPOSITORIES[args.corpus]
    if sha256(args.wheel) != WHEEL_SHA256:
        raise ValueError("wheel differs from the frozen baseline artifact")
    import fetchcore
    with ZipFile(args.wheel) as wheel:
        installed = Path(fetchcore.__file__).parent
        if any((installed.parent / name).read_bytes() != wheel.read(name)
               for name in wheel.namelist() if name.startswith("fetchcore/") and not name.endswith("/")):
            raise ValueError("imported FetchCore package differs from the frozen wheel")
    out = args.output.resolve()
    out.mkdir(mode=0o700)
    source = args.checkout.resolve()
    work = out / "workspace"
    work.mkdir()
    files = materialize(source, revision, work, out / SKILL if args.corpus == "fetchcore" else None)
    write_json(out / "files.json", files)
    data = out / "sqlite"
    data.mkdir(mode=0o700)
    database = data / args.database.name
    expected_name = hashlib.sha256(repository.encode()).hexdigest() + ".sqlite3"
    if database.name != expected_name:
        raise ValueError("database filename does not match repository")
    database.touch(mode=0o600, exist_ok=False)
    with (closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as original,
          closing(sqlite3.connect(database)) as copy):
        original.backup(copy)
        actual = copy.execute("SELECT repository, revision, generation, source_identity, branch FROM snapshot").fetchone()
    scope = str(source)
    if actual[:4] != (repository, revision, parent_generation, hashlib.sha256(scope.encode()).hexdigest()):
        raise ValueError("input publication is outside the frozen baseline")
    before_sha = sha256(database)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        indexed = connection.execute(
            "SELECT DISTINCT path, json_extract(payload, '$.provenance.source_checksum') FROM documents"
        ).fetchall()
    stale = sorted(path for path, digest in indexed if path not in files or digest != "sha256:" + files[path])
    write_json(out / "input-publication.json", {
        "generation": parent_generation, "copy_sha256": before_sha, "source_mismatches": stale,
        "indexed_sources": len(indexed),
    })
    profile = json.loads(args.profile.read_text())
    profile["backends"]["sqlite"]["data_dir"] = str(data)
    embedding = profile.get("retrieval", {}).get("dense", {}).get("embedding", {})
    if "document_cache_directory" in embedding:
        cache = out / "cache"
        cache.mkdir(mode=0o700)
        old_cache = Path(embedding["document_cache_directory"]) / "document-embeddings-v1.sqlite3"
        if old_cache.is_file():
            with (closing(sqlite3.connect(old_cache.as_uri() + "?mode=ro", uri=True)) as old,
                  closing(sqlite3.connect(cache / old_cache.name)) as local):
                old.backup(local)
        embedding["document_cache_directory"] = str(cache)
    profile_path = out / "profile.json"
    write_json(profile_path, profile)
    runtime = load_runtime_config(path=profile_path)
    # Git metadata is used by the indexer only and removed from the served materialization.
    git(work, "init", "--initial-branch", actual[4] or "master")
    git(work, "fetch", "--depth=1", "--no-tags", str(source), revision)
    git(work, "reset", "--mixed", revision)
    git(work, "add", "-u")
    context = build_index_context(
        workspace=work, repository=repository, revision=revision, branch=actual[4],
        backend=runtime.backend, backend_settings=dict(runtime.backend_settings),
        retrieval=runtime.retrieval, source_scope=scope,
        providers=EmbeddingProviderRegistry(settings=embedding_provider_settings(runtime)),
    )
    if context.driver is None:
        raise ValueError("SQLite driver missing")
    write_json(out / "sync.json", context.driver.run("sync"))
    shutil.rmtree(work / ".git")
    if manifest(work) != files:
        raise ValueError("materialization changed while preparing the publication")
    # Incremental publication can preserve the extraction revision of unchanged documents.
    # Accept only ancestors already visible in the frozen checkout's history and verify
    # every published source byte against the sanitized frozen materialization.
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        revisions = {value for (value,) in connection.execute(
            "SELECT DISTINCT json_extract(payload, '$.provenance.revision') FROM documents"
        )}
    import re
    for value in revisions:
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("invalid extraction revision in publication")
        git(source, "merge-base", "--is-ancestor", value, revision)
    observed = verify_database(database, files, repository, revision, allowed_revisions=revisions)
    write_json(out / "publication.json", {
        **observed, "database_sha256": sha256(database), "manifest_sha256": sha256(out / "files.json"),
        "source_scope": scope, "profile_sha256": sha256(profile_path), "wheel_sha256": WHEEL_SHA256,
        "preparation_seconds": round(time.monotonic() - t0, 3),
    })


def serve(path: Path) -> None:
    from fetchcore.application.runtime_config import load_runtime_config, service_from_runtime_config
    from fetchcore.serving.mcp import create_mcp_server

    receipt = json.loads((path / "publication.json").read_text())
    snapshot = receipt["snapshot"]
    service = service_from_runtime_config(replace(
        load_runtime_config(path=path / "profile.json"),
        workspace=path / "workspace", repository=snapshot["repository"],
        revision=snapshot["revision"], source_scope=receipt["source_scope"],
    ))
    create_mcp_server(service).run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--corpus", choices=REPOSITORIES)
    for argument in ("checkout", "wheel", "database", "profile"):
        parser.add_argument(f"--{argument}", type=Path)
    args = parser.parse_args()
    if args.serve:
        serve(args.output)
    else:
        if not all(getattr(args, key) for key in ("corpus", "checkout", "wheel", "database", "profile")):
            parser.error("preparation requires corpus, checkout, wheel, database and profile")
        prepare(args)
