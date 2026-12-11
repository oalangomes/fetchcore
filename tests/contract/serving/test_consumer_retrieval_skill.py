"""Keep the published consumer policy aligned with the live MCP tool schema."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import tomllib
from pathlib import Path

from fetchcore.application import RepositoryBinding, RetrievalApplicationService
from fetchcore.serving.mcp import create_mcp_server


ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills" / "fetchcore-retrieval"
CANONICAL_FILES = (
    "SKILL.md",
    "references/mcp-contract.md",
    "references/examples.md",
)


def _tools(tmp_path: Path) -> dict[str, object]:
    binding = RepositoryBinding("owner/repo", tmp_path, "local-semantic")
    server = create_mcp_server(RetrievalApplicationService({binding.repository: binding}))
    return {tool.name: tool for tool in asyncio.run(server.list_tools())}


def test_documented_mcp_names_and_arguments_match_live_schema(tmp_path: Path) -> None:
    reference = (SKILL / "references/mcp-contract.md").read_text(encoding="utf-8")
    documented: dict[str, tuple[set[str], set[str]]] = {}
    for line in reference.splitlines():
        if not line.startswith("| `"):
            continue
        _, name, required, optional, _ = line.split("|", 4)
        documented[name.strip().strip("`")] = (
            set(re.findall(r"`([^`]+)`", required)),
            set(re.findall(r"`([^`]+)`", optional)),
        )

    tools = _tools(tmp_path)
    assert documented.keys() == tools.keys()
    for name, (required, optional) in documented.items():
        schema = tools[name].input_schema
        assert required == set(schema.get("required", [])), name
        assert required | optional == set(schema["properties"]), name


def test_worked_calls_use_real_tools_and_arguments(tmp_path: Path) -> None:
    examples = (SKILL / "references/examples.md").read_text(encoding="utf-8")
    calls = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", examples, re.DOTALL)]
    assert {call["tool"] for call in calls} == set(_tools(tmp_path))
    tools = _tools(tmp_path)
    for call in calls:
        schema = tools[call["tool"]].input_schema
        assert set(call["arguments"]) <= set(schema["properties"])
        assert set(schema.get("required", [])) <= set(call["arguments"])


def test_policy_version_fingerprint_and_single_source() -> None:
    skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "Policy version: **1.3.0**" in skill
    manifest = (SKILL / "POLICY.sha256").read_bytes()
    lines = manifest.decode("utf-8").splitlines()
    assert len(lines) == len(CANONICAL_FILES)
    for line, relative in zip(lines, CANONICAL_FILES, strict=True):
        digest, recorded_path = line.split("  ", 1)
        assert recorded_path == relative
        assert digest == hashlib.sha256((SKILL / relative).read_bytes()).hexdigest()
    assert hashlib.sha256(manifest).hexdigest() == (
        "3fb1771185bcf23da8c09dc2cda27345ca0b17b4420ffe76bec4c9ccf5671512"
    )
    for root in (".agents/skills", ".github/skills"):
        installed = ROOT / root / "fetchcore-retrieval"
        assert installed.is_symlink()
        assert installed.readlink() == Path("../../skills/fetchcore-retrieval")
        assert installed.resolve(strict=True) == SKILL.resolve()
    claude = ROOT / ".claude/skills/fetchcore-retrieval"
    if claude.exists() or claude.is_symlink():
        assert claude.resolve(strict=True) == SKILL.resolve()


def test_codex_onboarding_config_limits_tools_to_existing_read_operations(tmp_path: Path) -> None:
    guide = (ROOT / "docs/guides/codex-retrieval-skill.md").read_text(encoding="utf-8")
    [example] = re.findall(r"```toml\n(.*?)\n```", guide, re.DOTALL)
    config = tomllib.loads(example)

    assert config == {
        "mcp_servers": {
            "fetchcore-issue119": {
                "url": "http://127.0.0.1:38766/mcp",
                "required": True,
                "enabled_tools": ["search", "get_source"],
                "tools": {
                    "search": {"approval_mode": "approve"},
                    "get_source": {"approval_mode": "approve"},
                },
            },
        },
    }
    allowed_tools = config["mcp_servers"]["fetchcore-issue119"]["enabled_tools"]
    assert set(allowed_tools) <= _tools(tmp_path).keys()
