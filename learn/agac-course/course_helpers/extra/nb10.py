"""Helpers of notebook 10: read the attempts from the event log, start a run in the
background, and a local model that answers with a rate limit or a quota stop."""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

from course_helpers import store
from course_helpers.paths import AGAC
from course_helpers.shell import _environment
from course_helpers.stub_model import StubError, schema_default

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"
IO = "agent_workflow/triage/agent_io"
_FAILS = re.compile(r"fails attempt (\d+) of record ([0-9a-f-]+) \(input \w+\) with (\w+)")


def edit_workflow(project: Path, old: str, new: str, show: bool = True) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    if show:
        for line in old.splitlines():
            print("  -", line)
        for line in new.splitlines():
            print("  +", line)


def events(project: Path, sandbox: bool = True) -> list[dict]:
    """The events of the last command, from ``logs/events.json`` (one JSON object a line)."""
    folder = project / IO / ("sandbox/logs" if sandbox else "logs")
    out = []
    for line in (folder / "events.json").read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def count_events(project: Path, sandbox: bool = True) -> Counter:
    """How many events of each type the last command logged."""
    return Counter(e.get("event_type") for e in events(project, sandbox))


def messages(project: Path, containing: str, sandbox: bool = True) -> list[str]:
    """The log messages of the last command that hold *containing*."""
    return [e["message"] for e in events(project, sandbox) if containing in e.get("message", "")]


def ticket_ids(project: Path, action: str = "classify", sandbox: bool = True) -> dict[str, str]:
    """``{source_guid: ticket id}`` for the stored records of *action*."""
    return {r["source_guid"]: r["content"]["source"]["id"]
            for r in store.records(project, action, sandbox=sandbox)}


def failed_attempts(project: Path) -> list[tuple[str, int, str]]:
    """``(record id, attempt, error kind)`` for each attempt the scenario failed in the last command."""
    out = []
    for message in messages(project, "fails attempt"):
        found = _FAILS.search(message)
        if found:
            out.append((found.group(2), int(found.group(1)), found.group(3)))
    return out


def failures_per_record(project: Path) -> Counter:
    """``{record id: attempts the scenario failed}`` in the last command."""
    return Counter(record for record, _, _ in failed_attempts(project))


def start_in_background(project: Path, *args: str) -> subprocess.Popen:
    """Start ``agac <args>`` without waiting, and return when it holds the run lock."""
    lock = project / IO / "store" / "triage.db.lock"
    process = subprocess.Popen([AGAC, *args], cwd=project, env=_environment(None),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(300):
        if lock.exists() and lock.read_text(encoding="utf-8").strip().isdigit():
            print(f"started: agac {' '.join(args)}  (pid {process.pid}, it holds the run lock)")
            return process
        time.sleep(0.05)
    process.kill()
    raise RuntimeError("the background run never took the run lock")


def finish(process: subprocess.Popen) -> int:
    """Wait for a background run; print its last line and return its exit code."""
    out, _ = process.communicate(timeout=120)
    last = [line for line in out.splitlines() if line.strip()][-3:]
    print("the background run ended:", *last, f"[exit code {process.returncode}]", sep="\n  ")
    return process.returncode


def use_local_model(project: Path, server, model: str = "fake-model") -> None:
    """Point the workflow at *server* (an ``endpoints:`` entry) instead of the mock."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"  model_vendor: .*\n", "  model_vendor: local          # the endpoint in agent_actions.yml\n", text)
    text = re.sub(r"  model_name: .*\n", f"  model_name: {model}\n", text)
    path.write_text(text, encoding="utf-8")
    # A client that gives up on a slow answer closes the socket; keep that out of the notebook.
    server._server.handle_error = lambda request, address: None


class Provider:
    """The answers of a provider with two kinds of trouble.

    * ``rate_limited``: every request for this ticket gets HTTP 429, a rate limit.
    * ``quota_stop``: the first request for this ticket gets HTTP 402 with the code
      ``insufficient_quota``: the account's money is used up. Later requests work.

    Every other request gets an answer that fits the schema. ``requests`` counts the
    requests per ticket subject.
    """

    def __init__(self, rate_limited: str | None = None, quota_stop: str | None = None) -> None:
        self.rate_limited, self.quota_stop = rate_limited, quota_stop
        self.requests: Counter = Counter()

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        subject = re.search(r"^Subject: (.*)$", prompt_text, flags=re.M)
        subject = subject.group(1) if subject else ""
        self.requests[subject] += 1
        if subject == self.rate_limited:
            raise StubError(429, "Rate limit reached for requests.", code="rate_limit_exceeded")
        if subject == self.quota_stop:
            self.quota_stop = None
            raise StubError(402, "You exceeded your current quota.", code="insufficient_quota")
        return schema_default(schema_properties)


RATE_LIMIT_SCENARIO = """\
seed: 7                                         # the same faults on every run
actions:
  classify:
    errors: {rate: 0.25, kinds: [rate_limit]}   # about 1 call in 4 fails with a rate limit
"""


def rate_limit_scenario(project: Path) -> None:
    """Write the rate-limit scenario of Experiment 10.1 as the project's sandbox.yml."""
    (project / "sandbox.yml").write_text(RATE_LIMIT_SCENARIO, encoding="utf-8")


def kind_scenario(project: Path, kinds: dict[str, str]) -> dict[str, str]:
    """Write a sandbox.yml whose ``records:`` entries fail ticket -> error kind on every attempt.

    A ``match`` reads the fields the action observes, so it selects a ticket by its subject.
    """
    from course_helpers.running_example import tickets

    subjects = {t["id"]: t["subject"] for t in tickets()}
    lines = ["seed: 7", "records:"]
    for ticket, kind in kinds.items():
        lines += [f"  - match: {{source.subject: {subjects[ticket]!r}}}   # {ticket}",
                  f"    actions: {{classify: {{error: {kind}}}}}"]
    (project / "sandbox.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return kinds


def timed(action):
    """Run *action*; return its result and the seconds it took, rounded to whole seconds."""
    start = time.perf_counter()
    result = action()
    return result, round(time.perf_counter() - start)


def ticket_state(project: Path, ticket: str, action: str = "classify", sandbox: bool = True) -> str:
    """The record state (``_state``) of one ticket at *action*."""
    for record in store.records(project, action, sandbox=sandbox):
        if record["content"]["source"]["id"] == ticket:
            return record["_state"]
    raise KeyError(ticket)


def calls_per_action(project: Path, sandbox: bool = True) -> dict[str, int]:
    """``{action: calls that returned an answer}`` from ``agac usage --json``."""
    return {name: row["calls"] for name, row in store.usage(project, sandbox=sandbox)["actions"].items()}


def excerpt(result, *words: str, follow: int = 0) -> None:
    """Print the command, the lines of its standard output that hold one of *words* (and the
    *follow* lines after each, for a message agac wrapped), and its exit code."""
    lines = result.out.splitlines()
    print(f"$ {result.command}")
    shown: set[int] = set()
    for i, line in enumerate(lines):
        if any(word in line for word in words):
            shown.update(range(i, min(i + 1 + follow, len(lines))))
    for i in sorted(shown):
        print(lines[i])
    print(f"[exit code {result.code}]")


_QUARANTINED = re.compile(r"│ (\w+)\s*│ ([0-9a-f-]{36}) │ (\w+)\s*│ (\S+)\s*│")


def quarantine_reasons(result) -> dict[str, str]:
    """``{record id: reason}`` from the table of ``agac dispositions --quarantined``."""
    return {guid: reason for _, guid, _, reason in _QUARANTINED.findall(result.out)}
