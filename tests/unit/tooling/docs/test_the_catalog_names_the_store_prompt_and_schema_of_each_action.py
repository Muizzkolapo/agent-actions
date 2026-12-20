"""The docs catalog names the store prompt and the schema file of each action, as the
dashboard finds them: by the prompt's catalog key and the schema's name. The render a
workflow with a loop goes through resolves both, and a run saves that rendered file."""

import json
from pathlib import Path

import pytest

from agent_actions.prompt.render_workflow import render_pipeline_with_templates
from agent_actions.tooling.docs.generator import generate_docs

PROMPTS = """\
{prompt Facts}
Read {{ source.text }}.
{end_prompt}

{prompt Score}
Rate {{ facts.kind }}.
{end_prompt}

{prompt Write}
Write about {{ spec.kind }}.
{end_prompt}
"""

BRANCH = """\
branch: round_branch
description: Write, then check
inputs:
  spec: the facts
  prior: the previous check
outputs: [check]
actions:
  - name: write
    intent: Write
    prompt: $wf.Write
    schema: draft
    dependencies: [spec]
    context_scope: { observe: [spec.kind, prior.*] }
  - name: check
    kind: tool
    impl: check
    intent: Check
    schema: { passed: boolean }
    dependencies: [write]
    context_scope: { observe: [write.text] }
"""

LOOPED = """\
name: wf
description: d
defaults:
  model_vendor: openai
  model_name: gpt-4o-mini
actions:
  - name: facts
    intent: Facts
    prompt: $wf.Facts
    schema: facts
    context_scope: { observe: [source.text] }
  - name: score
    intent: Score
    prompt: $wf.Score
    schema: score
    dependencies: [facts]
    versions: { param: rater, range: [1, 2] }
    context_scope: { observe: [facts.kind] }
  - name: note
    intent: Note
    prompt: "Note {{ facts.kind }}."
    schema: { note: string }
    dependencies: [facts]
    context_scope: { observe: [facts.kind] }
  - loop: round
    include: round_branch
    max_iterations: 2
    inputs: { spec: facts }
    feedback: { prior: check }
    until: check.passed == true
    result: check
"""

PLAIN = """\
name: wf
description: d
defaults:
  model_vendor: openai
  model_name: gpt-4o-mini
actions:
  - name: facts
    intent: Facts
    prompt: $wf.Facts
    schema: facts
    context_scope: { observe: [source.text] }
"""


def _project(root: Path, workflow: str) -> Path:
    (root / "agent_actions.yml").write_text("schema_path: schema\n")
    (root / "prompt_store").mkdir()
    (root / "prompt_store" / "wf.md").write_text(PROMPTS)
    schemas = root / "schema" / "wf"
    schemas.mkdir(parents=True)
    for name, field in [("facts", "kind"), ("score", "urgency"), ("draft", "text")]:
        (schemas / f"{name}.yml").write_text(
            f"name: {name}\nfields:\n  - {{id: {field}, type: string, required: true}}\n"
        )
    (root / "branches").mkdir()
    (root / "branches" / "round_branch.yml").write_text(BRANCH)
    config = root / "agent_workflow" / "wf" / "agent_config"
    config.mkdir(parents=True)
    path = config / "wf.yml"
    path.write_text(workflow)
    return path


def _catalog(root: Path) -> dict:
    site = root / "site"
    assert generate_docs(str(root), site)
    return json.loads((site / "catalog.json").read_text())


def _as_a_run_saves_it(root: Path, workflow: Path) -> None:
    rendered = root / "artefact" / "rendered_workflows"
    rendered.mkdir(parents=True)
    (rendered / "wf.yml").write_text(
        render_pipeline_with_templates(workflow, root / "templates", project_root=root)
    )


@pytest.mark.parametrize("saved", [False, True], ids=["rendered-by-docs", "rendered-by-a-run"])
def test_a_looped_workflow_names_each_prompt_and_schema(tmp_path, saved):
    workflow = _project(tmp_path, LOOPED)
    if saved:
        _as_a_run_saves_it(tmp_path, workflow)

    catalog = _catalog(tmp_path)

    actions = catalog["workflows"]["wf"]["actions"]
    named = {
        name: (actions[name]["prompt"], actions[name]["schema"])
        for name in ["facts", "score_1", "score_2", "round_iter1__write", "round_iter2__write"]
    }
    assert named == {
        "facts": ("Facts", "facts"),
        "score_1": ("Score", "score"),
        "score_2": ("Score", "score"),
        "round_iter1__write": ("Write", "draft"),
        "round_iter2__write": ("Write", "draft"),
    }
    assert "kind" in actions["facts"]["outputs"]
    assert actions["note"]["prompt"] == "Note {{ facts.kind }}."
    used_by = {
        name: [use["action"] for use in prompt["used_by"]]
        for name, prompt in catalog["prompts"].items()
    }
    assert used_by == {
        "Facts": ["facts"],
        "Score": ["score_1", "score_2"],
        "Write": ["round_iter1__write", "round_iter2__write"],
    }


def test_a_workflow_with_no_loop_lists_the_action_that_uses_a_prompt(tmp_path):
    _project(tmp_path, PLAIN)

    catalog = _catalog(tmp_path)

    assert catalog["workflows"]["wf"]["actions"]["facts"]["prompt"] == "Facts"
    assert catalog["prompts"]["Facts"]["used_by"] == [{"workflow": "wf", "action": "facts"}]
