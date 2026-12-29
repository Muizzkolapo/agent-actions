"""The rows of an action are in the order of its input, however the run settled them.

The records that a guard skipped came first online and last in a batch, and the answers from
before a kill came last. A FILE tool that keeps the first of several records then kept
another one.
"""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = """\
name: w
description: x
version: "1.0.0"
defaults: {{model_vendor: agac-provider, model_name: mock, run_mode: {run_mode}}}
actions:
  - name: label
    intent: "Label the long ones"
    prompt: "Label {{{{ source.name }}}}"
    schema: {{label: string}}
    guard: {{condition: "source.size > 1", on_false: skip}}
    context_scope: {{observe: [source.name]}}
  - name: gather
    dependencies: [label]
    kind: tool
    impl: gather
    granularity: file
    intent: "The names, as they come"
    schema: {{names: string}}
    context_scope: {{observe: ["label.label?", source.name]}}
"""
TOOL = """\
from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity


@udf_tool(granularity=Granularity.FILE)
def gather(records):
    names = " ".join(record["name"] for record in records)
    return FileUDFResult(outputs=[{"source_index": None, "data": {"names": names}}])
"""


def _project(root: Path, run_mode: str) -> None:
    flow = root / "agent_workflow/w"
    for folder in (flow / "agent_config", flow / "agent_io/staging", root / "tools"):
        folder.mkdir(parents=True)
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: mock}\nschema_path: schema\ntool_path: [tools]\n"
    )
    (root / "tools/gather.py").write_text(TOOL)
    (flow / "agent_config/w.yml").write_text(WORKFLOW.format(run_mode=run_mode))


def _gathered(root: Path, names: str) -> list[str]:
    """What the FILE tool read after a run over *names*, whose sizes are 2, 1, 3, 0, 2."""
    sizes = dict(zip("abcdef", (2, 1, 3, 0, 2, 2), strict=True))
    staged = root / "agent_workflow/w/agent_io/staging/rows.json"
    staged.write_text(json.dumps([{"name": name, "size": sizes[name]} for name in names]))
    ran = run_agac(root, "run", "-w", "w", "--sandbox", "--wait")
    assert ran.returncode == 0, ran.stdout + ran.stderr
    read = run_agac(root, "records", "-w", "w", "--sandbox", "-A", "gather")
    return [r["content"]["gather"]["names"] for r in json.loads(read.stdout)]


@pytest.mark.parametrize("run_mode", ["online", "batch"])
def test_a_skipped_record_keeps_its_place(tmp_path: Path, run_mode: str):
    _project(tmp_path, run_mode)

    assert _gathered(tmp_path, "abcde") == ["a b c d e"]


@pytest.mark.parametrize("run_mode", ["online", "batch"])
def test_a_later_run_follows_the_order_of_the_staged_file(tmp_path: Path, run_mode: str):
    """A batch put the answers of the new records first, and did not see a moved record."""
    _project(tmp_path, run_mode)

    assert _gathered(tmp_path, "abc") == ["a b c"]
    assert _gathered(tmp_path, "cab") == ["c a b"]
    assert _gathered(tmp_path, "cabef") == ["c a b e f"]
