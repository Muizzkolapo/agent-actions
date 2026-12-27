"""An edit takes an action out of the workflow, and a later edit puts it back.

Its status still said completed, so it was skipped: it held rows of records that were staged no
more, none of the new ones, and answers to what the action above no longer says. No line told it.
"""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

HEAD = 'name: w\ndescription: x\nversion: "1.0.0"\nactions:\n'
READ = """\
  - {name: read, kind: tool, impl: read, intent: x, schema: {size: number},
     context_scope: {observe: [source.size]}}
"""
COPY = """\
  - {name: copy, kind: tool, impl: copy, intent: x, schema: {size: number},
     dependencies: [read], context_scope: {observe: [read.size]}}
"""
TOOLS = """\
from agent_actions import udf_tool


@udf_tool()
def read(data):
    return {"size": data["source"]["size"] + ADD}


@udf_tool()
def copy(data):
    with open("copied.txt", "a") as copied:
        copied.write(f"{data['read']['size']} ")
    return data["read"]
"""


class _Project:
    def __init__(self, root: Path) -> None:
        self.root, self.flow = root, root / "agent_workflow/w"
        for folder in (self.flow / "agent_config", self.flow / "agent_io/staging", root / "tools"):
            folder.mkdir(parents=True)
        (root / "agent_actions.yml").write_text("schema_path: schema\ntool_path: [tools]\n")

    def run(self, actions: str, *sizes: int, args: tuple[str, ...] = (), add: int = 0) -> str:
        """Run with these actions and staged records; returns what `copy` was handed."""
        copied = self.root / "copied.txt"
        copied.unlink(missing_ok=True)
        (self.root / "tools/t.py").write_text(TOOLS.replace("ADD", str(add)))
        (self.flow / "agent_config/w.yml").write_text(HEAD + actions)
        rows = json.dumps([{"size": size} for size in sizes])
        (self.flow / "agent_io/staging/a.json").write_text(rows)
        ran = run_agac(self.root, "run", "-w", "w", *args)
        self.said = " ".join((ran.stdout + ran.stderr).split())
        assert ran.returncode == 0, self.said
        return copied.read_text().strip() if copied.exists() else ""

    def agac(self, *args: str) -> str:
        ran = run_agac(self.root, *args)
        self.said = " ".join((ran.stdout + ran.stderr).split())
        assert ran.returncode == 0, self.said
        return ran.stdout

    def rows(self) -> list[int]:
        read = json.loads(run_agac(self.root, "records", "-w", "w").stdout)
        return [r["content"]["copy"]["size"] for r in read if r["_action"] == "copy"]


@pytest.fixture
def project(tmp_path):
    made = _Project(tmp_path)
    assert made.run(READ + COPY, 1, 2) == "1 2"
    return made


def test_it_answers_the_new_records_and_drops_those_that_left(project):
    project.run(READ, 1, 3)

    assert project.run(READ + COPY, 1, 3) == "3"
    assert project.rows() == [1, 3]


def test_it_answers_again_what_the_action_above_answered_again(project):
    project.run(READ, 1, 2, args=("--rerun", "read"), add=10)

    assert project.run(READ + COPY, 1, 2, add=10) == "11 12"
    assert project.rows() == [11, 12]


def test_it_keeps_its_answers_when_nothing_changed(project):
    project.run(READ, 1, 2)

    assert project.run(READ + COPY, 1, 2) == ""
    assert project.rows() == [1, 2]


def test_an_edit_made_while_it_was_out_is_named(project):
    project.run(READ, 1, 2)

    project.run(READ + COPY.replace("intent: x", "intent: x, guard: 'read.size > 1'"), 1, 2)
    assert "copy was edited since it completed" in project.said


def test_the_run_says_that_its_rows_stay_and_fresh_removes_them(project):
    project.run(READ, 1, 2)

    assert "copy is not in the workflow any more: the 2 row(s) that it stored" in project.said
    assert project.rows() == [1, 2]
    project.run(READ, 1, 2, args=("--fresh",))
    assert project.rows() == []


def test_it_answers_the_new_records_when_a_filtered_rerun_ran_first(project):
    project.run(READ, 1, 3)
    project.run(READ + COPY, 1, 3, args=("--rerun", "read", "--where", "source.size == 1"))

    assert project.run(READ + COPY, 1, 3) == "3"
    assert project.rows() == [1, 3]
    assert project.run(READ + COPY, 1, 3) == ""


def test_it_answers_again_a_record_that_a_filtered_rerun_changed_while_it_was_out(project):
    project.run(READ, 1, 2)
    project.run(READ, 1, 2, args=("--rerun", "read", "--where", "source.size == 2"), add=10)

    assert project.run(READ + COPY, 1, 2, add=10) == "12"
    assert project.rows() == [1, 12]


def test_the_workflow_reads_as_finished_after_a_rerun_above_a_removed_action(project):
    project.run(READ, 1, 2, args=("--rerun", "read"), add=10)

    status = json.loads(project.agac("status", "-w", "w", "--json"))
    assert status["run_status"] == "SUCCESS"
    assert [action["name"] for action in status["actions"]] == ["read"]


OFF = COPY.replace("intent: x", "intent: x, is_operational: false")


def test_an_action_that_is_switched_off_reads_what_is_there_once_it_is_back(project):
    project.run(READ + OFF, 1, 2, args=("--rerun", "read"), add=10)

    assert "not in the workflow any more" not in project.said
    assert project.run(READ + COPY, 1, 2, add=10) == "11 12"
    assert project.rows() == [11, 12]


def test_fresh_keeps_the_rows_of_an_action_that_is_switched_off(project):
    project.run(READ + OFF, 1, 2, args=("--fresh",), add=10)

    assert project.rows() == [1, 2]
    assert project.run(READ + COPY, 1, 2, add=10) == "11 12"
