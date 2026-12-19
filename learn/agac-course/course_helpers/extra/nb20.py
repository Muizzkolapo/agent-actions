"""Helpers of notebook 20: a model that follows category definitions, the docs server in the
background, a browser screenshot, and small readers of the run logs."""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from course_helpers.paths import AGAC
from course_helpers.shell import Result, _environment, run

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

# Without definitions in the prompt, the model guesses from the first word it knows; with
# them, it uses them. A stand-in for a real model that reads instructions.
_GUESS = [
    ("technical", ("app", "error", "export", "sign", "email", "slow", "sync", "images", "search", "api",
                   "account", "password", "plan", "seats")),
    ("billing", ("charge", "billed", "invoice", "refund", "card", "price", "upgrade", "cancel")),
    ("spam", ("prize", "cruise", "money")),
]
_DEFINED = [
    ("spam", ("prize", "cruise", "watches", "money")),
    ("billing", ("charge", "billed", "invoice", "refund", "card", "cancel", "price", "discount", "upgrade",
                 "payment")),
    ("account", ("account", "password", "email", "locked", "seats", "delete")),
    ("technical", ("crash", "sync", "slow", "error", "api", "export", "images", "search", "sign-on", "sso")),
]
_URGENT = ("blocks", "cannot", "locked", "declined", "crash", "closes", "nobody", "never", "every write")

DEFINITIONS = """\
Definitions: billing is charges, invoices, refunds, plans and prices; account is sign-in, passwords,
seats, the email address and deleting an account; technical is the app or the API not working;
spam is ads and scams. High urgency: the customer cannot work, pay or sign in.

"""


def _first(text: str, words: list[tuple[str, tuple[str, ...]]]) -> str:
    for label, keys in words:
        if any(key in text for key in keys):
            return label
    return "account"


def definitions_model(prompt_text: str, properties: dict, model: str) -> dict:
    """The local model's answer to classify: it uses the definitions when the prompt has them."""
    ticket = " ".join(re.findall(r"^(?:Subject|Message): (.*)$", prompt_text, flags=re.M)).lower()
    if "Definitions:" in prompt_text:
        urgent = any(word in ticket for word in _URGENT)
        return {"category": _first(ticket, _DEFINED), "urgency": "high" if urgent else "normal"}
    return {"category": _first(ticket, _GUESS), "urgency": "high" if "blocks" in ticket else "normal"}


def edit_workflow(project: Path, old: str, new: str) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def add_to_workflow(project: Path, text: str) -> None:
    """Add *text* at the end of the workflow file, and print it."""
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + text, encoding="utf-8")
    print(text.strip("\n"))


def use_local_model(project: Path, server, model: str = "stub-model") -> None:
    """Point classify at *server* (an endpoint named local) and print the changed lines."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    edit_workflow(project, "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here\n"
                  "  model_name: mock\n", f"  model_vendor: local\n  model_name: {model}\n")


def key_lines(result: Result, *patterns: str) -> None:
    """Print the command, the parts of its output that match *patterns*, and its exit code."""
    print(f"$ {result.command}")
    shown: list[str] = []
    for pattern in patterns:
        for found in result.find(pattern):
            if found not in shown:
                shown.append(found)
                print(found)
    print(f"[exit code {result.code}]")


def events(path: Path) -> list[dict]:
    """The events of one run log (one JSON object per line)."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def levels(path: Path) -> dict[str, int]:
    return dict(Counter(event["level"] for event in events(path)).most_common())


def free_port() -> int:
    """A port no program listens on now: the system picks it for a socket bound to port 0."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class DocsServer:
    """`agac docs --port <port>` in the background, until ``stop()``."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.command = f"agac docs --port {self.port}"
        self._process: subprocess.Popen | None = None
        self._log = project / "docs_server.log"

    def start(self, timeout: float = 120) -> "DocsServer":
        print(f"$ {self.command}    (in the background)")
        self._process = subprocess.Popen([AGAC, "docs", "--port", str(self.port)], cwd=self.project,
                                         stdout=self._log.open("w"), stderr=subprocess.STDOUT,
                                         env=_environment(None))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                raise AssertionError("agac docs stopped:\n" + self._log.read_text())
            try:
                urllib.request.urlopen(self.url + "/", timeout=5)
                break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(0.2)
        print("\n".join(line for line in self._log.read_text().splitlines() if line.strip()))
        return self

    def get(self, path: str) -> Any:
        with urllib.request.urlopen(self.url + path, timeout=60) as response:
            return json.loads(response.read())

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            self._process.wait(10)
        self._process = None


_COMPARE_SCRIPT = """\
// Open the dashboard, go to Runs > Compare runs, compare the action, and save a screenshot.
const { chromium } = require('playwright');
(async () => {
  const [base, action, out] = process.argv.slice(2);
  const browser = await chromium.launch();
  const page = await browser.newPage({viewport: {width: 1300, height: 760}});
  await page.goto(base + '/', {waitUntil: 'networkidle'});
  await page.getByText('Runs', {exact: true}).first().click();
  await page.getByRole('button', {name: 'Compare runs'}).click();
  await page.locator('label:has-text("Action") select').selectOption(action);
  await page.getByRole('button', {name: 'Compare', exact: true}).click();
  await page.getByText('metric.correct').first().waitFor({timeout: 30000});
  await page.screenshot({path: out});
  await browser.close();
  console.log('saved ' + out);
})().catch(error => { console.error(error.message); process.exit(1); });
"""


def screenshot_compare(server: DocsServer, action: str, out: Path) -> Path | None:
    """Drive a headless Chromium through the Compare runs view; None when Node or Playwright is missing."""
    node = shutil.which("node")
    if node is None:
        print("Node.js is not installed: no screenshot.")
        return None
    script = out.with_suffix(".js")
    script.write_text(_COMPARE_SCRIPT, encoding="utf-8")
    result = run(node, script.name, server.url, action, out.name, cwd=out.parent, show=False)
    if result.code != 0:
        print("No screenshot:", result.text[-300:])
        return None
    print(f"$ node {script.name} {server.url} {action} {out.name}\n{result.out.strip()}")
    return out
