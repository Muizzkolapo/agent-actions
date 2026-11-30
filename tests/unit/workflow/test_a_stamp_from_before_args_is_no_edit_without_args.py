"""A completion stamp written before `args_hash` existed lacks it. Read as an edit, it would
name every completed action of every existing project as edited at the upgrade."""

from agent_actions.workflow.executor import _edits_since, config_in_force

TOOL = {"name": "a", "kind": "tool", "model_vendor": "tool", "model_name": "f", "impl": "f"}


def _stamp_from_before_args(config):
    stamp = config_in_force(config)
    del stamp["args_hash"]
    return stamp


def test_an_action_without_args_is_not_edited():
    assert _edits_since(_stamp_from_before_args(TOOL), TOOL) == []


def test_an_action_with_args_is_edited_by_its_tool_arguments():
    config = {**TOOL, "args": {"x": 1}}

    assert _edits_since(_stamp_from_before_args(config), config) == ["tool arguments"]
