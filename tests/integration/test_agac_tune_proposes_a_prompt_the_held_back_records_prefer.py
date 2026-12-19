"""`agac tune` against a model that reads the prompt, through the real CLI.

The stub model labels a record `good` only when the prompt says the label must be good,
as a real model follows an instruction. The first run needs a repair for every record
(the repair carries the rule's hint). A tuning rewrites the prompt from those failures,
finds it better on the held-back records, and proposes it; `--accept` writes it into the
prompt block, and the next run answers every record at the first attempt.

A tuning answers its records in a copy of the store: the real store, status file, run
history and manifest do not change, the action that reads the tuned one is never called,
and the workflow's declared outputs are not written. A record whose call fails in a round
is scored as unanswered, not with the answer an earlier round stored.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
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
    return _build(tmp_path / "project", model, CONFIG)


def _build(root: Path, model: _Model, config: str, *run_args: str) -> Path:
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
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(config)
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    pages = [{"page_id": f"P-{i}", "page_content": f"Page {i}."} for i in range(RECORDS)]
    (workflow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(pages))

    code, output = _agac(root, model, "run", *run_args)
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


def _last_run_files(root: Path) -> list[Path]:
    """What the last run left that a tuning must not change."""
    return [
        _io(root) / "store" / f"{WORKFLOW}.db",
        _io(root) / ".agent_status.json",
        _io(root) / "logs" / ".manifest.json",
        root / "artefact" / "runs.json",
    ]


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
    before = [_digest(path) for path in _last_run_files(project)]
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
    assert [_digest(path) for path in _last_run_files(project)] == before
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
    before = [_digest(path) for path in _last_run_files(project)]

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
    assert [_digest(path) for path in _last_run_files(project)] == before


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


def _labels(db: Path) -> list[tuple[str, ...]]:
    with sqlite3.connect(db) as connection:
        return sorted(connection.execute("select label from labels").fetchall())


def test_a_tuning_writes_none_of_the_workflows_declared_outputs(project, model):
    (project / "agent_actions.yml").write_text(
        (project / "agent_actions.yml").read_text()
        + "connections:\n  results:\n    type: sqlite\n    path: results.db\n"
    )
    config = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(
        config.read_text()
        + "outputs:\n"
        + "  - { action: classify, connection: results, table: labels, mode: replace }\n"
        + "  - { action: reply, connection: results, table: replies, mode: replace }\n"
    )
    code, output = _agac(project, model, "export")
    assert code == 0, output
    db = project / "results.db"
    before = _digest(db)
    # The last run repaired every label; a tuning run answers without a repair.
    assert _labels(db) == [("good",)] * RECORDS

    code, output = _tune(project, model)

    assert code == 0, output
    assert "held-back records: current 0.000, tuned 1.000 -> better" in output
    assert _labels(db) == [("good",)] * RECORDS
    assert _digest(db) == before


def test_the_tuner_call_has_no_answer_limit_of_the_action(tmp_path, model):
    limited = CONFIG.replace(
        "    model_name: label-model\n", "    model_name: label-model\n    max_tokens: 40\n"
    )
    project = _build(tmp_path / "project", model, limited)

    code, output = _tune(project, model)

    assert code == 0, output
    tuner = [
        r["body"]
        for r in model.requests
        if isinstance(r["body"], dict) and r["body"].get("model") == "tuner"
    ]
    assert len(tuner) == 1
    assert tuner[0].get("max_tokens") is None
    assert tuner[0].get("max_completion_tokens") is None


CHECKS = """from agent_actions import expectation_check


@expectation_check("is_good")
def is_good(value, params):
    return value == "good", f"{value!r} is not good"
"""


def test_a_custom_rule_from_the_tools_folder_scores_with_u(tmp_path, model):
    custom = CONFIG.replace(
        "          type: accepted_values\n          field: label\n"
        "          params: {{ values: [good] }}\n".replace("{{", "{").replace("}}", "}"),
        "          type: is_good\n          field: label\n",
    )
    assert "is_good" in custom
    root = tmp_path / "project"
    (root / "tools" / "checks").mkdir(parents=True)
    (root / "tools" / "checks" / "checks.py").write_text(CHECKS)
    project = _build(root, model, custom, "-u", "tools")

    code, output = _tune(project, model, "-u", "tools")

    assert code == 0, output
    assert "round 0 (current prompt): sample score 0.000" in output
    assert "held-back records: current 0.000, tuned 1.000 -> better" in output


class _FailsLater(_Model):
    """P-7 needs a repair in the run, passes in round 0, and every later call for it fails."""

    def __init__(self) -> None:
        super().__init__()
        self.p7_calls = 0

    def answer(self, body: Any, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        text = "\n".join(str(m.get("content") or "") for m in body.get("messages") or [])
        if body.get("model") != "label-model" or "Page 8." in text:
            return super().answer(body, headers)
        if "Page 7." not in text:
            return self._label("good")
        self.p7_calls += 1
        if self.p7_calls > 3:
            return 500, {"error": {"message": "unavailable"}}
        return self._label("bad" if self.p7_calls == 1 else "good")

    def _label(self, label: str) -> tuple[int, dict[str, Any]]:
        status, reply = super().answer({"model": "x", "messages": []}, {})
        reply["choices"][0]["message"]["content"] = json.dumps({"label": label})
        return status, reply


def test_a_record_whose_call_fails_in_a_round_is_scored_unanswered(tmp_path, monkeypatch):
    monkeypatch.setattr(_Model, "calls", lambda self, model: 2 * RECORDS)
    with _FailsLater() as model:
        project = _build(tmp_path / "project", model, CONFIG)

        code, output = _tune(project, model)

    assert code == 0, output
    assert "Sample: P-7, P-8" in output
    assert "round 0 (current prompt): sample score 0.500" in output
    proposal = json.loads((_io(project) / "tune" / "classify" / "proposal.json").read_text())
    failed_round = proposal["rounds"][1]
    assert failed_round["calls"] == {"main": 1}
    assert failed_round["clean_records"] == 1, "P-7 was scored with round 0's answer"
