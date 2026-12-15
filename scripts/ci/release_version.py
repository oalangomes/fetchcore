"""Prepare or validate the checked-in FetchCore release version."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import tomllib

from scripts.docs import localize


STABLE_VERSION = re.compile(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}")
PROJECT_VERSION = re.compile(r'^(version = ")([^"\n]+)(")$', re.MULTILINE)
README_VERSION = re.compile(r"^(FetchCore is at `)([^`\n]+)(`\.)", re.MULTILINE)
LOCALIZED_VERSION = re.compile(r"^(O FetchCore está na versão `)([^`\n]+)(`\.)", re.MULTILINE)


def version_files(root: Path, target: str | None = None) -> str:
    project = root / "pyproject.toml"
    readme = root / "README.md"
    localized = root / "README.pt-BR.md"
    project_text = project.read_bytes().decode("utf-8")
    version = tomllib.loads(project_text)["project"]["version"]
    readme_text = readme.read_bytes().decode("utf-8")
    metadata, body = localize.split_generated(localized.read_text(encoding="utf-8"))
    glossary_hash = localize.sha((root / localize.GLOSSARY).read_bytes())
    provider, model = metadata.get("provider"), metadata.get("model")
    if not isinstance(provider, str) or not isinstance(model, str):
        raise ValueError("README.pt-BR.md is missing localization provenance")
    header_args = (readme.name, localize.sha(readme_text.encode("utf-8")), glossary_hash, provider, model)
    expected_metadata, _ = localize.split_generated(localize.header(*header_args, body))
    if metadata != expected_metadata or not body.startswith("# "):
        raise ValueError("README.pt-BR.md has stale or invalid localization provenance")

    documents = (
        (project, project_text, PROJECT_VERSION),
        (readme, readme_text, README_VERSION),
        (localized, body, LOCALIZED_VERSION),
    )
    for path, content, pattern in documents:
        versions = [match[2] for match in pattern.finditer(content)]
        if versions != [version]:
            raise ValueError(f"{path.name} must declare the project version exactly once")

    candidate = target if target is not None else version
    if not isinstance(candidate, str) or not STABLE_VERSION.fullmatch(candidate):
        raise ValueError("Release version must use MAJOR.MINOR.PATCH")
    if target is None or target == version:
        return candidate

    new_project, new_readme, new_body = (
        pattern.sub(lambda match: f"{match[1]}{target}{match[3]}", content)
        for _, content, pattern in documents
    )
    translation = localize.header(readme.name, localize.sha(new_readme.encode("utf-8")),
                                  glossary_hash, provider, model, new_body)
    for path, content in ((project, new_project), (readme, new_readme), (localized, translation)):
        path.write_bytes(content.encode("utf-8"))
    return candidate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Read and verify the release version")
    prepare = commands.add_parser("prepare", help="Update the three files for a version PR")
    prepare.add_argument("version", help="Release version in MAJOR.MINOR.PATCH format")
    args = parser.parse_args()
    try:
        print(version_files(Path.cwd(), args.version if args.command == "prepare" else None))
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"release version: {exc}\n")


if __name__ == "__main__":
    main()
