"""Helpers of notebook 22: small clients that speak JSON-RPC to `agac-lsp` and `agac mcp`,
a tiny MCP server for a `kind: mcp` action, and a diagram.

Both clients start the program, write one message, and read the answer, as an editor or an
AI assistant does. They print nothing themselves: the notebook shows what they return.
"""

from __future__ import annotations

import json
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import agent_actions

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.paths import AGAC

SKILLS = Path(agent_actions.__file__).parent / "skills"   # the skills that `agac skills install` copies
LSP = str(Path(AGAC).with_name("agac-lsp"))


class McpClient:
    """`agac mcp` (or any MCP server) on standard input and output: one JSON message per line."""

    def __init__(self, *command: str, cwd: Path | None = None) -> None:
        self.process = subprocess.Popen(list(command), cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, bufsize=1)
        self._next = 0

    def request(self, method: str, params: dict | None = None, timeout: float = 120) -> dict:
        """Send one request and return its reply (the whole JSON-RPC message)."""
        self._next += 1
        self._write({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params or {}})
        end = time.time() + timeout
        while time.time() < end:
            message = json.loads(self.process.stdout.readline())
            if message.get("id") == self._next:
                return message
        raise TimeoutError(f"no reply to {method} after {timeout}s")

    def notify(self, method: str) -> None:
        self._write({"jsonrpc": "2.0", "method": method})

    def start(self) -> dict:
        """The MCP handshake: initialize, then the initialized notification."""
        reply = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "agac-course", "version": "1"}})
        self.notify("notifications/initialized")
        return reply

    def call(self, tool: str, **arguments: Any) -> tuple[bool, str]:
        """Call one tool; return (isError, the text it answered)."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})["result"]
        return bool(result.get("isError")), "\n".join(c.get("text", "") for c in result["content"])

    def stop(self) -> str:
        """Close standard input (the client leaves); return what the server wrote on stderr."""
        self.process.stdin.close()
        self.process.wait(timeout=30)
        return self.process.stderr.read().strip()

    def _write(self, message: dict) -> None:
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()


class LspClient:
    """`agac-lsp --stdio`: LSP messages framed by a Content-Length header, as an editor sends them."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.process = subprocess.Popen([LSP, "--stdio"], cwd=root, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.messages: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self._next = 0
        self.notifications: list[dict] = []

    def start(self) -> dict:
        """initialize with the project as the workspace folder (the server indexes it then)."""
        reply = self.request("initialize", {"processId": None, "rootUri": self.root.as_uri(), "capabilities": {},
                                            "workspaceFolders": [{"uri": self.root.as_uri(), "name": self.root.name}]})
        self._write({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        return reply

    def open(self, path: Path) -> list[dict]:
        """Open a file as an editor does; return the diagnostics the server publishes for it."""
        self._write({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": {
            "uri": path.as_uri(), "languageId": "yaml", "version": 1, "text": path.read_text(encoding="utf-8")}}})
        end = time.time() + 30
        while time.time() < end:
            for note in self.notifications:
                if note.get("method") == "textDocument/publishDiagnostics" and note["params"]["uri"] == path.as_uri():
                    return note["params"]["diagnostics"]
            self._wait_one(1)
        raise TimeoutError("no diagnostics after 30s")

    def at(self, method: str, path: Path, text: str, offset: int = 1) -> Any:
        """Send *method* at the first place where *text* is in *path* (*offset* characters into it)."""
        lines = path.read_text(encoding="utf-8").splitlines()
        line = next(i for i, content in enumerate(lines) if text in content)
        position = {"line": line, "character": lines[line].index(text) + offset}
        return self.request(method, {"textDocument": {"uri": path.as_uri()}, "position": position})["result"]

    def request(self, method: str, params: dict) -> dict:
        self._next += 1
        self._write({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params})
        end = time.time() + 30
        while time.time() < end:
            message = self._wait_one(1)
            if message is not None and message.get("id") == self._next and "method" not in message:
                return message
        raise TimeoutError(f"no reply to {method}")

    def stop(self) -> int:
        self.request("shutdown", {})
        self._write({"jsonrpc": "2.0", "method": "exit"})
        return self.process.wait(timeout=30)

    def _wait_one(self, timeout: float) -> dict | None:
        try:
            message = self.messages.get(timeout=timeout)
        except queue.Empty:
            return None
        if "method" in message:            # a notification, or a request from the server
            self.notifications.append(message)
        return message

    def _write(self, message: dict) -> None:
        data = json.dumps(message).encode()
        self.process.stdin.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
        self.process.stdin.flush()

    def _read(self) -> None:
        while True:
            headers = {}
            while True:
                line = self.process.stdout.readline()
                if not line:
                    return
                line = line.decode().strip()
                if not line:
                    break
                name, value = line.split(":", 1)
                headers[name.lower()] = value.strip()
            self.messages.put(json.loads(self.process.stdout.read(int(headers["content-length"]))))


def relative(uri: str, root: Path) -> str:
    """A file:// URI shown relative to the project."""
    return str(Path(uri.removeprefix("file://")).relative_to(root))


PLANS_SERVER = '''\
"""A tiny MCP server with one tool: the reply time that each plan promises."""
import json
import sys

HOURS = {"free": 48, "pro": 24, "enterprise": 4}
TOOL = {"name": "reply_time", "description": "Hours within which support must reply, by plan.",
        "inputSchema": {"type": "object", "properties": {"tier": {"type": "string"}}, "required": ["tier"]}}


def answer(method, params):
    if method == "initialize":
        return {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                "serverInfo": {"name": "plans", "version": "1"}}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        tier = params["arguments"].get("tier")
        if tier not in HOURS:
            return {"isError": True, "content": [{"type": "text", "text": f"unknown plan {tier!r}"}]}
        result = {"reply_within_hours": HOURS[tier]}
        return {"structuredContent": result, "content": [{"type": "text", "text": json.dumps(result)}]}


for line in sys.stdin:                     # one JSON-RPC message per line
    request = json.loads(line)
    if "id" in request:                    # a notification gets no reply
        reply = answer(request["method"], request.get("params") or {})
        print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": reply}), flush=True)
'''


def write_plans_server(project: Path) -> Path:
    """Write the tiny MCP server into the project, and declare it in agent_actions.yml."""
    path = project / "servers" / "plans.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(PLANS_SERVER, encoding="utf-8")
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8")
                      + f"mcp_servers:\n  plans:\n    command: {sys.executable}\n    args: [servers/plans.py]\n",
                      encoding="utf-8")
    return path


def related_skills(skill: str) -> list[str]:
    """The skills that the "## Related skills" part of SKILL.md names."""
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    part = text.split("## Related skills", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"^- `([\w-]+)`", part, flags=re.MULTILINE)


def files_in(skill: str, folder: str) -> int:
    path = SKILLS / skill / folder
    return len([p for p in path.iterdir() if p.is_file()]) if path.exists() else 0


def quote(path: Path, contains: str) -> str:
    """The first line of *path* that holds *contains*, with its line number."""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if contains in line:
            return f"{path.name}:{number}: {line.strip()[:150]}"
    raise ValueError(f"{path} does not contain {contains!r}")


def directions_diagram():
    nodes = [
        Node("assistant", "AI assistant\n(Claude Code)", "step"),
        Node("server", "agac mcp:\n13 tools, sandbox\nby default", "step"),
        Node("project", "your project:\nruns, store", "store"),
        Node("action", "kind: mcp action:\none call a record", "tool"),
        Node("other", "another MCP\nserver (plans.py)", "step"),
    ]
    edges = [Edge("assistant", "server", "calls"), Edge("server", "project", "runs agac"),
             Edge("project", "action", "a run"), Edge("action", "other", "calls")]
    return flow(nodes, edges, title="MCP in two directions",
                note="Left: agac is the server an assistant calls. Right: agac is the client that calls a server.")
