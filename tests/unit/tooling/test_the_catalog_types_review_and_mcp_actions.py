"""The dashboard catalog gives each action the kind it runs as.

A `kind: hitl` action waits for a person, so the catalog must not call it an LLM action; a
`kind: mcp` action runs as a built-in tool. Both used to fall through to the LLM default.
"""

import pytest
import yaml

from agent_actions.tooling.docs.generator import _count_workflow
from agent_actions.tooling.docs.parser import WorkflowParser


def _parse(tmp_path, actions, defaults=None):
    path = tmp_path / "desk.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": "desk",
                "description": "Kinds of actions",
                "defaults": defaults or {"model_vendor": "openai", "model_name": "small-model"},
                "actions": actions,
            }
        )
    )
    return WorkflowParser.parse_workflow(str(path))["actions"]


def test_each_kind_of_action_gets_its_own_type(tmp_path):
    actions = _parse(
        tmp_path,
        [
            {"name": "write", "intent": "Write", "prompt": "Write it"},
            {"name": "count", "intent": "Count", "kind": "tool", "impl": "count_words"},
            {"name": "approve", "intent": "Approve", "kind": "hitl"},
            {
                "name": "look_up",
                "intent": "Look up",
                "kind": "mcp",
                "server": "plans",
                "tool": "find",
            },
        ],
    )

    assert actions["write"]["type"] == "llm"
    assert actions["count"]["type"] == "tool"
    assert actions["approve"]["type"] == "hitl"
    assert actions["approve"]["provider"] == "human"
    assert "model" not in actions["approve"]
    assert actions["look_up"]["type"] == "tool"
    assert actions["look_up"]["implementation"] == "agac.mcp"


@pytest.mark.parametrize(
    ("action", "defaults", "kind"),
    [
        ({"model_vendor": "hitl"}, None, "hitl"),
        ({"kind": "HITL"}, None, "hitl"),
        ({}, {"kind": "hitl"}, "hitl"),
        ({"model_vendor": "tool", "impl": "count_words"}, None, "tool"),
        ({"impl": "count_words"}, {"kind": "tool"}, "tool"),
        ({"kind": "Mcp", "server": "plans", "tool": "find"}, None, "tool"),
    ],
)
def test_the_type_follows_every_spelling_the_runtime_routes_by(tmp_path, action, defaults, kind):
    """Case-blind, inherited from defaults, or named by model_vendor, as the runtime reads it."""
    actions = _parse(tmp_path, [{"name": "step", "intent": "Do it", **action}], defaults)

    assert actions["step"]["type"] == kind


def test_the_stats_count_review_actions_apart_from_llm_and_tool_actions():
    keys = ("total_workflows", "total_actions", "llm_actions", "tool_actions", "hitl_actions")
    stats = dict.fromkeys(keys, 0)
    _count_workflow(
        stats,
        {"write": {"type": "llm"}, "count": {"type": "tool"}, "approve": {"type": "hitl"}},
    )

    assert (stats["llm_actions"], stats["tool_actions"], stats["hitl_actions"]) == (1, 1, 1)
    assert stats["total_actions"] == 3
