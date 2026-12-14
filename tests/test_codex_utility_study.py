"""Offline checks for the external Codex utility qualification harness."""

from contextlib import closing
import hashlib
import importlib
import json
from pathlib import Path
from queue import Queue
import sqlite3
import time

import pytest

STUDY = Path(__file__).resolve().parents[1] / "studies" / "codex-utility"


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.syspath_prepend(str(STUDY))
    return importlib.import_module("qualify")


def test_usage_counts_cached_subset_and_tool_events_once(harness):
    def tool(method, kind, identifier, **values):
        return {"method": method, "params": {"item": {"type": kind, "id": identifier, **values}}}

    def usage(total, cached, output, reasoning):
        return {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"total": {
            "inputTokens": total, "cachedInputTokens": cached, "outputTokens": output,
            "reasoningOutputTokens": reasoning, "totalTokens": total + output,
        }}}}

    events = [
        usage(100, 80, 4, 2),
        tool("item/started", "commandExecution", "native"),
        tool("item/completed", "commandExecution", "native", durationMs=30, aggregatedOutput="lines"),
        tool("item/started", "mcpToolCall", "fetchcore", server="fetchcore"),
        usage(170, 130, 7, 4),
        tool("item/completed", "agentMessage", "comment", phase="commentary", text="Progress"),
        tool("item/completed", "agentMessage", "answer", phase="final_answer", text="Final"),
    ]
    result = harness.metrics(events)
    assert result["tools_started"] == 2 and result["tools_completed"] == 1
    assert result["mcp_calls"] == 1 and result["tool_duration_ms"] == 30
    assert result["tokens"]["uncachedInputTokens"] == 40
    assert result["tokens"]["totalTokens"] == 177 and result["tokens"]["reasoningOutputTokens"] == 4
    assert result["answer"] == "Final"
    assert harness.metrics([])["tokens"] is None
    with pytest.raises(ValueError, match="subsets"):
        harness.metrics([usage(20, 30, 5, 4)])


def test_timeout_and_invalid_transport_fail_explicitly(harness, tmp_path):
    rpc = object.__new__(harness.Rpc)
    rpc.queue = Queue()
    rpc.deadline = time.monotonic() - 1
    with pytest.raises(TimeoutError, match="deadline"):
        rpc.read()
    rpc.queue.put("[]")
    with pytest.raises(ValueError, match="non-object"):
        rpc.read()
    rpc.queue.put("partial JSON")
    with pytest.raises(json.JSONDecodeError):
        rpc.read()


def test_reference_normalization_checks_tree_and_line_extent(harness, tmp_path):
    source = tmp_path / "file.py"
    source.write_text("one\ntwo\n")
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    answer = json.dumps({"answer": "result", "references": [
        {"path": "/workspace/file.py", "start": 1, "end": 2},
        {"path": "../rubric.json", "start": 1, "end": 1},
        {"path": "file.py", "start": 1, "end": 3},
    ]})
    normalized = harness.normalize(answer, tmp_path, "owner/repo", "commit", {"file.py": fingerprint})
    ref, = normalized["references"]
    assert ref["path"] == "file.py" and ref["sha256"] == fingerprint
    assert ref["repository"] == "owner/repo" and ref["revision"] == "commit"
    assert len(normalized["invalid_references"]) == 2


def test_index_receipt_refuses_files_with_same_revision_but_different_bytes(harness, tmp_path):
    database = tmp_path / "controlled.sqlite3"
    checksum = hashlib.sha256(b"frozen").hexdigest()
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript("""
            CREATE TABLE snapshot(repository, revision, document_count);
            INSERT INTO snapshot VALUES ('owner/repo', 'snapshot', 1);
            CREATE TABLE documents(path, payload);
        """)
        payload = json.dumps({"provenance": {"source_checksum": "sha256:" + checksum,
                                              "repository": "owner/repo", "revision": "ancestor"}})
        conn.execute("INSERT INTO documents VALUES (?, ?)", ("file.py", payload))
        conn.commit()
    allowed = {"snapshot", "ancestor"}
    accepted = harness.verify_database(database, {"file.py": checksum}, "owner/repo", "snapshot",
                                       allowed_revisions=allowed)
    assert accepted["retained_revisions"] == ["ancestor"]
    with pytest.raises(ValueError, match="publication/source mismatch"):
        harness.verify_database(database, {"file.py": "different"}, "owner/repo", "snapshot",
                                allowed_revisions=allowed)
    with pytest.raises(ValueError, match="publication/source mismatch"):
        harness.verify_database(database, {"file.py": checksum}, "owner/repo", "snapshot")


def test_arms_and_registration_are_bounded(harness):
    assert "[mcp_servers.fetchcore]" not in harness.config("A", 1)
    assert harness.config("B", 1) == harness.config("C", 1)
    assert 'web_search = "disabled"' in harness.config("A", 1)
    assert 'generate_memories = false' in harness.config("A", 1)
    assert '"/state" = "deny"' in harness.config("A", 1)
    freeze = json.loads((STUDY / "freeze.json").read_text())
    tasks = json.loads((STUDY / "tasks.json").read_text())
    qualification = json.loads((STUDY / "qualification.json").read_text())
    assert freeze["main_study_authorized"] is False
    assert len(tasks) == 12 and len(qualification) == 2
    assert not {task["id"] for task in tasks} & {task["id"] for task in qualification}
    assert len(freeze["schedule"]) == 36
    for task in tasks:
        assert {row["repetition"] for row in freeze["schedule"] if row["task"] == task["id"]} == {1, 2, 3}
    for key, name in (("protocol_sha256", "PROTOCOL.md"), ("tasks_sha256", "tasks.json"),
                      ("qualification_sha256", "qualification.json")):
        assert hashlib.sha256((STUDY / name).read_bytes()).hexdigest() == freeze[key]


def test_mcp_gate_requires_effective_policy_source_authorization_and_negative_control(harness):
    class Probe:
        def __init__(self, mode="approve", leak=False):
            self.mode = mode
            self.leak = leak

        def call(self, method, params):
            if method == "config/read":
                return {"config": {"mcp_servers": {"fetchcore": {
                    "enabled_tools": sorted(harness.MCP_TOOLS),
                    "default_tools_approval_mode": "prompt",
                    "tools": {name: {"approval_mode": self.mode} for name in harness.MCP_TOOLS},
                }}}}
            if params["tool"] == "search":
                return {"structuredContent": {"metadata": {"snapshot_generation": "generation"},
                        "results": [{"source_ref": "sample.py", "metadata": {"source_checksum": "digest"}}]}}
            if params["arguments"]["source_ref"] == "sample.py":
                assert params["arguments"]["checksum"] == "digest"
                return {"structuredContent": {"snapshot_generation": "generation", "revision": "revision"}}
            return {"isError": not self.leak}

    snapshot = {"generation": "generation", "revision": "revision"}
    assert harness.check_mcp(Probe(), "thread", snapshot)["excluded_source_denied"]
    with pytest.raises(ValueError, match="effective read-only MCP policy"):
        harness.check_mcp(Probe(mode="prompt"), "thread", snapshot)
    with pytest.raises(ValueError, match="returned an excluded source"):
        harness.check_mcp(Probe(leak=True), "thread", snapshot)
