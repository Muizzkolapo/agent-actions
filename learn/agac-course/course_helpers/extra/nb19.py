"""Helpers of notebook 19: a weak model behind the local server, a reviewer that talks HTTP to
agac's review server, and a diagram.

agac's review server is a small web app on 127.0.0.1. A person uses it in a browser; here a
script sends the same HTTP requests the page sends (`/api/context`, `/api/review-record`,
`/api/submit`), so the notebook runs without a person.
"""

from __future__ import annotations

import json
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from course_helpers.diagrams import Edge, Node, flow
from course_helpers.paths import AGAC
from course_helpers.shell import Result, _environment

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

_WORDS = [
    ("spam", ("prize", "cruise", "watches", "money", "free")),
    ("billing", ("charge", "billed", "invoice", "refund", "card", "cancel", "price", "discount", "payment")),
    ("account", ("account", "password", "email", "locked", "sign in")),
    ("technical", ("crash", "sync", "slow", "error", "api", "export", "images", "search")),
]


def weak_label(text: str) -> str:
    """A category from words in the ticket, in a fixed order, as a weak model might give it.

    It is right for most tickets and wrong for a few: "Free" in a subject reads as spam,
    and "sign in" reads as an account problem even when the cause is technical.
    """
    text = text.lower()
    for label, words in _WORDS:
        if any(word in text for word in words):
            return label
    return "account"


def weak_model(prompt_text: str, properties: dict, model: str) -> dict:
    """The local model's answer for each of the three LLM actions of this notebook."""
    note = re.search(r"^Reviewer note: .*?should be (\w+)", prompt_text, flags=re.M)
    if note:                                          # the action relabel
        return {"category": note.group(1)}
    if "reply" in properties:                         # the action draft_reply
        category = re.search(r"to a (\w+) ticket", prompt_text)
        return {"reply": f"Thank you for writing. Our {category.group(1) if category else ''} team will help you."}
    found = " ".join(re.findall(r"^(?:Subject|Message): (.*)$", prompt_text, flags=re.M))
    urgent = any(w in found.lower() for w in ("blocks", "locked", "crash", "declined", "error", "never"))
    return {"category": weak_label(found), "urgency": "high" if urgent else "normal"}


def use_local_model(project: Path, server, model: str = "weak-model") -> None:
    """Point every LLM action at *server* (an endpoint named local), and print the changes."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    edit_workflow(project, "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here\n"
                  "  model_name: mock\n", f"  model_vendor: local           # the endpoint in agent_actions.yml\n"
                  f"  model_name: {model}\n")


def edit_workflow(project: Path, old: str, new: str, quiet: bool = False) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if not quiet:
        for line in old.splitlines():
            print("  -", line)
        for line in new.splitlines():
            print("  +", line)


def add_to_workflow(project: Path, text: str) -> None:
    """Add *text* at the end of the workflow file, and print it."""
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + text, encoding="utf-8")
    print(text.strip("\n"))


def free_port() -> int:
    """A port no program listens on now: the system picks it for a socket bound to port 0."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def decide(record: dict, gold: dict[str, dict]) -> dict:
    """What the reviewer decides for one record of the review page.

    The reviewer knows each ticket's correct category: approve when the model's category
    is right, reject with a comment that names the right one when it is not.
    """
    right = gold[record["id"]]["category"]
    if record["category"] == right:
        return {"hitl_status": "approved"}
    return {"hitl_status": "rejected", "user_comment": f"Wrong category: it should be {right}."}


class ReviewRun:
    """An agac command that stops at a human review action, run in the background.

    ``start()`` waits for the line "HITL approval UI ready at: <url>" and for the server
    to answer. ``get`` and ``post`` talk to it. ``finish()`` waits for the command to end.
    """

    def __init__(self, project: Path, *args: str, env: dict[str, str] | None = None) -> None:
        self.project, self.args, self.env = project, args, env or {}
        self.command = "agac " + " ".join(args)
        self.lines: list[str] = []
        self.url: str | None = None
        self._ready = threading.Event()
        self._process: subprocess.Popen | None = None

    def start(self, timeout: float = 60) -> "ReviewRun":
        print(f"$ {self.command}    (in the background)")
        self._process = subprocess.Popen([AGAC, *self.args], cwd=self.project, text=True,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         env=_environment(self.env))
        threading.Thread(target=self._read, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not self._ready.wait(0.1):
            if self._process.poll() is not None or time.monotonic() > deadline:
                break
        if not self._ready.is_set():
            self.stop()
            raise AssertionError("no review server started:\n" + "\n".join(self.lines))
        for _ in range(200):          # the line is printed just before the server listens
            try:
                self.get("/api/session")
                break
            except urllib.error.URLError:
                time.sleep(0.05)
        print("HITL approval UI ready at:", self.url)
        return self

    def _read(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        for line in self._process.stdout:
            self.lines.append(line.rstrip())
            found = re.search(r"HITL approval UI ready at: (http://\S+)", line)
            if found:
                self.url = found.group(1).replace("localhost", "127.0.0.1")
                self._ready.set()

    def get(self, path: str) -> Any:
        with urllib.request.urlopen(self.url + path, timeout=10) as response:
            return json.loads(response.read())

    def post(self, path: str, body: dict, session: str | None = None) -> tuple[int, dict]:
        headers = {"content-type": "application/json"}
        if session is not None:
            headers["X-HITL-Session"] = session
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                         headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def finish(self, expect: int | None = None, timeout: float = 120) -> Result:
        """Wait for the command to end; return its output without the server's request log."""
        assert self._process is not None
        try:
            code = self._process.wait(timeout)
        finally:
            self.stop()
        time.sleep(0.1)
        text = "\n".join(line for line in self.lines if '"GET /' not in line and '"POST /' not in line)
        result = Result(self.command, code, text, "")
        if expect is not None and code != expect:
            raise AssertionError(f"`{self.command}` ended with exit code {code}, expected {expect}.\n{text}")
        return result

    def progress(self) -> list[str]:
        """The command's output so far, without the review server's request log."""
        return [line for line in self.lines if line.strip() and '"GET /' not in line and '"POST /' not in line]

    def requests(self) -> list[str]:
        """The request log lines of the review server (method, path, status)."""
        return [re.sub(r'^.*"(\w+ \S+) HTTP/1.1" (\d+).*$', r"\1 -> \2", line)
                for line in self.lines if '"GET /' in line or '"POST /' in line]

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
            self._process.wait(10)


def key_lines(result: Result, *patterns: str) -> None:
    """Print the command, the parts of its output that match *patterns*, and its exit code."""
    print(f"$ {result.command}")
    shown: list[str] = []
    for pattern in patterns:
        for found in result.find(pattern):
            if found not in shown:          # a message can be both logged and printed
                shown.append(found)
                print(found)
    print(f"[exit code {result.code}]")


def review_diagram():
    nodes = [
        Node("classify", "classify", "llm"),
        Node("review", "review\n(a person decides)", "hitl"),
        Node("gate", "guard on\nreview.hitl_status", "gate"),
        Node("draft", "draft_reply", "llm"),
        Node("relabel", "relabel\n(reads the comment)", "llm"),
    ]
    edges = [Edge("classify", "review", "24 records"), Edge("review", "gate", "decision\nas fields"),
             Edge("gate", "draft", "approved"), Edge("gate", "relabel", "rejected")]
    return flow(nodes, edges, title="Human review as an action in the graph",
                note="Both later actions read the same decision fields; each guard filters the other records.")
