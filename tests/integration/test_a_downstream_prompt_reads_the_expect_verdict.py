"""An action below a checked action reads its verdict: in a guard and in its prompt.

`write` checks its output with an `expect:` block and `repair: none`, so a failed record
keeps its output and a failed verdict. `fix` runs only for those records
(`write.expect.overall_pass == false`, `on_false: skip`), and its prompt gets the failed
rule ids and each outcome's detail from `write.expect`. `fix` has an `expect:` block of
its own, which does not stop it from observing the verdict of `write`. A record that
passed skips `fix` and still reaches the action below it, whose prompt picks the fixed
code or the first one, with `fix.code?` observed as optional. The run is a sandbox run:
a scenario breaks the rule on three named records, with the real check.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "verdict_reader"
ROWS = [{"page_id": f"p{n}", "text": f"text {n}"} for n in range(1, 9)]
ENV = {"OPENAI_API_KEY": ""}

CONFIG = """name: verdict_reader
description: "A fix that reads the verdict of the action it fixes"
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
  - name: write
    intent: "Write a code"
    schema: code_output
    prompt: $verdict_reader.Write
    context_scope: { observe: [source.text] }
    expect:
      repair: none
      expectations:
        - id: code_shape
          type: matches_regex
          field: code
          params: {pattern: "^[A-Z]{3}-[0-9]{2}$"}
  - name: fix
    dependencies: [write]
    intent: "Fix the code"
    schema: code_output
    prompt: $verdict_reader.Fix
    guard: { condition: 'write.expect.overall_pass == false', on_false: "skip" }
    context_scope: { observe: [write.code, write.expect] }
    expect:
      repair: none
      expectations:
        - id: fixed_code_is_set
          type: not_null
          field: code
  - name: publish
    dependencies: [fix]
    intent: "Publish the code"
    schema: code_output
    prompt: $verdict_reader.Publish
    context_scope: { observe: [write.code, "fix.code?"] }
"""

PROMPTS = """# verdict_reader - prompt store

{prompt Write}
Write a code for this text.
{{ source.text }}
{end_prompt}

{prompt Fix}
Fix the code {{ write.code }}.
FAILED RULES: {{ write.expect.failed | join(", ") }}
{% for outcome in write.expect.outcomes %}
OUTCOME {{ outcome.id }} passed={{ outcome.passed }} detail={{ outcome.detail }}
{% endfor %}
{end_prompt}

{prompt Publish}
{% if fix.code %}Publish the fixed code {{ fix.code }}.
{% else %}Publish the code {{ write.code }}.{% endif %}
{end_prompt}
"""

SCHEMA = "name: code_output\nfields:\n  - id: code\n    type: string\n"

BROKEN = ("p2", "p5", "p7")
# The rule breaks for the named records and for no other, whatever the seed is. A
# match reads the input of the action, and `write` observes `source.text` only.
SCENARIO = "records:\n" + "".join(
    f"  - match: {{source.text: text {page[1:]}}}\n"
    "    actions: {write: {break_rules: {rules: [matches_regex], rate: 1.0}}}\n"
    for page in BROKEN
)


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("verdict") / "project"
    workflow_dir = root / "agent_workflow" / WORKFLOW
    (workflow_dir / "agent_config").mkdir(parents=True)
    (workflow_dir / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "prompt_store").mkdir()
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: gpt-4o-mini}\nschema_path: schema\n"
    )
    (workflow_dir / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow_dir / "agent_io" / "staging" / "pages.json").write_text(json.dumps(ROWS))
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text(PROMPTS)
    (root / "schema" / WORKFLOW / "code_output.yml").write_text(SCHEMA)
    (root / "sandbox.yml").write_text(SCENARIO)
    result = run_agac(root, "run", "-w", WORKFLOW, "--sandbox", env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    return root


def _agac(root: Path, *args: str) -> str:
    shown = run_agac(root, *args, "-w", WORKFLOW, "--sandbox", env=ENV)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    return shown.stdout


def _contents(root: Path, action: str) -> dict[str, dict]:
    """What each page holds after *action*, by page id."""
    records = json.loads(_agac(root, "records", "-A", action))
    return {record["content"]["source"]["page_id"]: record["content"] for record in records}


def _failed_pages(root: Path) -> dict[str, dict]:
    written = _contents(root, "write")
    failed = {
        page: content["write"]
        for page, content in written.items()
        if not content["write"]["expect"]["overall_pass"]
    }
    assert set(failed) == set(BROKEN), "the scenario breaks the named records only"
    return failed


def test_the_fix_runs_only_for_the_records_whose_verdict_failed(project):
    failed = _failed_pages(project)

    fixed = {page for page, content in _contents(project, "fix").items() if content["fix"]}

    assert fixed == set(failed)


def test_the_fix_prompt_holds_the_failed_rule_and_its_detail(project):
    failed = _failed_pages(project)

    traces = _agac(project, "traces", "-A", "fix").split("=== fix record ")[1:]
    prompts = [trace.split("--- PROMPT ---")[1].split("--- CONTEXT ---")[0] for trace in traces]

    assert len(prompts) == len(failed)
    for page, write in failed.items():
        (outcome,) = write["expect"]["outcomes"]
        asked = f"Fix the code {write['code']}."
        prompt = next((text for text in prompts if asked in text), None)
        assert prompt is not None, f"no fix prompt of {page} holds {asked!r}: {prompts}"
        assert "FAILED RULES: code_shape\n" in prompt
        assert f"OUTCOME code_shape passed=False detail={outcome['detail']}\n" in prompt


def test_a_record_that_passed_skips_the_fix_and_still_reaches_the_action_below(project):
    failed = _failed_pages(project)

    published = _contents(project, "publish")

    assert set(published) == {row["page_id"] for row in ROWS}
    for page, content in published.items():
        assert content["publish"], page
        assert bool(content["fix"]) == (page in failed), page


def test_the_action_below_picks_the_fixed_code_or_the_first_one(project):
    failed = _failed_pages(project)
    published = _contents(project, "publish")

    traces = _agac(project, "traces", "-A", "publish").split("=== publish record ")[1:]
    prompts = [trace.split("--- PROMPT ---")[1].split("--- CONTEXT ---")[0] for trace in traces]

    assert len(prompts) == len(ROWS)
    for page, content in published.items():
        if page in failed:
            asked = f"Publish the fixed code {content['fix']['code']}."
        else:
            asked = f"Publish the code {content['write']['code']}."
        assert any(asked in prompt for prompt in prompts), f"{page}: no prompt holds {asked!r}"
