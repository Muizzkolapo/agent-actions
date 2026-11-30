"""A tool action's `args:` reach its function as keyword arguments, at both granularities.

A tool received only its upstream records, so a setting such as an output folder had to be
written into the Python code, read from the environment or injected as record data by an
extra action. Each run is an ``agac run``; each tool writes what it was called with to a file
beside the project, which the test reads.
"""

import json
import shutil
from pathlib import Path

import pytest

from agent_actions.config.schema import ActionConfig
from tests._support.agac_cli import run_agac

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "tool_args"

CONFIG = """name: tool_args
description: "tools that take settings from the workflow"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: stamp
    kind: tool
    impl: args_stamp
    intent: "Stamp each page"
{stamp_args}    schema: {{ o: string }}
    context_scope: {{ observe: [source.page_id] }}
  - name: collect
    kind: tool
    impl: args_collect
    granularity: File
    dependencies: [stamp]
    intent: "Label the file"
    args: {{ label: batch-7 }}
    schema: {{ o: string, label: string }}
    context_scope: {{ observe: [stamp.o] }}
"""

TOOLS = """import json
from pathlib import Path
from typing import Any

from agent_actions import udf_tool
from agent_actions.config.types import Granularity

SEEN = Path(__file__).resolve().parents[2] / "seen.jsonl"


def _saw(tool: str, **kwargs: Any) -> None:
    with SEEN.open("a") as handle:
        handle.write(json.dumps({"tool": tool, **kwargs}) + "\\n")


@udf_tool()
def args_stamp(data: dict[str, Any], prefix: str, times: int = 1) -> dict[str, Any]:
    _saw("args_stamp", prefix=prefix, times=times)
    return {"o": prefix * times + data["source"]["page_id"]}


@udf_tool(granularity=Granularity.FILE)
def args_collect(data: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    _saw("args_collect", label=label)
    return [{"o": row["stamp"]["o"], "label": label} for row in data]
"""


def _project(tmp_path, stamp_args):
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    directory = root / "agent_workflow" / WORKFLOW
    (directory / "agent_config").mkdir(parents=True)
    (directory / "agent_io" / "staging").mkdir(parents=True)
    (directory / "agent_config" / f"{WORKFLOW}.yml").write_text(
        CONFIG.format(stamp_args=stamp_args)
    )
    (directory / "agent_io" / "staging" / "pages.json").write_text(
        json.dumps(
            [{"page_id": "p0", "page_content": "a"}, {"page_id": "p1", "page_content": "b"}]
        )
    )
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "tools" / WORKFLOW / "tools.py").write_text(TOOLS)
    return root


def _run(root):
    result = run_agac(root, "run", "-a", WORKFLOW, "--fresh")
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def _seen(root):
    path = root / "seen.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.fixture(autouse=True)
def _no_record_limit(monkeypatch):
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)


def test_a_record_tool_and_a_file_tool_receive_their_args(tmp_path):
    root = _project(tmp_path, "    args: { prefix: 'P-', times: 2 }\n")

    code, output = _run(root)

    assert code == 0, output
    seen = _seen(root)
    assert [s for s in seen if s["tool"] == "args_stamp"] == [
        {"tool": "args_stamp", "prefix": "P-", "times": 2}
    ] * 2
    assert [s for s in seen if s["tool"] == "args_collect"] == [
        {"tool": "args_collect", "label": "batch-7"}
    ]


def test_an_arg_the_tool_does_not_take_is_refused_before_the_run(tmp_path):
    root = _project(tmp_path, "    args: { prefix: 'P-', colour: red }\n")

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp': args names 'colour', which tool 'args_stamp' does not take" in output
    assert "It takes: prefix, times" in output
    assert _seen(root) == []


def test_a_required_parameter_the_args_leave_out_is_refused_before_the_run(tmp_path):
    root = _project(tmp_path, "")

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp': tool 'args_stamp' needs 'prefix', which its args do not give" in output
    assert _seen(root) == []


def test_args_on_an_action_that_is_not_a_tool_is_refused_at_load():
    with pytest.raises(ValueError, match="Action 'write' sets 'args', which only a tool action"):
        ActionConfig.model_validate(
            {"name": "write", "intent": "Write", "prompt": "Say hi", "args": {"x": 1}}
        )
