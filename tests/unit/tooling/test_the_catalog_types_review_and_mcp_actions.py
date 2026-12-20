"""The dashboard catalog gives each action the kind it runs as.

A `kind: hitl` action waits for a person, so the catalog must not call it an LLM action; a
`kind: mcp` action runs as a built-in tool. Both used to fall through to the LLM default.
"""

import yaml

from agent_actions.tooling.docs.generator import _count_workflow
from agent_actions.tooling.docs.parser import WorkflowParser


def _parse(tmp_path, actions):
    path = tmp_path / "desk.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": "desk",
                "description": "Kinds of actions",
                "defaults": {"model_vendor": "openai", "model_name": "small-model"},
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


def test_the_stats_count_review_actions_apart_from_llm_and_tool_actions():
    keys = ("total_workflows", "total_actions", "llm_actions", "tool_actions", "hitl_actions")
    stats = dict.fromkeys(keys, 0)
    _count_workflow(
        stats,
        {"write": {"type": "llm"}, "count": {"type": "tool"}, "approve": {"type": "hitl"}},
    )

    assert (stats["llm_actions"], stats["tool_actions"], stats["hitl_actions"]) == (1, 1, 1)
    assert stats["total_actions"] == 3
