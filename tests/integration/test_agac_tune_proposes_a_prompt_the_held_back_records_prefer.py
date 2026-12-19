"""`agac tune` against a model that reads the prompt, through the real CLI.

The stub model labels a record `good` only when the prompt says the label must be good,
as a real model follows an instruction. The first run needs a repair for every record
(the repair carries the rule's hint). A tuning rewrites the prompt from those failures,
finds it better on the held-back records, and proposes it; `--accept` writes it into the
prompt block, and the next run answers every record at the first attempt.

A tuning answers its records in a copy of the store: the real store and status file do
not change, and the action that reads the tuned one is never called.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

WORKFLOW = "tune_probe"
RECORDS = 10
RULE = "label is exactly one of: good"
PROMPTS = """{prompt Label}
Label this page.
Page: {{ source.page_content }}
{end_prompt}

{prompt Reply}
Reply to the page labelled {{ classify.label }}.
{end_prompt}
"""
CONFIG = f"""name: {WORKFLOW}
description: "a labeller and a reader of its labels"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: lab
  retry: {{ enabled: true, max_attempts: 2, base_delay: 0.01 }}
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: classify
    intent: "Label each page"
    model_name: label-model
    schema: label
    prompt: ${WORKFLOW}.Label
    context_scope: {{ observe: [source.page_id, source.page_content] }}
    expect:
      repair: auto
      max_iterations: 2
      expectations:
        - id: known_label
          type: accepted_values
          field: label
          params: {{ values: [good] }}
          hint: "{RULE}."
  - name: reply
    intent: "Reply to each labelled page"
    model_name: reply-model
    dependencies: [classify]
    schema: reply
    prompt: ${WORKFLOW}.Reply
    context_scope: {{ observe: [classify.label] }}
"""


class _Model(FakeEndpoint):
    """Labels `good` only when told to; the `tuner` model adds the rule's hint to the template."""

    def answer(self, body: Any, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        model = str(body.get("model"))
        text = "\n".join(str(m.get("content") or "") for m in body.get("messages") or [])
        if model == "tuner":
            found = re.search(r"=== TEMPLATE ===\n(.*?)\n\n=== ", text, re.S)
            template = found.group(1) if found else ""
            content: dict[str, Any] = {"prompt": f"{template}\nThe {RULE}.", "changes": "added"}
        elif model == "reply-model":
            content = {"reply": "Thanks."}
        else:
            content = {"label": "good" if RULE in text else "bad"}
        return 200, {
            "id": "stub",
            "object": "chat.completion",
            "created": 0,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(content)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }

    def calls(self, model: str) -> int:
        return sum(
            1
            for r in self.requests
            if isinstance(r["body"], dict) and r["body"].get("model") == model
        )


@pytest.fixture
def model() -> Iterator[_Model]:
    with _Model() as endpoint:
        yield endpoint


@pytest.fixture
def project(tmp_path, model) -> Path:
    """A finished run in which every label needed a repair."""
    root = tmp_path / "project"
    (root / "prompt_store").mkdir(parents=True)
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(PROMPTS)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "schema" / WORKFLOW / "label.yml").write_text(
        "name: label\nfields:\n  - id: label\n    type: string\n"
    )
    (root / "schema" / WORKFLOW / "reply.yml").write_text(
        "name: reply\nfields:\n  - id: reply\n    type: string\n"
    )
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {}\nschema_path: schema\n"
        "endpoints:\n  lab:\n    url: ${LAB_URL}\n    auth: none\n"
    )
    workflow = root / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    pages = [{"page_id": f"P-{i}", "page_content": f"Page {i}."} for i in range(RECORDS)]
    (workflow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(pages))

    code, output = _agac(root, model, "run")
    assert code == 0, output
    assert model.calls("label-model") == 2 * RECORDS, output
    return root


def _agac(root: Path, model: FakeEndpoint, command: str, *args: str) -> tuple[int, str]:
    result = run_agac(root, command, "-w", WORKFLOW, *args, env={"LAB_URL": model.base_url})
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def _io(root: Path) -> Path:
    return root / "agent_workflow" / WORKFLOW / "agent_io"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tune(root: Path, model: FakeEndpoint, *args: str) -> tuple[int, str]:
    return _agac(
        root,
        model,
        "tune",
        "-A",
        "classify",
        "--sample",
        "2",
        "--holdout",
        "3",
        "--tuner-model",
        "tuner",
        "--record-key",
        "page_id",
        *args,
    )


def test_a_tuning_proposes_the_prompt_the_held_back_records_prefer(project, model):
    store = _io(project) / "store" / f"{WORKFLOW}.db"
    status = _io(project) / ".agent_status.json"
    before = (_digest(store), _digest(status))
    calls_before = len(model.requests)

    code, output = _tune(project, model)

    assert code == 0, output
    assert "round 0 (current prompt): sample score 0.000" in output
    assert "round 1: sample score 1.000" in output
    assert "held-back records: current 0.000, tuned 1.000 -> better" in output
    proposal = json.loads((_io(project) / "tune" / "classify" / "proposal.json").read_text())
    assert proposal["verdict"] == "better"
    assert proposal["tuned_prompt"].endswith(f"The {RULE}.")
    assert proposal["prompt_source"] == {"file": f"prompt_store/{WORKFLOW}.md", "block": "Label"}
    # Sample twice (current, round 1), held back twice; one tuner call.
    assert proposal["calls"] == {"main": 2 + 2 + 3 + 3, "tuner": 1, "total": 11}
    assert len(model.requests) - calls_before == 11
    assert model.calls("reply-model") == RECORDS, "the reader ran during the tuning"
    assert (_digest(store), _digest(status)) == before
    assert PROMPTS in (project / "prompt_store" / f"{WORKFLOW}.md").read_text()


def test_accept_writes_the_tuned_prompt_and_the_next_run_needs_no_repair(project, model):
    assert _tune(project, model)[0] == 0

    code, output = _agac(project, model, "tune", "-A", "classify", "--accept")

    assert code == 0, output
    assert "Wrote the tuned prompt into {prompt Label} in prompt_store/tune_probe.md." in output
    store = (project / "prompt_store" / f"{WORKFLOW}.md").read_text()
    assert f"Page: {{{{ source.page_content }}}}\nThe {RULE}.\n{{end_prompt}}" in store

    label_calls = model.calls("label-model")
    code, output = _agac(project, model, "run", "--rerun", "classify")
    assert code == 0, output
    assert model.calls("label-model") - label_calls == RECORDS

    code, output = _agac(project, model, "tune", "-A", "classify", "--accept")
    assert code == 1
    assert "changed since the tuning" in output


def test_a_dry_run_names_the_records_and_the_most_calls_and_calls_nothing(project, model):
    calls_before = len(model.requests)

    code, output = _tune(project, model, "--dry-run")

    assert code == 0, output
    assert (
        "classify: 10 answered record(s) in the last run, 10 with a failure or a repair." in output
    )
    assert (
        "At most 20 model calls: 8 on the sample, 6 on the held-back records, 6 by the tuner."
        in output
    )
    assert len(model.requests) == calls_before
    assert not (_io(project) / "tune").exists()


@pytest.mark.parametrize(
    ("action", "refusal"),
    [
        ("reply", "'reply' has no expect: rules"),
        (
            "nothing",
            "'nothing' is not an action of 'tune_probe'. Its LLM actions: classify, reply",
        ),
    ],
)
def test_an_action_that_cannot_be_tuned_is_refused_before_any_call(
    project, model, action, refusal
):
    calls_before = len(model.requests)

    code, output = _agac(project, model, "tune", "-A", action)

    assert code == 1
    assert refusal in output
    assert len(model.requests) == calls_before


def test_a_workflow_that_never_ran_is_refused(tmp_path, model, project):
    (_io(project) / "store" / f"{WORKFLOW}.db").unlink()

    code, output = _agac(project, model, "tune", "-A", "classify")

    assert code == 1
    assert "agac tune uses the records of the last run" in output
