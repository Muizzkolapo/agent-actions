"""A `failure_limit:` stops the run after an action whose share of bad records is too high.

The sandbox fails 3 of the 10 records of `extract`. With `max_share: 0.2` the run stops
after `extract`, exits 1, names the action and the share, and `classify` gets no call.
A later run stops again until the limit or the records change. With `max_share: 0.5` the
same scenario runs to the end.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "limited"
ROWS = [{"page_id": f"p{n}", "text": f"page {n}"} for n in range(1, 11)]
FAILING = ("p1", "p2", "p3")
ENV = {"OPENAI_API_KEY": ""}

CONFIG = """name: limited
description: "Classify what extract answered"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: {run_mode}
  model_vendor: openai
  model_name: gpt-4o-mini
  api_key: OPENAI_API_KEY
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
  failure_limit: {{ max_share: {max_share}, min_records: 5 }}
actions:
  - name: extract
    intent: "Extract"
    schema: extract_output
    prompt: $limited.Extract
    context_scope: {{ observe: [source.page_id, source.text] }}
  - name: classify
    intent: "Classify"
    dependencies: [extract]
    schema: classify_output
    prompt: $limited.Classify
    context_scope: {{ observe: [extract.code] }}
"""

PROMPTS = """# limited - prompt store

{prompt Extract}
Extract a code from this text.
{{ source.text }}
{end_prompt}

{prompt Classify}
Label this code.
{{ extract.code }}
{end_prompt}
"""

SCHEMAS = {
    "extract_output": "name: extract_output\nfields:\n  - id: code\n    type: string\n",
    "classify_output": "name: classify_output\nfields:\n  - id: label\n    type: string\n",
}


def _scenario(fault: str) -> str:
    return "records:\n" + "".join(
        f"  - match: {{source.page_id: {page}}}\n    actions:\n      extract: {fault}\n"
        for page in FAILING
    )


SCENARIO = _scenario("{error: refusal}")
# The second attempt of each record passes: the attempt `agac retry` makes.
HEALS_ON_RETRY = _scenario("{errors: {rate: 1.0, kinds: [refusal], heal_on_attempt: 2}}")


def _project(
    base: Path, max_share: float, run_mode: str = "online", scenario: str = SCENARIO
) -> Path:
    root = base / "project"
    workflow_dir = root / "agent_workflow" / WORKFLOW
    (workflow_dir / "agent_config").mkdir(parents=True)
    (workflow_dir / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: gpt-4o-mini}\nschema_path: schema\n"
    )
    _configure(root, max_share, run_mode)
    (workflow_dir / "agent_io" / "staging" / "pages.json").write_text(json.dumps(ROWS))
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(PROMPTS)
    for name, text in SCHEMAS.items():
        (root / "schema" / WORKFLOW / f"{name}.yml").write_text(text)
    (root / "sandbox.yml").write_text(scenario)
    return root


def _configure(root: Path, max_share: float, run_mode: str = "online") -> None:
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(CONFIG.format(max_share=max_share, run_mode=run_mode))


def _run(root: Path, *args: str):
    return run_agac(root, "run", "-w", WORKFLOW, "--sandbox", *args, env=ENV)


def _said(result) -> str:
    return " ".join((result.stdout + result.stderr).split())


def _counts(root: Path) -> dict[str, dict]:
    shown = run_agac(root, "dispositions", "-w", WORKFLOW, "--sandbox", "--json", env=ENV)
    assert shown.returncode == 0, _said(shown)
    return {entry["name"]: entry for entry in json.loads(shown.stdout)["actions"]}


def _statuses(root: Path) -> dict[str, str]:
    shown = run_agac(root, "status", "-w", WORKFLOW, "--sandbox", "--json", env=ENV)
    assert shown.returncode == 0, _said(shown)
    return {entry["name"]: entry["status"] for entry in json.loads(shown.stdout)["actions"]}


STOP = (
    "Run stopped by the failure limit of 'extract': 3 of its 10 checked records are "
    "failed or exhausted (30.0%), above max_share 0.2 (20.0%)."
)


MODES = {
    "online": ("online", ()),
    # The batch results are collected in a later pass: the check runs then.
    "batch": ("batch", ("--wait",)),
    # The actions of a step run at once and are checked when the step ends.
    "parallel": ("online", ("--execution-mode", "parallel")),
}


@pytest.mark.parametrize(("run_mode", "flags"), MODES.values(), ids=list(MODES))
def test_a_share_above_the_limit_stops_the_run_before_the_next_action(tmp_path, run_mode, flags):
    root = _project(tmp_path, 0.2, run_mode)

    result = _run(root, *flags)

    assert result.returncode == 1, _said(result)
    assert STOP in _said(result)
    counts = _counts(root)
    assert counts["extract"]["counts"]["failed"] == 3
    assert counts["extract"]["counts"]["success"] == 7
    assert counts["classify"]["total"] == 0
    assert _statuses(root)["classify"] == "pending"


def test_a_later_run_stops_again_until_the_limit_changes(tmp_path):
    root = _project(tmp_path, 0.2)
    assert _run(root).returncode == 1

    again = _run(root)

    assert again.returncode == 1, _said(again)
    assert STOP in _said(again)
    assert _counts(root)["classify"]["total"] == 0

    _configure(root, 0.5)
    resumed = _run(root)

    assert resumed.returncode == 3, _said(resumed)
    assert _counts(root)["classify"]["counts"]["success"] == 7


def test_a_retry_that_leaves_the_share_above_the_limit_stops_too(tmp_path):
    root = _project(tmp_path, 0.2)
    assert _run(root).returncode == 1

    retried = run_agac(root, "retry", "-w", WORKFLOW, "--sandbox", env=ENV)

    assert retried.returncode == 1, _said(retried)
    assert STOP in _said(retried)
    assert _counts(root)["classify"]["total"] == 0


def test_a_retry_that_repairs_the_records_runs_the_next_action_on_every_record(tmp_path):
    root = _project(tmp_path, 0.2, scenario=HEALS_ON_RETRY)
    assert _run(root).returncode == 1

    retried = run_agac(root, "retry", "-w", WORKFLOW, "--sandbox", env=ENV)

    assert retried.returncode == 0, _said(retried)
    assert "resumes it in full" in _said(retried)
    counts = _counts(root)
    assert counts["extract"]["counts"]["success"] == 10
    # Not only the 3 records the retry repaired: classify had answered none.
    assert counts["classify"]["counts"]["success"] == 10


def test_a_share_within_the_limit_runs_to_the_end(tmp_path):
    root = _project(tmp_path, 0.5)

    result = _run(root)

    # The run ends as it would with no limit: finished, with failed records.
    assert result.returncode == 3, _said(result)
    assert "failure limit" not in _said(result)
    assert _counts(root)["classify"]["counts"]["success"] == 7
