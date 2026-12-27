"""A removed reader, or a record that takes another branch, costs no other record its answer."""

import json
from pathlib import Path

from tests._support.agac_cli import run_agac

HEAD = 'name: w\ndescription: x\nversion: "1.0.0"\nactions:\n'
TOOLS = """\
import os

from agent_actions import udf_tool
from agent_actions.config.types import Granularity
from agent_actions.utils.udf_management.registry import FileUDFResult


def _log(size):
    with open("answered.txt", "a") as answered:
        answered.write(f"{size} ")
    return {"size": size}


@udf_tool()
def read(data):
    return {"size": data["source"]["size"]}


@udf_tool(granularity=Granularity.FILE)
def sort(data):
    sizes = [(row.get("read") or row)["size"] for row in data]
    return FileUDFResult(
        [{"source_index": i, "data": {"size": size}} for i, size in enumerate(sizes)]
    )


@udf_tool()
def label(data):
    return _log(data["sort"]["size"])


@udf_tool()
def extra(data):
    return {"size": data["sort"]["size"]}


@udf_tool()
def classify(data):
    moved = data["source"]["size"] == 9 and os.path.exists("moved")
    return {"case": "b" if moved else "a"}


@udf_tool()
def branch(data):
    return {"size": data["source"]["size"]}


@udf_tool()
def joined(data):
    return _log((data.get("on_a") or data.get("on_b"))["size"])
"""


def _tool(name: str, above: str, observe: str, impl: str = "", more: str = "") -> str:
    return (
        f"  - {{name: {name}, kind: tool, impl: {impl or name}, intent: x,"
        f" schema: {{size: number}}, dependencies: [{above}],"
        f" context_scope: {{observe: [{observe}]}}{more}}}\n"
    )


class _Project:
    def __init__(self, root: Path) -> None:
        self.root, self.flow = root, root / "agent_workflow/w"
        for folder in (self.flow / "agent_config", self.flow / "agent_io/staging", root / "tools"):
            folder.mkdir(parents=True)
        (root / "agent_actions.yml").write_text("schema_path: schema\ntool_path: [tools]\n")
        (root / "tools/t.py").write_text(TOOLS)

    def run(self, actions: str, files: dict[str, list[int]], *args: str) -> str:
        """Run, and return the sizes that the logging action answered."""
        answered = self.root / "answered.txt"
        answered.unlink(missing_ok=True)
        (self.flow / "agent_config/w.yml").write_text(HEAD + actions)
        for name, sizes in files.items():
            rows = json.dumps([{"size": size} for size in sizes])
            (self.flow / "agent_io/staging" / name).write_text(rows)
        ran = run_agac(self.root, "run", "-w", "w", *args)
        assert ran.returncode == 0, ran.stdout + ran.stderr
        return answered.read_text().strip() if answered.exists() else ""


def test_a_removed_reader_of_a_file_tool_leaves_the_answers_of_the_others(tmp_path):
    project = _Project(tmp_path)
    kept = _tool("read", "", "source.size") + _tool(
        "sort", "read", "read.size", more=", granularity: File"
    )
    kept += _tool("label", "sort", "sort.size")
    extra = _tool("extra", "sort", "sort.size")
    assert project.run(kept + extra, {"a.json": [1, 2]}) == "1 2"

    assert project.run(kept, {"a.json": [1, 2, 3]}) == "3"


def test_a_record_that_takes_another_branch_keeps_its_new_answer(tmp_path):
    def branch(name: str, case: str) -> str:
        guard = f"""{{condition: 'classify.case == "{case}"', on_false: filter}}"""
        more = f", guard: {guard}, _sends_elsewhere: true"
        return _tool(name, "classify", "source.size, classify.case", "branch", more)

    project = _Project(tmp_path)
    classify = _tool("classify", "", "source.size").replace("size: number", "case: string")
    actions = classify + branch("on_a", "a") + branch("on_b", "b")
    actions += _tool("joined", "on_a, on_b", "on_a.*, on_b.*", more=", _gathers: true")
    files = {"a.json": [1, 9], "b.json": [2, 3]}
    project.run(actions, files)
    (tmp_path / "moved").touch()

    moved = project.run(actions, files, "--rerun", "classify", "--where", "source.size == 9")
    assert moved == "9"
    assert project.run(actions, files | {"a.json": [1, 9, 4]}) == "4"
