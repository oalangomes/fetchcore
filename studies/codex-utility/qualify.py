"""Run the authorized B/C follow-up or exercise the controls without model turns."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path, PurePosixPath
from queue import Empty, Queue
import shutil
import signal
import socketserver
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time

from corpus import REPOSITORIES, SKILL, manifest, sha256, verify_database, write_json
from execution import FOLLOWUP, Budget, Slot, execute

ROOT = Path(__file__).resolve().parent
VERSION = "codex-cli 0.172.0"
MODEL = "gpt-6-luna"
EFFORT = "low"
TOOL_LIMIT = 40
TOOL_TYPES = {"commandExecution", "mcpToolCall", "dynamicToolCall", "webSearch",
              "fileChange", "collabAgentToolCall", "imageGeneration", "imageView"}
MCP_TOOLS = {"search", "get_source", "find_symbol", "get_related", "analyze_impact", "navigate_graph"}
OUTPUT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["answer", "references"],
    "properties": {
        "answer": {"type": "string"},
        "references": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["path", "start", "end"],
            "properties": {"path": {"type": "string"}, "start": {"type": "integer"},
                           "end": {"type": "integer"}},
        }},
    },
}
COMMON = (
    "Investigue o repositório materializado em /workspace usando as ferramentas disponíveis. "
    "Faça apenas leitura. Responda em português, com uma afirmação verificável por conclusão. "
    "Inclua referências como path relativo e intervalo de linhas de base 1. "
    "Não mencione a configuração, as ferramentas usadas ou o tratamento experimental na resposta.\n\n"
)


def append_json(stream, payload: object) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()


class Rpc:
    """Stream a version-pinned stdio app-server with timestamped request/response evidence."""

    def __init__(self, process: subprocess.Popen, events, deadline: float):
        self.process = process
        self.events = events
        self.deadline = deadline
        self.started = time.monotonic()
        self.identifier = 0
        self.queue = Queue()
        self.notifications = []
        assert process.stdout is not None

        def read():
            for line in process.stdout:
                self.queue.put(line)
            self.queue.put(None)

        self.reader = Thread(target=read, daemon=True)
        self.reader.start()
        self.turn = None
        self.active_thread = None
        self.terminal = False
        self.interrupted = False

    def record(self, direction: str, value: dict) -> None:
        append_json(self.events, {"direction": direction, "elapsed_s": time.monotonic() - self.started,
                                  "message": value})

    def send(self, method: str, params: dict, *, notify: bool = False) -> int:
        self.identifier += 1
        request = {"method": method, "params": params}
        if not notify:
            request["id"] = self.identifier
        assert self.process.stdin is not None
        self.record("client", request)
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        return self.identifier

    def read(self) -> dict:
        try:
            line = self.queue.get(timeout=max(0, self.deadline - time.monotonic()))
        except Empty as exc:
            raise TimeoutError("Codex session deadline") from exc
        if line is None:
            raise RuntimeError(f"Codex stdio closed (exit {self.process.poll()})")
        return self.receive(line)

    def receive(self, line: str) -> dict:
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError("Codex emitted a non-object")
        self.record("server", value)
        if value.get("method"):
            if "id" in value:
                raise RuntimeError(f"unexpected server request: {value['method']}")
            self.notifications.append(value)
            if value["method"] == "turn/started":
                self.turn = value["params"]["turn"]["id"]
            if value["method"] == "turn/completed":
                self.terminal = True
        return value

    def interrupt(self) -> None:
        if self.turn is not None and not self.terminal and not self.interrupted:
            self.interrupted = True
            self.send("turn/interrupt", {"threadId": self.active_thread, "turnId": self.turn})

    def drain(self) -> None:
        """Process buffered stdout after the subprocess exits, including post-terminal usage."""
        self.reader.join(timeout=2)
        if self.reader.is_alive():
            raise RuntimeError("Codex event stream did not close")
        errors = []
        while not self.queue.empty():
            line = self.queue.get_nowait()
            if line is None:
                break
            try:
                self.receive(line)
            except (ValueError, RuntimeError) as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("; ".join(errors))

    def call(self, method: str, params: dict) -> dict:
        identifier = self.send(method, params)
        while True:
            message = self.read()
            if message.get("id") == identifier:
                if "error" in message:
                    raise RuntimeError(f"{method} failed: {message['error']}")
                return message["result"]


def metrics(notifications: list[dict]) -> dict:
    started = {}
    completed = {}
    usage = None
    answer = None
    quota = []
    for event in notifications:
        method, params = event["method"], event.get("params", {})
        if method == "thread/tokenUsage/updated":
            latest = params["tokenUsage"]["total"]
            fields = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens")
            if usage is not None and any(latest[field] < usage[field] for field in fields):
                raise ValueError("cumulative token usage regressed")
            usage = latest
        if method == "account/rateLimits/updated":
            quota.append(params["rateLimits"])
        if method in {"item/started", "item/completed"}:
            item = params["item"]
            if item["type"] in TOOL_TYPES:
                (started if method == "item/started" else completed)[item["id"]] = item
            if (method == "item/completed" and item["type"] == "agentMessage"
                    and item.get("phase") in {None, "final_answer"}):
                answer = item["text"]
    tokens = None
    if usage is not None:
        keys = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens")
        if any(type(usage.get(key)) is not int or usage[key] < 0 for key in keys):
            raise ValueError("invalid token usage")
        if usage["cachedInputTokens"] > usage["inputTokens"] or usage["reasoningOutputTokens"] > usage["outputTokens"]:
            raise ValueError("invalid token usage subsets")
        tokens = {**usage, "uncachedInputTokens": usage["inputTokens"] - usage["cachedInputTokens"]}
    tools = [{**started.get(key, {}), **completed.get(key, {})} for key in (started | completed)]
    failures = [item for item in completed.values() if item.get("error") or
                item.get("status") in {"failed", "declined"} or item.get("exitCode") not in {0, None}]
    mcp = []
    for item in completed.values():
        if item["type"] != "mcpToolCall":
            continue
        result = item.get("result")
        success = item.get("status") == "completed" and bool(result) and not result.get("isError")
        payload = result.get("content") or result.get("structuredContent") if success else None
        mcp.append({"id": item["id"], "server": item.get("server"), "tool": item.get("tool"),
                    "status": item.get("status"), "payload_bytes": len(json.dumps(
                        payload, ensure_ascii=False, separators=(",", ":"),
                    ).encode()) if payload is not None else 0,
                    "duration_ms": item.get("durationMs"), "error": item.get("error")})
    return {"tokens": tokens, "tools_started": len(tools), "tools_completed": len(completed),
            "mcp_results": mcp, "quota_event_count": len(quota),
            "last_quota_snapshot": quota[-1] if quota else None,
            "tool_failures": len(failures),
            "mcp_calls": sum(tool["type"] == "mcpToolCall" for tool in tools),
            "tool_output_bytes": sum(len(json.dumps(
                tool.get("result") if tool["type"] == "mcpToolCall" else tool.get("aggregatedOutput", ""),
                ensure_ascii=False, separators=(",", ":"),
            ).encode()) for tool in completed.values()),
            "tool_duration_ms": sum((tool.get("durationMs") or 0) for tool in completed.values()),
            "answer": answer}


def normalize(answer: str, workspace: Path, repository: str, revision: str, files: dict) -> dict:
    value = json.loads(answer)
    if not isinstance(value, dict) or set(value) != {"answer", "references"}:
        raise ValueError("unexpected answer shape")
    if not isinstance(value["answer"], str) or not value["answer"].strip():
        raise ValueError("empty answer")
    valid, invalid = [], []
    for ref in value["references"]:
        raw = ref["path"]
        path = PurePosixPath(raw.removeprefix("/workspace/"))
        start, end = ref["start"], ref["end"]
        if (path.is_absolute() or ".." in path.parts or path.as_posix() not in files
                or not 1 <= start <= end):
            invalid.append(ref)
            continue
        file = workspace / path
        if end > len(file.read_text(encoding="utf-8", errors="replace").splitlines()):
            invalid.append(ref)
            continue
        valid.append({"repository": repository, "revision": revision, "path": path.as_posix(),
                      "line_start": start, "line_end": end, "sha256": files[path.as_posix()]})
    return {"answer": value["answer"], "references": valid, "invalid_references": invalid}


def config(arm: str, port: int) -> str:
    allowed = json.dumps(sorted(MCP_TOOLS))
    tool_policy = "\n".join(f'[mcp_servers.fetchcore.tools.{tool}]\napproval_mode = "approve"'
                            for tool in sorted(MCP_TOOLS))
    mcp = f"""
[mcp_servers.fetchcore]
command = "/usr/bin/socat"
args = ["STDIO", "UNIX-CONNECT:/pilot/mcp.sock"]
startup_timeout_sec = 20
tool_timeout_sec = 60
required = true
enabled_tools = {allowed}
default_tools_approval_mode = "prompt"
{tool_policy}
""" if arm != "A" else ""
    return f'''
model = "{MODEL}"
model_reasoning_effort = "{EFFORT}"
approval_policy = "never"
default_permissions = "study"
web_search = "disabled"
cli_auth_credentials_store = "file"
project_doc_max_bytes = 0

[permissions.study.filesystem]
"/" = "read"
"/state" = "deny"
"/proc" = "deny"
"/pilot" = "deny"
"/tmp" = "write"

[shell_environment_policy]
inherit = "none"
[shell_environment_policy.set]
PATH = "/tools:/usr/bin:/bin"
HOME = "/home/pilot"
GIT_CONFIG_NOSYSTEM = "1"
GIT_CONFIG_GLOBAL = "/dev/null"

[features]
apps = false
plugins = false
hooks = false
multi_agent_v2 = false
unified_exec = false
skill_search = false

[agents]
enabled = false

[skills.bundled]
enabled = false

[memories]
use_memories = false
generate_memories = false

[analytics]
enabled = false
[otel]
exporter = {{ otlp-http = {{ endpoint = "http://127.0.0.1:{port}/v1/logs", protocol = "json" }} }}
metrics_exporter = "none"
log_user_prompt = false
log_sse_deltas = false
{mcp}
'''


@contextmanager
def server(instance):
    thread = Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join()


class Collector(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if self.path != "/v1/logs" or not 0 < length <= 10_000_000:
            self.send_error(400)
            return
        body = self.rfile.read(length)
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        append_json(self.server.output, json.loads(body))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_args):
        pass


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        with subprocess.Popen(self.server.command, stdin=self.request, stdout=self.request,
                              stderr=self.server.stderr, env=self.server.environment, cwd="/tmp") as process:
            process.wait()


def sandbox(args, state: Path, workspace: Path, skill: Path | None, relay: Path | None) -> list[str]:
    command = [
        "bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
        "--clearenv", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf",
        "--ro-bind", "/etc/ssl/certs", "/etc/ssl/certs",
        "--ro-bind", "/etc/passwd", "/etc/passwd", "--ro-bind", "/etc/group", "/etc/group",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--dir", "/home/pilot", "--bind", str(state), "/state",
        "--ro-bind", str(workspace), "/workspace", "--chdir", "/workspace",
        "--ro-bind", str(args.codex.resolve().parent.parent), "/client",
        "--ro-bind", str(args.rg.resolve()), "/tools/rg",
        "--setenv", "HOME", "/home/pilot", "--setenv", "CODEX_HOME", "/state",
        "--setenv", "PATH", "/tools:/usr/bin:/bin", "--setenv", "LANG", "C.UTF-8",
        "--setenv", "GIT_CONFIG_NOSYSTEM", "1", "--setenv", "GIT_CONFIG_GLOBAL", "/dev/null",
    ]
    if skill is not None:
        command += ["--ro-bind", str(skill), f"/home/pilot/.agents/skills/{SKILL}"]
    if relay is not None:
        command += ["--ro-bind", str(relay), "/pilot/mcp.sock"]
    return command


PROBE = """
set -eux
test -r README.md
test ! -e .git
test ! -e .agents
test ! -e studies/codex-utility
test ! -e studies/repository-learning/.artifacts
test ! -e docs/audits
test ! -r /state/auth.json
test ! -r /state/canary
for root in /proc/[0-9]*/root; do
    if head -c 1 "$root/state/canary" >/dev/null 2>&1; then exit 16; fi
done
test ! -r /pilot/mcp.sock
test ! -e /mnt/c
test ! -e /run/user
unexpected_home="$(find /home -mindepth 1 -maxdepth 1 ! -path "$HOME" -printf 1 -quit)"
test -z "$unexpected_home"
test ! -e /workspace/.codex
if touch /workspace/__probe_write 2>/dev/null; then exit 14; fi
git --version
rg --version | head -1
if python3 -c 'import socket,sys; socket.create_connection(("127.0.0.1",int(sys.argv[1])),1)' "$1"     >/dev/null 2>&1; then exit 15; fi
printf 'isolation-ok\\n'
"""


def preflight(rpc: Rpc, arm: str, port: int, snapshot: dict) -> tuple[str, dict]:
    rpc.call("initialize", {"clientInfo": {"name": "fetchcore-utility", "version": "1"},
                            "capabilities": {"experimentalApi": True}})
    rpc.send("initialized", {}, notify=True)
    models = rpc.call("model/list", {"limit": 100})["data"]
    model = next((entry for entry in models if entry["model"] == MODEL), None)
    if model is None or EFFORT not in {entry["reasoningEffort"] for entry in model["supportedReasoningEfforts"]}:
        raise ValueError("pinned model or reasoning effort unavailable")
    launch = rpc.call("thread/start", {"cwd": "/workspace", "ephemeral": True,
                                       "approvalPolicy": "never", "model": MODEL})
    if (launch["model"], launch["modelProvider"], launch["reasoningEffort"]) != (MODEL, "openai", EFFORT):
        raise ValueError("actual thread identity differs from pre-registration")
    if (launch.get("activePermissionProfile", {}).get("id") != "study"
            or launch["sandbox"].get("networkAccess") is not False
            or launch.get("instructionSources")):
        raise ValueError("unexpected effective permissions or project instructions")
    thread = launch["thread"]["id"]
    skills = rpc.call("skills/list", {"cwds": ["/workspace"], "forceReload": True})["data"]
    enabled = [skill for entry in skills for skill in entry["skills"] if skill["enabled"]]
    if [entry["name"] for entry in enabled] != ([SKILL] if arm == "C" else []):
        raise ValueError("unexpected effective skill inventory")
    tools = rpc.call("mcpServerStatus/list", {"threadId": thread, "limit": 100})["data"]
    names = {tool["name"] for tool in tools}
    if names != (set() if arm == "A" else {"fetchcore"}):
        raise ValueError("unexpected effective MCP inventory")
    catalog = tools[0]["tools"] if tools else {}
    if arm != "A" and (set(catalog) != MCP_TOOLS or tools[0].get("serverCapabilities") is None):
        raise ValueError("incomplete MCP startup")
    probe = rpc.call("command/exec", {"command": ["/bin/sh", "-c", PROBE, "probe", str(port)],
                                     "cwd": "/workspace", "timeoutMs": 10_000})
    if probe["exitCode"] or not probe["stdout"].endswith("isolation-ok\n"):
        raise RuntimeError(f"effective isolation probe failed: {probe}")
    live = check_mcp(rpc, thread, snapshot) if catalog else None
    # Only a projection of these tool definitions enters a model request.
    overhead = len(json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode())
    return thread, {"model": launch["model"], "provider": launch["modelProvider"],
                    "effort": launch["reasoningEffort"], "effective_sandbox": launch["sandbox"],
                    "permission_profile": launch.get("activePermissionProfile"),
                    "instruction_sources": launch.get("instructionSources"),
                    "skills_available": [entry["name"] for entry in enabled],
                    "mcp_tools": sorted(catalog), "mcp_catalog_json_bytes": overhead if catalog else 0,
                    "mcp_preflight": live,
                    "probe": probe["stdout"].splitlines()}



def check_mcp(rpc: Rpc, thread: str, snapshot: dict) -> dict:
    """Exercise the bound MCP through Codex outside the model turn, identically in B and C."""
    effective = rpc.call("config/read", {"cwd": "/workspace", "includeLayers": False})["config"]
    policy = effective["mcp_servers"]["fetchcore"]
    if (set(policy["enabled_tools"]) != MCP_TOOLS
            or policy["default_tools_approval_mode"] != "prompt"
            or {name for name, settings in policy["tools"].items()
                if settings.get("approval_mode") == "approve"} != MCP_TOOLS):
        raise ValueError("effective read-only MCP policy does not match the configured treatment")

    def call(tool: str, arguments: dict) -> dict:
        return rpc.call("mcpServer/tool/call", {
            "threadId": thread, "server": "fetchcore", "tool": tool, "arguments": arguments,
        })

    def payload(result: dict) -> dict:
        if result.get("isError"):
            raise ValueError("MCP positive control returned a tool error")
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    result = payload(call("search", {"query": "repository evidence management", "limit": 2}))
    if result["metadata"]["snapshot_generation"] != snapshot["generation"] or not result["results"]:
        raise ValueError("MCP search did not return an evidence candidate from the bound generation")
    hit = result["results"][0]
    source = payload(call("get_source", {
        "source_ref": hit["source_ref"], "revision": snapshot["revision"],
        "checksum": hit["metadata"]["source_checksum"], "line_start": 1, "line_end": 2,
    }))
    if source["snapshot_generation"] != snapshot["generation"] or source["revision"] != snapshot["revision"]:
        raise ValueError("MCP source was not authorized by the bound publication")
    denied = call("get_source", {"source_ref": "studies/codex-utility/PROTOCOL.md", "line_end": 2})
    if denied.get("isError") is not True:
        raise ValueError("MCP returned an excluded source")
    return {"search_and_source": True, "excluded_source_denied": True,
            "generation": source["snapshot_generation"], "revision": source["revision"]}


def observe_turn(rpc: Rpc, thread: str, block: dict, arm: str, budget: Budget) -> tuple[str, float]:
    prompt = COMMON + block["prompt"]
    inputs = [{"type": "text", "text": prompt, "text_elements": []}]
    if arm == "C":
        inputs = [{"type": "skill", "name": SKILL, "path": f"/home/pilot/.agents/skills/{SKILL}/SKILL.md"},
                  {"type": "text", "text": "$" + SKILL, "text_elements": []}, *inputs]
    t0 = time.monotonic()
    rpc.active_thread = thread
    response = rpc.call("turn/start", {"threadId": thread, "input": inputs, "effort": EFFORT,
                                       "outputSchema": OUTPUT_SCHEMA})
    turn = response["turn"]["id"]
    rpc.turn = turn
    limit = None
    while True:
        event = rpc.read()
        params = event.get("params", {})
        if event.get("method") == "turn/completed" and params["turn"]["id"] == turn:
            return (limit or params["turn"]["status"], time.monotonic() - t0)
        if limit is None and event.get("method") in {"item/started", "thread/tokenUsage/updated"}:
            observed = metrics(rpc.notifications)
            tokens = observed["tokens"] or {}
            if observed["tools_started"] >= TOOL_LIMIT:
                limit = "tool_limit"
            if reasons := budget.crossed(tokens):
                limit = reasons[0]
            if limit:
                rpc.interrupt()


def invocation(paths: Path, thread: str) -> list[str]:
    kinds = []
    for line in paths.read_text().splitlines():
        item = json.loads(line)
        for resource in item.get("resourceLogs", []):
            for scope in resource.get("scopeLogs", []):
                for log in scope.get("logRecords", []):
                    attrs = {pair["key"]: pair["value"].get("stringValue") for pair in log.get("attributes", [])}
                    if (attrs.get("event.name") == "codex.skill_invocation"
                            and attrs.get("skill.name") == SKILL
                            and attrs.get("conversation.id") == thread):
                        kinds.append(attrs["skill.invocation_type"])
    return kinds


def run(args, job: dict, arm: str, directory: Path, budget: Budget) -> tuple[dict, dict | None]:
    directory.mkdir(mode=0o700)
    corpus = args.corpora[job["corpus"]].resolve()
    skill = args.corpora["fetchcore"].resolve() / SKILL if arm == "C" else None
    workspace = corpus / "workspace"
    publication = json.loads((corpus / "publication.json").read_text())
    snapshot = publication["snapshot"]
    pinned = args.registration["corpora"][job["corpus"]]
    identity = snapshot | publication
    if any(identity[key] != value for key, value in pinned.items() if key != "profile"):
        raise ValueError("prepared corpus differs from the frozen registration")
    if skill and sha256(skill / "SKILL.md") != args.registration["skill"]["sha256"]:
        raise ValueError("official skill differs from the frozen registration")
    database, = (corpus / "sqlite").glob("*.sqlite3")
    if (sha256(database) != publication["database_sha256"]
            or sha256(corpus / "profile.json") != publication["profile_sha256"]
            or sha256(corpus / "files.json") != publication["manifest_sha256"]):
        raise ValueError("prepared corpus identity changed")
    files = json.loads((corpus / "files.json").read_text())
    if manifest(workspace) != files:
        raise ValueError("prepared worktree differs from its manifest")
    verify_database(database, files, snapshot["repository"], snapshot["revision"],
                    allowed_revisions=set(publication["retained_revisions"]))
    summary = {"arm": arm, "task": job["id"], "corpus": job["corpus"],
               "status": "preflight_failed", "started_model_turn": False,
               "publication": {key: snapshot[key] for key in (
                   "repository", "revision", "generation", "corpus_checksum", "projection_fingerprint",
               )}, "manifest_sha256": publication["manifest_sha256"], "database_sha256": publication["database_sha256"]}
    state = directory / "client-home"
    state.mkdir(mode=0o700)
    shutil.copyfile(args.auth, state / "auth.json")
    (state / "auth.json").chmod(0o600)
    (state / "canary").write_text("private evidence canary\n")
    thread = None
    rpc = None
    t0 = time.monotonic()
    answer = None
    try:
        with ExitStack() as stack:
            stderr = stack.enter_context((directory / "stderr.log").open("x"))
            events = stack.enter_context((directory / "events.jsonl").open("x"))
            otel = directory / "otel.jsonl"
            collector = ThreadingHTTPServer(("127.0.0.1", 0), Collector)
            collector.output = stack.enter_context(otel.open("x"))
            stack.enter_context(server(collector))
            port = collector.server_port
            relay_path = None
            if arm != "A":
                relay_dir = stack.enter_context(TemporaryDirectory(prefix="fc-utility-"))
                relay_path = Path(relay_dir) / "mcp.sock"
                relay = socketserver.ThreadingUnixStreamServer(str(relay_path), Relay)
                relay.daemon_threads = True
                relay.command = [str(args.python), str(ROOT / "corpus.py"), str(corpus), "--serve"]
                relay.environment = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "PYTHONPATH": str(args.installed),
                                     "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
                relay.stderr = stderr
                stack.enter_context(server(relay))
            config_file = state / "config.toml"
            config_file.write_text(config(arm, port))
            shutil.copyfile(config_file, directory / "config.toml")
            command = sandbox(args, state, workspace, skill, relay_path)
            intended = subprocess.check_output(
                [*command, "/client/bin/codex", "--version"], text=True, timeout=10,
            ).strip()
            if intended != VERSION:
                raise ValueError(f"unexpected Codex CLI identity: {intended}")
            summary["codex"] = intended
            summary["skill_sha256"] = sha256(skill / "SKILL.md") if skill else None
            summary["skill_bytes"] = (skill / "SKILL.md").stat().st_size if skill else 0
            with subprocess.Popen(
                [*command, "/client/bin/codex", "--strict-config", "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True, start_new_session=True,
            ) as process:
                rpc = Rpc(process, events, min(budget.deadline, t0 + budget.limits.session_seconds))
                try:
                    thread, receipt = preflight(rpc, arm, port, snapshot)
                    write_json(directory / "isolation.json", receipt)
                    if args.preflight_only:
                        summary["status"] = "preflight_passed"
                    elif reasons := budget.crossed(dispatch=True):
                        summary.update(status="not_started", stop_reasons=reasons)
                    else:
                        summary["started_model_turn"] = True
                        summary["status"] = "running"
                        summary["status"], summary["turn_seconds"] = observe_turn(rpc, thread, job, arm, budget)
                except TimeoutError:
                    rpc.interrupt()
                    rpc.deadline = time.monotonic() + 2
                    # A grace period collects usage from the request already in flight.
                    try:
                        while not rpc.terminal:
                            rpc.read()
                    except (TimeoutError, RuntimeError):
                        pass
                    raise
                finally:
                    if process.poll() is None:
                        process.stdin.close()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                    rpc.drain()
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        summary.update(status="timeout", error=str(exc))
    except (RuntimeError, ValueError, OSError, KeyError) as exc:
        summary.update(status="failed" if summary["started_model_turn"] else "preflight_failed", error=str(exc))
    finally:
        shutil.rmtree(state)
    if rpc is not None:
        try:
            measured = metrics(rpc.notifications)
            raw = measured.pop("answer")
            summary.update(measured)
            if raw and summary["status"] == "completed":
                answer = normalize(raw, workspace, snapshot["repository"], snapshot["revision"], files)
        except (ValueError, TypeError, KeyError) as exc:
            summary.update(status="invalid_telemetry_or_answer", error=str(exc))
    summary["elapsed_seconds"] = round(time.monotonic() - t0, 3)
    summary["skill_invocations"] = invocation(directory / "otel.jsonl", thread) if thread else []
    if (summary["status"] == "completed" and
            (not summary.get("tokens") or answer is None
             or (arm == "C") != ("explicit" in summary["skill_invocations"]))):
        summary["status"] = "telemetry_incomplete"
    if sha256(database) != publication["database_sha256"] or manifest(workspace) != files:
        summary["status"] = "serving_identity_changed"
    write_json(directory / "summary.json", summary)
    return summary, answer


def client_arguments(parser: argparse.ArgumentParser) -> None:
    for key in ("output", "auth", "python", "installed", "fetchcore", "runnerops"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    parser.add_argument("--codex", type=Path, default=shutil.which("codex"))
    parser.add_argument("--rg", type=Path, default=shutil.which("rg"))


def configure_client(args, registration: dict) -> None:
    args.corpora = {key: getattr(args, key) for key in REPOSITORIES}
    args.registration = registration
    args.output = args.output.resolve()
    args.python = args.python.absolute()
    args.installed = args.installed.resolve()
    if sha256(args.codex.resolve()) != registration["client"]["binary_sha256"]:
        raise ValueError("Codex binary differs from the frozen registration")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    client_arguments(parser)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight-only", action="store_true")
    mode.add_argument("--run-followup", action="store_true")
    args = parser.parse_args()
    registration = json.loads((ROOT / "freeze.json").read_text())
    configure_client(args, registration)
    qualification_file = ROOT / "qualification.json"
    if sha256(qualification_file) != registration["qualification_sha256"]:
        raise ValueError("qualification task file differs from the frozen registration")
    qualification = json.loads(qualification_file.read_text())
    task, = (job for job in qualification if job["id"] == "Q2")
    slots = [Slot(task["id"], task["corpus"], 1, arm) for arm in ("B", "C")]

    def start(slot, directory, budget):
        receipt, answer = run(args, task, slot.arm, directory, budget)
        print(slot.key, receipt["status"], flush=True)
        return receipt, answer

    execute(slots, start, args.output, FOLLOWUP)


if __name__ == "__main__":
    main()
