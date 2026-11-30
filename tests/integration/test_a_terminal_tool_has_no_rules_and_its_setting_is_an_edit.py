"""A terminal action stores no output of its own, so no output rule applies to it, and
turning `terminal` on or off changes what it stores, so it is an edit.

The project and tools are those of ``test_a_terminal_tool_is_a_sink``.
"""

import json

from agent_actions.workflow.executor import _compute_output_settings_hash
from tests._support.agac_cli import run_agac
from tests.integration.test_a_terminal_tool_is_a_sink import (
    FILE_EXPORT,
    TAG,
    WORKFLOW,
    _no_record_limit,  # noqa: F401
    _project,
    _run,
)

RULE = "    expect: { expectations: [{ id: t_set, type: not_null, field: t }] }\n"


def _config(root):
    return root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"


def test_an_expect_block_on_a_terminal_action_is_refused_at_load(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT + RULE)

    code, output = _run(root)

    assert code != 0
    assert "Action 'export' is terminal, so it stores no output: remove its 'expect'" in output


def test_a_workflow_wide_rule_does_not_reach_a_terminal_action(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT)
    _config(root).write_text(
        _config(root)
        .read_text()
        .replace("defaults:\n", "defaults:\n" + RULE.replace("    expect", "  expect"))
    )

    result = run_agac(root, "expect", "list", "-w", WORKFLOW, "--json")

    assert result.returncode == 0, result.stdout + result.stderr
    listed = {entry["action"]: entry for entry in json.loads(result.stdout)["actions"]}
    assert "tag" in listed
    assert "export" not in listed


def test_turning_terminal_on_or_off_is_an_edit():
    tool = {"kind": "tool", "granularity": "file", "on_empty": "warn", "expect": None}

    assert _compute_output_settings_hash(
        {**tool, "terminal": True}
    ) != _compute_output_settings_hash(tool)
    assert _compute_output_settings_hash(
        {**tool, "terminal": False}
    ) == _compute_output_settings_hash(tool)


def test_terminal_false_on_an_action_that_is_not_a_tool_is_allowed(tmp_path):
    llm = """  - name: write
    model_vendor: agac-provider
    model_name: mock
    prompt: Say hi
    terminal: false
    intent: "Write"
    schema: { o: string }
    context_scope: { observe: [source.page_id] }
"""
    root = _project(tmp_path, llm)

    code, output = _run(root)

    assert "sets 'terminal'" not in output
    assert code == 0, output
