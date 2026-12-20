"""The docs catalog names the store prompt and the schema file of each action, as the
dashboard finds them: by the prompt's catalog key and the schema's name. The render a
workflow with a loop goes through resolves both, and a run saves that rendered file, so
a name counts only where it agrees with what the render gives."""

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


SAVED = pytest.mark.parametrize(
    "saved", [False, True], ids=["rendered-by-docs", "rendered-by-a-run"]
)


@SAVED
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


def _unnamed_schema(root: Path, name: str, field: str) -> None:
    """A schema file with no ``name:`` key: only its file name names it."""
    (root / "schema" / "wf" / f"{name}.yml").write_text(
        f"fields:\n  - {{id: {field}, type: string, required: true}}\n"
    )


@SAVED
def test_each_version_names_the_schema_its_value_fills_in(tmp_path, monkeypatch, caplog, saved):
    monkeypatch.chdir(tmp_path)  # agac docs runs in the project
    workflow = _project(tmp_path, LOOPED.replace("schema: score\n", "schema: score_${rater}\n"))
    _unnamed_schema(tmp_path, "score_1", "urgency")
    _unnamed_schema(tmp_path, "score_2", "level")
    if saved:
        _as_a_run_saves_it(tmp_path, workflow)

    catalog = _catalog(tmp_path)

    actions = catalog["workflows"]["wf"]["actions"]
    assert (actions["score_1"]["schema"], actions["score_2"]["schema"]) == ("score_1", "score_2")
    assert "urgency" in actions["score_1"]["outputs"]
    assert "level" in actions["score_2"]["outputs"]
    assert catalog["schemas"]["score_1"]["used_by"] == [{"workflow": "wf", "action": "score_1"}]
    assert not [r for r in caplog.records if "score_${rater}" in r.getMessage()]


def test_each_version_of_a_workflow_with_no_loop_names_the_schema_its_value_fills_in(
    tmp_path, monkeypatch, caplog
):
    """A workflow with no include, loop, route or join is read without the render, so the
    catalog expands its versions itself. It named each version's schema `score_${rater}`."""
    monkeypatch.chdir(tmp_path)
    score = LOOPED[LOOPED.index("  - name: score\n") : LOOPED.index("  - name: note\n")]
    versioned = PLAIN + score
    _project(tmp_path, versioned.replace("schema: score\n", "schema: score_${rater}\n"))
    _unnamed_schema(tmp_path, "score_1", "urgency")
    _unnamed_schema(tmp_path, "score_2", "level")

    catalog = _catalog(tmp_path)

    actions = catalog["workflows"]["wf"]["actions"]
    assert (actions["score_1"]["schema"], actions["score_2"]["schema"]) == ("score_1", "score_2")
    assert "urgency" in actions["score_1"]["outputs"]
    assert "level" in actions["score_2"]["outputs"]
    assert catalog["schemas"]["score_2"]["used_by"] == [{"workflow": "wf", "action": "score_2"}]
    assert not [r for r in caplog.records if "score_${rater}" in r.getMessage()]


@SAVED
def test_a_schema_name_the_load_renders_names_that_schema(tmp_path, saved):
    written = "    schema_name: \"{{ 'score' }}\"\n    schema: facts\n"
    workflow = _project(tmp_path, LOOPED.replace("    schema: facts\n", written, 1))
    if saved:
        _as_a_run_saves_it(tmp_path, workflow)

    catalog = _catalog(tmp_path)

    facts = catalog["workflows"]["wf"]["actions"]["facts"]
    assert facts["schema"] == "score"
    assert "urgency" in facts["outputs"]


@SAVED
def test_a_prompt_whose_name_another_file_also_defines_keeps_its_text(tmp_path, saved):
    workflow = _project(tmp_path, LOOPED)
    (tmp_path / "prompt_store" / "zz.md").write_text(
        "{prompt Facts}\nList the facts of {{ source.text }}.\n{end_prompt}\n"
    )
    if saved:
        _as_a_run_saves_it(tmp_path, workflow)

    catalog = _catalog(tmp_path)

    # The scanner lists one prompt per name: here the one in zz.md.
    assert catalog["prompts"]["Facts"]["source_file_name"] == "zz.md"
    assert catalog["prompts"]["Facts"]["used_by"] == []
    assert catalog["workflows"]["wf"]["actions"]["facts"]["prompt"] == "Read {{ source.text }}."


def _edit_the_source(root: Path, workflow: Path) -> None:
    workflow.write_text(
        LOOPED.replace(
            "prompt: $wf.Facts\n    schema: facts", "prompt: $wf.Score\n    schema: score"
        )
    )


def _edit_the_prompt(root: Path, workflow: Path) -> None:
    store = root / "prompt_store" / "wf.md"
    store.write_text(store.read_text().replace("Read {{ source.text }}.", "Summarise the text."))


@pytest.mark.parametrize("edit", [_edit_the_source, _edit_the_prompt])
def test_a_rendered_file_older_than_its_source_keeps_what_the_run_used(tmp_path, edit):
    workflow = _project(tmp_path, LOOPED)
    _as_a_run_saves_it(tmp_path, workflow)
    edit(tmp_path, workflow)

    catalog = _catalog(tmp_path)

    actions = catalog["workflows"]["wf"]["actions"]
    facts = actions["facts"]
    assert (facts["prompt"], facts["schema"]) == ("Read {{ source.text }}.", "facts")
    assert "kind" in facts["outputs"]
    assert "urgency" not in facts["outputs"]
    assert catalog["prompts"]["Facts"]["used_by"] == []
    assert [use["action"] for use in catalog["prompts"]["Score"]["used_by"]] == [
        "score_1",
        "score_2",
    ]
    assert actions["round_iter1__write"]["prompt"] == "Write"


@pytest.mark.parametrize(
    ("workflow", "saved"),
    [(LOOPED, False), (LOOPED, True), (PLAIN, False)],
    ids=["rendered-by-docs", "rendered-by-a-run", "not-rendered"],
)
def test_a_reference_with_more_text_after_it_keeps_the_whole_prompt(tmp_path, workflow, saved):
    path = _project(tmp_path, workflow.replace("$wf.Facts\n", "$wf.Facts Answer in French.\n"))
    if saved:
        _as_a_run_saves_it(tmp_path, path)

    catalog = _catalog(tmp_path)

    assert catalog["workflows"]["wf"]["actions"]["facts"]["prompt"].endswith("Answer in French.")
    assert catalog["prompts"]["Facts"]["used_by"] == []
