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


CHAIN_CONFIG = """name: limited
description: "Tag, then extract, then classify"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: openai
  model_name: gpt-4o-mini
  api_key: OPENAI_API_KEY
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
  failure_limit: {{ max_share: 0.2, min_records: 5 }}
actions:
  - name: tag
    intent: "Tag"
    schema: tag_output
    prompt: $limited.Tag
    context_scope: {{ observe: [source.page_id, source.text] }}
  - name: extract
    intent: "Extract"
    dependencies: [tag]
    schema: extract_output
    prompt: $limited.Extract
    context_scope: {{ observe: [source.page_id, tag.tag] }}
  - name: classify
    intent: "Classify"
    dependencies: [extract]
    schema: classify_output
    prompt: $limited.Classify
    context_scope: {{ observe: [extract.code] }}
"""

CHAIN_PROMPTS = PROMPTS.replace(
    "{prompt Extract}\nExtract a code from this text.\n{{ source.text }}",
    "{prompt Tag}\nTag this text.\n{{ source.text }}\n{end_prompt}\n\n"
    "{prompt Extract}\nExtract a code from this tag.\n{{ tag.tag }}",
)


def _chain_scenario(fault: str) -> str:
    """`tag` fails p10 (1 of 10, within the limit); `extract` fails p1-p3 (3 of 9, above it)."""
    faults = [("p10", "tag"), *((page, "extract") for page in FAILING)]
    return "records:\n" + "".join(
        f"  - match: {{source.page_id: {page}}}\n    actions:\n      {action}: {fault}\n"
        for page, action in faults
    )


def _chain_project(base: Path, scenario: str) -> Path:
    root = _project(base, 0.2, scenario=scenario)
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(CHAIN_CONFIG.format())
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(CHAIN_PROMPTS)
    (root / "schema" / WORKFLOW / "tag_output.yml").write_text(
        "name: tag_output\nfields:\n  - id: tag\n    type: string\n"
    )
    return root


CHAIN_STOP = (
    "Run stopped by the failure limit of 'extract': 3 of its 9 checked records are "
    "failed or exhausted (33.3%), above max_share 0.2 (20.0%)."
)


def test_a_stop_below_an_earlier_failure_names_a_retry_that_runs(tmp_path):
    # `tag` fails first in the order but is within its limit; the retry the stop
    # names must not be refused for the `classify` the stop left pending.
    root = _chain_project(tmp_path, _chain_scenario("{error: refusal}"))
    stopped = _run(root)
    assert stopped.returncode == 1, _said(stopped)
    assert CHAIN_STOP in _said(stopped)
    assert f"agac retry -w {WORKFLOW} --from extract --sandbox" in _said(stopped)

    retried = run_agac(root, "retry", "-w", WORKFLOW, "--sandbox", env=ENV)

    assert "Run the workflow first" not in _said(retried), _said(retried)
    assert retried.returncode == 1, _said(retried)
    assert "extract is above its failure_limit, so this retry resumes tag in full" in _said(
        retried
    )
    assert "failure limit of 'extract'" in _said(retried)


def test_the_retry_a_stop_names_repairs_the_breached_action(tmp_path):
    heals = "{errors: {rate: 1.0, kinds: [refusal], heal_on_attempt: 2}}"
    root = _chain_project(tmp_path, _chain_scenario(heals))
    assert _run(root).returncode == 1

    retried = run_agac(root, "retry", "-w", WORKFLOW, "--from", "extract", "--sandbox", env=ENV)

    # `tag` still holds its own failed record, so the run ends with record failures.
    assert retried.returncode == 3, _said(retried)
    counts = _counts(root)
    assert counts["extract"]["counts"]["success"] == 9
    assert counts["classify"]["counts"]["success"] == 9

    plain = run_agac(root, "retry", "-w", WORKFLOW, "--sandbox", env=ENV)

    assert plain.returncode == 0, _said(plain)
    counts = _counts(root)
    assert counts["tag"]["counts"]["success"] == 10
    assert counts["classify"]["counts"]["success"] == 10


def test_a_filtered_rerun_of_an_action_above_its_limit_answers_no_other_record(tmp_path):
    root = _project(tmp_path, 0.2)
    assert _run(root).returncode == 1

    rerun = _run(root, "--rerun", "extract", "--where", 'source.page_id == "p5"')

    # Not widened to every record: classify holds no answer, so the rerun is refused
    # and names the retry that repairs extract.
    assert rerun.returncode == 1, _said(rerun)
    assert f"agac retry -w {WORKFLOW} --from extract --sandbox" in _said(rerun)
    counts = _counts(root)
    assert counts["extract"]["counts"]["failed"] == 3
    assert counts["classify"]["total"] == 0


RERUNS_BELOW = {
    "every_record": ("--rerun", "classify"),
    "filtered": ("--rerun", "classify", "--where", 'source.page_id == "p5"'),
}


@pytest.mark.parametrize("flags", RERUNS_BELOW.values(), ids=list(RERUNS_BELOW))
def test_a_rerun_below_an_action_above_its_limit_is_refused_before_it_clears(tmp_path, flags):
    root = _project(tmp_path, 0.5)
    assert _run(root).returncode == 3
    _configure(root, 0.2)

    rerun = _run(root, *flags)

    assert rerun.returncode == 1, _said(rerun)
    assert f"agac retry -w {WORKFLOW} --from extract --sandbox" in _said(rerun)
    assert "extract is above its failure_limit" in _said(rerun)
    assert _counts(root)["classify"]["counts"]["success"] == 7
    assert _statuses(root)["classify"] != "pending"


def test_a_lost_status_file_does_not_send_the_failed_requests_again(tmp_path):
    """Every file has its batch, so collecting it is all the next run does at the action."""
    root = _project(tmp_path, 1.0, "batch")
    assert _run(root).returncode == 4
    (root / "agent_workflow" / WORKFLOW / "agent_io/sandbox/.agent_status.json").unlink()

    collected = _run(root)

    said = _said(collected)
    assert "runs again to answer its changed input" not in said, said
    assert "was edited since it completed" not in said, said
    assert _statuses(root)["extract"] == "completed_with_failures"
