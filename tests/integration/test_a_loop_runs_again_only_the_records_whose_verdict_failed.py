"""A loop whose `until:` reads an `expect` verdict runs again only the records that failed.

The branch is one action, `write`, with an `expect:` block and `repair: none`. A sandbox
scenario breaks its rule on three named records, in iteration 1 only. Iteration 2 runs those
records and no other, and the loop name holds one passing answer for every record.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "verdict_loop"
ROWS = [{"page_id": f"p{n}", "text": f"text {n}"} for n in range(1, 9)]
ENV = {"OPENAI_API_KEY": ""}

CONFIG = """name: verdict_loop
description: "Write a code again while its check fails"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: openai
  model_name: gpt-4o-mini
  api_key: OPENAI_API_KEY
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: page
    intent: "Read the page"
    schema: page_output
    prompt: $verdict_loop.Page
    context_scope: { observe: [source.text] }
  - loop: round
    include: code_round
    max_iterations: 3
    inputs: { page: page }
    feedback: { prior: write }
    until: write.expect.overall_pass == true
    result: write
  - name: publish
    dependencies: [round]
    intent: "Publish the code"
    schema: code_output
    prompt: $verdict_loop.Publish
    context_scope: { observe: [round.code] }
"""

BRANCH = """branch: code_round
description: Write a code and check its shape
inputs:
  page: the page of the record
  prior: the code of the previous iteration
outputs: [write]
actions:
  - name: write
    intent: Write a code
    prompt: $verdict_loop.Write
    schema: code_output
    dependencies: [page]
    context_scope: { observe: [page.topic, prior.code, prior.expect] }
    expect:
      repair: none
      expectations:
        - id: code_shape
          type: matches_regex
          field: code
          params: {pattern: "^[A-Z]{3}-[0-9]{2}$"}
"""

PROMPTS = """# verdict_loop - prompt store

{prompt Page}
Name the topic of this text.
{{ source.text }}
{end_prompt}

{prompt Write}
Write a code for {{ page.topic }}.
{% if prior %}The code before was {{ prior.code }}.
FAILED: {{ prior.expect.failed | join(", ") }}{% endif %}
{end_prompt}

{prompt Publish}
Publish the code {{ round.code }}.
{end_prompt}
"""

SCHEMAS = {
    "page_output": "name: page_output\nfields:\n  - id: topic\n    type: string\n",
    "code_output": "name: code_output\nfields:\n  - id: code\n    type: string\n",
}

BROKEN = ("p2", "p5", "p7")
# The rule breaks in iteration 1 for the named records and for no other, whatever the
# seed is. A match reads the input of the action: `page` reads `source.text`, and the
# scenario pins its `topic`, which `write` reads.
SCENARIO = (
    "records:\n"
    + "".join(
        f"  - match: {{source.text: {row['text']}}}\n"
        f"    actions: {{page: {{pin: {{topic: topic {row['page_id']}}}}}}}\n"
        for row in ROWS
    )
    + "".join(
        f"  - match: {{page.topic: topic {page}}}\n"
        "    actions: {round_iter1__write: {break_rules: {rules: [matches_regex], rate: 1.0}}}\n"
        for page in BROKEN
    )
)


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("verdict_loop") / "project"
    workflow_dir = root / "agent_workflow" / WORKFLOW
    (workflow_dir / "agent_config").mkdir(parents=True)
    (workflow_dir / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "branches").mkdir()
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: gpt-4o-mini}\nschema_path: schema\n"
    )
    (workflow_dir / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow_dir / "agent_io" / "staging" / "pages.json").write_text(json.dumps(ROWS))
    (root / "branches" / "code_round.yml").write_text(BRANCH)
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(PROMPTS)
    for name, text in SCHEMAS.items():
        (root / "schema" / WORKFLOW / f"{name}.yml").write_text(text)
    (root / "sandbox.yml").write_text(SCENARIO)
    result = run_agac(root, "run", "-w", WORKFLOW, "--sandbox", env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    (root / "run.out").write_text(result.stdout + result.stderr)
    return root


def _agac(root: Path, *args: str) -> str:
    shown = run_agac(root, *args, "-w", WORKFLOW, "--sandbox", env=ENV)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    return shown.stdout


def _answers(root: Path, action: str) -> dict[str, dict]:
    """What *action* answered for each page it ran, by page id."""
    records = json.loads(_agac(root, "records", "-A", action))
    return {
        record["content"]["source"]["page_id"]: record["content"][action]
        for record in records
        if record["content"].get(action)
    }


def _failed_in_iteration_1(root: Path) -> set[str]:
    first = _answers(root, "round_iter1__write")
    assert set(first) == {row["page_id"] for row in ROWS}
    failed = {page for page, answer in first.items() if not answer["expect"]["overall_pass"]}
    assert failed == set(BROKEN), "the scenario breaks the named records only"
    return failed


def test_iteration_2_runs_only_the_records_whose_verdict_failed(project):
    failed = _failed_in_iteration_1(project)

    assert set(_answers(project, "round_iter2__write")) == failed
    assert _answers(project, "round_iter3__write") == {}


def test_the_loop_name_holds_a_passing_answer_for_every_record(project):
    first = _answers(project, "round_iter1__write")
    second = _answers(project, "round_iter2__write")

    held = _answers(project, "round")

    assert set(held) == {row["page_id"] for row in ROWS}
    for page, answer in held.items():
        assert answer["code"] == (second.get(page) or first[page])["code"], page
        assert answer["expect"]["overall_pass"] is True, page
    assert set(_answers(project, "publish")) == set(held)


def test_inspect_shows_the_loop_with_its_condition(project):
    shown = " ".join(_agac(project, "inspect").split())

    assert "until write.expect.overall_pass == true" in shown


def test_the_prompt_of_iteration_2_reads_the_verdict_of_iteration_1(project):
    first = _answers(project, "round_iter1__write")
    failed = _failed_in_iteration_1(project)

    prompts = _agac(project, "traces", "-A", "round_iter2__write").split("--- PROMPT ---")[1:]

    assert len(prompts) == len(failed)
    for page in failed:
        said = f"The code before was {first[page]['code']}.\nFAILED: code_shape"
        assert any(said in prompt for prompt in prompts), page


def test_the_run_summary_counts_no_record_that_passed_in_a_later_iteration(project):
    said = " ".join((project / "run.out").read_text().split())

    assert "round_iter1__write" in said and "failed their checks" in said
    assert "records failed their checks" not in said
