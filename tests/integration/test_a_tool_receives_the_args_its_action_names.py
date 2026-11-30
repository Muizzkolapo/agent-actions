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
{stamp_head}    intent: "Stamp each page"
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
    for row in data:
        row["label"] = label
    return data


@udf_tool()
def args_stamp_any(data: dict[str, Any], prefix: str, **extra: Any) -> dict[str, Any]:
    _saw("args_stamp_any", prefix=prefix, **extra)
    return {"o": prefix + data["source"]["page_id"]}


@udf_tool()
def args_stamp_named(
    data: dict[str, Any], prefix: str, validate_output: str = "unset", input_data: str = "unset"
) -> dict[str, Any]:
    _saw("args_stamp_named", validate_output=validate_output, input_data=input_data)
    return {"o": prefix + data["source"]["page_id"]}
"""

TOOL_HEAD = "    kind: tool\n    impl: args_stamp\n"


def _project(tmp_path, stamp_args, stamp_head=TOOL_HEAD):
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    directory = root / "agent_workflow" / WORKFLOW
    (directory / "agent_config").mkdir(parents=True)
    (directory / "agent_io" / "staging").mkdir(parents=True)
    (directory / "agent_config" / f"{WORKFLOW}.yml").write_text(
        CONFIG.format(stamp_args=stamp_args, stamp_head=stamp_head)
    )
    (directory / "agent_io" / "staging" / "pages.json").write_text(
        json.dumps(
            [{"page_id": "p0", "page_content": "a"}, {"page_id": "p1", "page_content": "b"}]
        )
    )
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "tools" / WORKFLOW / "tools.py").write_text(TOOLS)
    return root


def _run(root, fresh=True):
    result = run_agac(root, "run", "-a", WORKFLOW, *(["--fresh"] if fresh else []))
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


def test_a_tool_with_kwargs_takes_any_name(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-', colour: red }\n",
        "    kind: tool\n    impl: args_stamp_any\n",
    )

    code, output = _run(root)

    assert code == 0, output
    assert [s for s in _seen(root) if s["tool"] == "args_stamp_any"] == [
        {"tool": "args_stamp_any", "prefix": "P-", "colour": "red"}
    ] * 2


def test_an_arg_named_like_a_parameter_of_the_runner_reaches_the_tool(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-', validate_output: kept, input_data: kept }\n",
        "    kind: tool\n    impl: args_stamp_named\n",
    )

    code, output = _run(root)

    assert code == 0, output
    assert [s for s in _seen(root) if s["tool"] == "args_stamp_named"] == [
        {"tool": "args_stamp_named", "validate_output": "kept", "input_data": "kept"}
    ] * 2


def test_an_arg_named_like_the_record_parameter_is_refused_before_the_run(tmp_path):
    root = _project(tmp_path, "    args: { prefix: 'P-', data: x }\n")

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp': args names 'data', which tool 'args_stamp' does not take" in output
    assert _seen(root) == []


def test_a_tool_named_by_model_vendor_takes_args(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-' }\n",
        "    model_vendor: tool\n    impl: args_stamp\n",
    )

    code, output = _run(root)

    assert code == 0, output
    assert [s for s in _seen(root) if s["tool"] == "args_stamp"] == [
        {"tool": "args_stamp", "prefix": "P-", "times": 1}
    ] * 2


def test_args_on_an_action_that_is_not_a_tool_is_refused_at_load(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-' }\n",
        "    model_vendor: agac-provider\n    model_name: mock\n    prompt: Say hi\n",
    )

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp' sets 'args', which only a tool action takes" in output
    assert _seen(root) == []


def test_a_change_to_args_is_an_edit_that_rerun_answers(tmp_path):
    root = _project(tmp_path, "    args: { prefix: 'P-' }\n")
    code, output = _run(root)
    assert code == 0, output
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(config.read_text().replace("prefix: 'P-'", "prefix: 'Q-'"))

    code, output = _run(root, fresh=False)

    assert code == 0, output
    assert "stamp was edited since it completed (tool arguments)" in output

    result = run_agac(root, "run", "-a", WORKFLOW, "--rerun", "stamp")

    assert result.returncode == 0, result.stdout + result.stderr
    assert [s["prefix"] for s in _seen(root) if s["tool"] == "args_stamp"] == ["P-"] * 2 + [
        "Q-"
    ] * 2
