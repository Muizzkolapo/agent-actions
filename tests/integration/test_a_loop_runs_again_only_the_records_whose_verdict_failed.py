"""A loop whose `until:` reads an `expect` verdict runs again only the records that failed.

The branch is one action, `write`, with an `expect:` block and `repair: none`. A sandbox
scenario breaks its rule on three named records in iteration 1, and on one of them in
every iteration. Each iteration runs the records that failed the one before and no
other, and the loop name holds one answer for every record: a passing one, but for the
record that never passes. The run summary counts that record only. Every claim holds in
both run modes. A second project shows the loop together with an `expect` repair.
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

FIXED = ("p2", "p5")
NEVER = "p7"
BROKEN = (*FIXED, NEVER)
PAGES = {row["page_id"] for row in ROWS}
BREAK = "{break_rules: {rules: [matches_regex], rate: 1.0}}"


def _scenario(broken: dict[str, tuple[int, ...]]) -> str:
    """Break the rule for each page in the iterations named, and for no other record.

    The decisions do not depend on the seed. A match reads the input of the action:
    `page` reads `source.text`, and the scenario pins its `topic`, which `write` reads.
    """
    pins = "".join(
        f"  - match: {{source.text: {row['text']}}}\n"
        f"    actions: {{page: {{pin: {{topic: topic {row['page_id']}}}}}}}\n"
        for row in ROWS
    )
    breaks = "".join(
        f"  - match: {{page.topic: topic {page}}}\n"
        f"    actions: {{{', '.join(f'round_iter{k}__write: {BREAK}' for k in iterations)}}}\n"
        for page, iterations in broken.items()
    )
    return "records:\n" + pins + breaks


SCENARIO = _scenario({**dict.fromkeys(FIXED, (1,)), NEVER: (1, 2, 3)})


def _make(root: Path, *, run_mode: str = "online", branch: str = BRANCH, scenario: str) -> Path:
    workflow_dir = root / "agent_workflow" / WORKFLOW
    (workflow_dir / "agent_config").mkdir(parents=True)
    (workflow_dir / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "branches").mkdir()
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: gpt-4o-mini}\nschema_path: schema\n"
    )
    config = CONFIG.replace("run_mode: online", f"run_mode: {run_mode}")
    (workflow_dir / "agent_config" / f"{WORKFLOW}.yml").write_text(config)
    (workflow_dir / "agent_io" / "staging" / "pages.json").write_text(json.dumps(ROWS))
    (root / "branches" / "code_round.yml").write_text(branch)
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(PROMPTS)
    for name, text in SCHEMAS.items():
        (root / "schema" / WORKFLOW / f"{name}.yml").write_text(text)
    (root / "sandbox.yml").write_text(scenario)
    return root


def _run_to_the_end(root: Path) -> str:
    """Run until no batch is out: a batch run pauses and asks to be run again."""
    for _ in range(20):
        result = run_agac(root, "run", "-w", WORKFLOW, "--sandbox", env=ENV)
        said = result.stdout + result.stderr
        if "run again" not in " ".join(said.split()).lower():
            assert result.returncode == 0, said
            return said
    raise AssertionError(f"the workflow never stopped asking to be run again: {said}")


@pytest.fixture(scope="module", params=["online", "batch"])
def project(tmp_path_factory, request) -> Path:
    root = tmp_path_factory.mktemp(f"verdict_loop_{request.param}") / "project"
    _make(root, run_mode=request.param, scenario=SCENARIO)
    (root / "run.out").write_text(_run_to_the_end(root))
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


def _failed(root: Path, action: str) -> set[str]:
    return {
        page
        for page, answer in _answers(root, action).items()
        if not answer["expect"]["overall_pass"]
    }


def test_each_iteration_runs_only_the_records_whose_verdict_failed(project):
    assert set(_answers(project, "round_iter1__write")) == PAGES
    assert _failed(project, "round_iter1__write") == set(BROKEN)

    assert set(_answers(project, "round_iter2__write")) == set(BROKEN)
    assert _failed(project, "round_iter2__write") == {NEVER}

    assert set(_answers(project, "round_iter3__write")) == {NEVER}


def test_the_loop_name_holds_the_last_answer_of_every_record(project):
    by_iteration = [_answers(project, f"round_iter{k}__write") for k in (3, 2, 1)]

    held = _answers(project, "round")

    assert set(held) == PAGES
    for page, answer in held.items():
        last = next(answers[page] for answers in by_iteration if page in answers)
        assert answer["code"] == last["code"], page
        assert answer["expect"]["overall_pass"] is (page != NEVER), page
    assert set(_answers(project, "publish")) == PAGES


def test_inspect_shows_the_loop_with_its_condition(project):
    shown = " ".join(_agac(project, "inspect").split())

    assert "until write.expect.overall_pass == true" in shown


def test_the_prompt_of_iteration_2_reads_the_verdict_of_iteration_1(project):
    first = _answers(project, "round_iter1__write")

    prompts = _agac(project, "traces", "-A", "round_iter2__write").split("--- PROMPT ---")[1:]

    assert len(prompts) == len(BROKEN)
    for page in BROKEN:
        said = f"The code before was {first[page]['code']}.\nFAILED: code_shape"
        assert any(said in prompt for prompt in prompts), page


def test_the_run_summary_counts_only_the_record_that_never_passed(project):
    """Three records failed in iteration 1, and one of them in every iteration."""
    said = " ".join((project / "run.out").read_text().split())

    assert "1 record failed its checks" in said
    assert "records failed their checks" not in said


REPAIRED = BRANCH.replace("repair: none", "repair: auto\n      max_iterations: 2")


def test_a_record_whose_repair_is_used_up_runs_the_next_iteration(tmp_path):
    """The repair makes the attempts of one iteration; the loop starts the next one."""
    assert REPAIRED != BRANCH
    root = _make(tmp_path / "project", branch=REPAIRED, scenario=_scenario({"p2": (1,)}))
    _run_to_the_end(root)

    assert _failed(root, "round_iter1__write") == {"p2"}
    attempts = _agac(root, "traces", "-A", "round_iter1__write", "--run", "all", "--count")
    assert int(attempts.strip()) == len(ROWS) + 1, "p2 was generated twice in iteration 1"
    assert set(_answers(root, "round_iter2__write")) == {"p2"}
    assert _failed(root, "round") == set()
