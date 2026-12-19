"""Helpers of notebook 13: point the workflow at a local server, try vendor settings and
cache points, step through batch passes, and a tool that finds nothing for some records."""

from __future__ import annotations

import re
import time
from pathlib import Path

from course_helpers import running_example
from course_helpers.extra.nb10 import edit_workflow, timed  # noqa: F401
from course_helpers.shell import agac
from course_helpers.stub_model import schema_default
from course_helpers.workspace import write_files

MOCK_LINES = "  model_vendor: agac-provider   # the offline mock; a real vendor and model go here\n  model_name: mock\n"


def use_endpoint(project: Path, server, model: str = "small-model") -> None:
    """Declare *server* as the endpoint ``local`` and make it the workflow's vendor; print both changes."""
    config = project / "agent_actions.yml"
    config.write_text(config.read_text(encoding="utf-8") + server.endpoint_yaml(), encoding="utf-8")
    edit_workflow(project, MOCK_LINES, f"  model_vendor: local           # the endpoint named in agent_actions.yml\n"
                                       f"  model_name: {model}\n", show=False)
    print("agent_actions.yml, added:\n" + server.endpoint_yaml().replace(server.url, "http://127.0.0.1:<port>/v1"))
    print(f"triage.yml, defaults:\n  model_vendor: local\n  model_name: {model}")
    # A client that gives up on a slow answer closes the socket; keep that out of the notebook.
    server._server.handle_error = lambda request, address: None


VENDOR_CASES = {
    "anthropic, no api_key": "  model_vendor: anthropic\n  model_name: claude-example-model\n",
    "anthropic + base_url": "  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n"
                            "  base_url: http://localhost:8080/v1\n",
    "o3-mini + temperature 0.2": "  model_vendor: openai\n  api_key: OPENAI_API_KEY\n  model_name: o3-mini\n  temperature: 0.2\n",
    "vendor_params typo": "  model_vendor: openai\n  api_key: OPENAI_API_KEY\n  model_name: gpt-4o-mini\n"
                          "  vendor_params: {reasoning_effrot: low}\n",
    "anthropic, correct": "  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n",
}
_REASON = re.compile(r"(?:Problem: The action is missing required configuration: '\w+'"
                     r"|\[X\] StaticTypeError: .*?\.(?= [A-Z\[]|$))")


def vendor_cases(root: Path) -> list[list]:
    """For each settings block: what ``agac inspect`` says (real vendor) and what a sandbox run does."""
    rows = []
    for name, block in VENDOR_CASES.items():
        project = running_example.stage("first_action", root)
        edit_workflow(project, MOCK_LINES, block, show=False)
        real = agac("inspect", "-w", "triage", cwd=project, show=False)
        sandbox = agac("run", "-w", "triage", "--sandbox", cwd=project, show=False)
        found = real.find(_REASON.pattern)
        reason = found[0].replace("[X] StaticTypeError: ", "").replace("Problem: ", "") if found else "-"
        reason = reason.split("; valid keys")[0]
        rows.append([name, real.code, reason, sandbox.code])
    return rows


CACHE_CASES = {
    "mock vendor + tag": ("  model_vendor: agac-provider\n  model_name: mock\n", 1),
    "anthropic, caching off + tag": ("  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n", 1),
    "anthropic, caching on, no tag": ("  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n"
                                      "  enable_prompt_caching: true\n", 0),
    "anthropic, caching on + tag": ("  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n"
                                    "  enable_prompt_caching: true\n", 1),
    "anthropic, caching on + 4 tags": ("  model_vendor: anthropic\n  api_key: ANTHROPIC_API_KEY\n  model_name: claude-example-model\n"
                                       "  enable_prompt_caching: true\n", 4),
}
_CACHE = re.compile(r"(its prompt holds [^.]*\.|has enable_prompt_caching on, but its prompt reads record data \([^)]*\))")


def cache_cases(root: Path) -> list[list]:
    """For each case: the exit code of ``agac inspect`` and its message about caching."""
    rows = []
    for name, (block, tags) in CACHE_CASES.items():
        project = running_example.stage("first_action", root)
        edit_workflow(project, MOCK_LINES, block, show=False)
        prompts = project / "prompt_store/triage.md"
        tag_lines = "\n".join(["{% cache_point %}"] * tags)
        prompts.write_text(prompts.read_text().replace(
            "Read this support ticket and sort it.\n",
            "Read this support ticket and sort it.\n" + (tag_lines + "\n" if tags else "")), encoding="utf-8")
        result = agac("inspect", "-w", "triage", cwd=project, show=False)
        said = result.find(_CACHE.pattern)
        rows.append([name, tags, result.code, said[0] if said else "(no message about caching)"])
    return rows


_SENT = re.compile(r"submitted: (\d+) requests")
_WAIT = re.compile(r"(\d+) record\(s\) wait on (retry attempt \d+|judge batch \d+|repair round \d+)")
_GOT = re.compile(r"Batch reconciliation for (\S+): expected \d+ result\(s\), answered (\d+)")


def batch_passes(project: Path, limit: int = 8) -> list[list]:
    """Run ``agac run --sandbox`` until it stops pausing; one row per pass: what it collected,
    what it sent next, and its exit code."""
    rows = []
    for number in range(1, limit + 1):
        result = agac("run", "-w", "triage", "--sandbox", cwd=project, show=False)
        collected = "; ".join(f"{name}: {n} answers" for name, n in _GOT.findall(" ".join(result.text.split())))
        waits = _WAIT.findall(" ".join(result.text.split()))
        sent = _SENT.findall(result.text)
        if not collected and rows and "judge batch" in rows[-1][2]:
            collected = "the judge verdicts"
        if waits:
            nxt = "; ".join(f"{what} ({n} records)" for n, what in waits)
        elif sent:
            nxt = f"the first batch ({sent[0]} records)"
        else:
            nxt = "nothing: done"
        rows.append([number, collected or "-", nxt, result.code])
        if result.code != 4:
            break
    return rows


class SlowOnce:
    """Answers that fit the schema; the first request for one ticket takes *seconds*."""

    def __init__(self, subject: str, seconds: float) -> None:
        self.subject, self.seconds, self.slow_done = subject, seconds, False
        self.requests = 0

    def __call__(self, prompt_text: str, schema_properties: dict, model: str) -> dict:
        self.requests += 1
        if self.subject in prompt_text and not self.slow_done:
            self.slow_done = True
            time.sleep(self.seconds)
        return schema_default(schema_properties)


FIND_ACCOUNT = '''\
from agent_actions import udf_tool


@udf_tool
def find_account(data, *args):
    """The account of a paying customer; a free user has none."""
    if data["source"]["tier"] == "free":
        return []                      # nothing found: an empty answer
    return [{"account_id": "A-" + data["source"]["id"]}]
'''


def add_find_account(project: Path, on_empty: str) -> str:
    """Add the tool action find_account with this ``on_empty``; return the YAML of the action."""
    action = f"""
  - name: find_account
    kind: tool
    impl: find_account
    intent: "Find the customer's account"
    schema: account
    on_empty: {on_empty}
    context_scope:
      observe: [source.id, source.tier]
"""
    write_files(project, {"tools/triage/accounts.py": FIND_ACCOUNT,
                          "schema/triage/account.yml": "name: account\nfields:\n  - {id: account_id, type: string, required: true}\n"})
    workflow = project / "agent_workflow/triage/agent_config/triage.yml"
    workflow.write_text(workflow.read_text(encoding="utf-8") + action, encoding="utf-8")
    return action
