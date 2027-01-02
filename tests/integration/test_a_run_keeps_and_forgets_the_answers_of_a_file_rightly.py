"""What a second run keeps, forgets or asks again depends on the input, and on nothing else:
not on the name of a file, on a verdict, on a fault of a tool or on a limit that cut nothing.
"""

import json

import pytest

from tests._support.agac_cli import run_agac

TOOLS = """\
import json
import os
from pathlib import Path

from agent_actions import FileUDFResult, udf_tool
from agent_actions.config.schema import Granularity

CALLS = Path(os.environ["CALLS"])


@udf_tool()
def read(data):
    return {"n": data["source"]["n"]}


@udf_tool()
def copy(data):
    row = data["source"]
    if os.environ.get("DOWN") or row.get("bad"):
        raise ValueError("the service is down")
    with CALLS.open("a") as calls:
        print(row["n"], file=calls)
    return {"n": row["n"]}


@udf_tool(granularity=Granularity.FILE)
def total(rows):
    if os.environ.get("DOWN"):
        raise ValueError("the service is down")
    return FileUDFResult(
        outputs=[{"source_index": None, "data": {"total": sum(r["n"] for r in rows)}}]
    )


@udf_tool(granularity=Granularity.FILE)
def same(rows):
    return FileUDFResult(
        outputs=[{"source_index": i, "data": {"n": r["n"]}} for i, r in enumerate(rows)]
    )


@udf_tool()
def paid(data):
    with CALLS.open("a") as calls:
        print(data["same"]["n"], file=calls)
    return {"n": data["same"]["n"]}
"""
READ = """\
  - name: read
    kind: tool
    impl: read
    intent: x
    schema: {n: integer}
    context_scope: {observe: [source.n]}
"""
COPY = """\
  - name: copy
    kind: tool
    impl: copy
    intent: x
    schema: {n: integer}
    context_scope: {observe: [source.*]}
"""
TOTAL = """\
  - name: total
    kind: tool
    impl: total
    granularity: file
    dependencies: [read]
    intent: x
    schema: {total: integer}
    context_scope: {observe: [read.n]}
"""
SAME = """\
  - name: same
    kind: tool
    impl: same
    granularity: file
    dependencies: [read]
    intent: x
    schema: {n: integer}
    context_scope: {observe: [read.n]}
"""
PAID = """\
  - name: paid
    kind: tool
    impl: paid
    dependencies: [same]
    intent: x
    schema: {n: integer}
    context_scope: {observe: [same.n]}
"""


class _Project:
    def __init__(self, root) -> None:
        self.root = root
        self._write("agent_actions.yml", "schema_path: schema\ntool_path: [tools]\n")
        self._write("tools/tools.py", TOOLS)
        self._write("schema/.keep", "")
        self._calls = root / "calls.txt"

    def _write(self, name: str, text: str) -> None:
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_text(text)

    def workflow(self, *actions: str) -> None:
        text = "name: w\ndescription: x\nactions:\n" + "".join(actions)
        self._write("agent_workflow/w/agent_config/w.yml", text)

    def stage(self, **files: list[dict]) -> None:
        for name, rows in files.items():
            self._write(f"agent_workflow/w/agent_io/staging/{name}.json", json.dumps(rows))

    def agac(self, command: str, *args: str, down: bool = False) -> int:
        env = {"CALLS": str(self._calls), "DOWN": "1" if down else ""}
        self._calls.write_text("")
        done = run_agac(self.root, command, "-w", "w", *args, env=env)
        self.said = done.stdout + done.stderr
        return done.returncode

    def calls(self) -> list[int]:
        return sorted(int(n) for n in self._calls.read_text().split())

    def records(self, action: str) -> list[dict]:
        listed = run_agac(self.root, "records", "-w", "w", "--action", action).stdout
        rows = json.loads(listed) if listed.startswith("[") else []
        return [row["content"][action] for row in rows if row["content"].get(action)]


@pytest.fixture
def project(tmp_path):
    return _Project(tmp_path)


def _n(*numbers: int) -> list[dict]:
    return [{"n": n} for n in numbers]


def test_a_fault_of_a_roll_up_keeps_the_totals_it_gave(project):
    project.workflow(READ, TOTAL)
    project.stage(a=_n(1, 2), b=_n(3, 4))
    assert project.agac("run") == 0, project.said

    project.stage(b=_n(3, 5))
    code = project.agac("run", down=True)

    assert code == 3, project.said
    assert {"total": 3} in project.records("total")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("", "accepted_values"),
        ("accepted_values", "accepted_values, severity: warn"),
    ],
    ids=["new rules", "an edited rule"],
)
def test_another_verdict_asks_no_answer_below_again(project, before, after):
    def flow(rule: str) -> str:
        entry = f"{{id: one, type: {rule}, field: n, params: {{values: [1, 3]}}}}"
        return (
            READ
            + SAME
            + (f"    expect: {{repair: none, expectations: [{entry}]}}\n" if rule else "")
        )

    project.workflow(flow(before), PAID)
    project.stage(a=_n(1, 2))
    assert project.agac("run") == 0, project.said
    assert project.calls() == [1, 2]

    project.workflow(flow(after), PAID)
    project.stage(a=_n(1, 2, 3))
    assert project.agac("run") == 0, project.said

    assert project.calls() == [3]
    verdicts = {row["n"]: row["expect"]["outcomes"][0] for row in project.records("same")}
    severity = "warn" if "warn" in after else "error"
    assert {n: (v["passed"], v["severity"]) for n, v in verdicts.items()} == {
        1: (True, severity),
        2: (False, severity),
        3: (True, severity),
    }


@pytest.mark.parametrize("limit", ["--record-limit", "--file-limit"])
def test_a_limit_that_held_nothing_back_asks_nothing_again_after_a_retry(project, limit):
    project.workflow(COPY)
    project.stage(a=_n(1, 2, 3))
    assert project.agac("run", limit, "100", down=True) == 1, project.said
    assert project.agac("retry") == 0, project.said
    assert project.calls() == [1, 2, 3]

    assert project.agac("run") == 0, project.said

    assert project.calls() == []


def test_a_limit_that_held_records_back_sends_only_those_after_a_retry(project):
    project.workflow(COPY)
    project.stage(a=_n(1, 2, 3))
    assert project.agac("run", "--record-limit", "2", down=True) == 1, project.said
    assert project.agac("retry") == 0, project.said
    assert project.calls() == [1, 2]

    assert project.agac("run") == 0, project.said

    assert project.calls() == [3]
    assert sorted(row["n"] for row in project.records("copy")) == [1, 2, 3]
    assert project.agac("run") == 0, project.said
    assert project.calls() == []


@pytest.mark.parametrize("name", ["a", "z"])
def test_a_failed_file_counts_the_same_under_each_name(project, name):
    """Its record took the place of one that was answered, and that one is no success now."""
    project.workflow(COPY + "    failure_limit: {max_share: 0.3, min_records: 1}\n")
    project.stage(**{name: _n(1), "m": _n(2, 3)})
    assert project.agac("run") == 0, project.said

    project.stage(**{name: [{"n": 4, "bad": True}]})
    code = project.agac("run")

    assert code == 1, project.said
    assert "33.3%" in project.said or "1 of 3" in project.said, project.said


@pytest.mark.parametrize("name", ["a", "z"])
def test_a_wide_limit_after_a_failed_file_asks_nothing_again_under_each_name(project, name):
    project.workflow(COPY)
    project.stage(**{name: [{"n": 1, "bad": True}], "m": _n(2, 3)})
    assert project.agac("run") == 3, project.said
    assert project.calls() == [2, 3]

    assert project.agac("run", "--record-limit", "50") == 3, project.said

    assert project.calls() == []


@pytest.mark.parametrize("read", ["same.expect", "same.*", "a guard"])
def test_another_verdict_asks_an_action_that_reads_it_again(project, read):
    def flow(values: str) -> str:
        entry = f"{{id: one, type: accepted_values, field: n, params: {{values: {values}}}}}"
        return READ + SAME + f"    expect: {{repair: none, expectations: [{entry}]}}\n"

    reader = {
        "same.expect": PAID.replace("[same.n]", "[same.n, same.expect]"),
        "same.*": PAID.replace("[same.n]", "[same.*]"),
        "a guard": PAID
        + "    guard: {condition: 'same.expect.overall_pass == false', on_false: skip}\n",
    }[read]
    project.workflow(flow("[7]"), reader)
    project.stage(a=_n(1, 2))
    assert project.agac("run") == 0, project.said
    assert project.calls() == [1, 2]

    project.workflow(flow("[7, 8]"), reader)
    project.stage(a=_n(1, 2, 3))
    assert project.agac("run") == 0, project.said

    assert project.calls() == [1, 2, 3]


@pytest.mark.parametrize("below", [False, True], ids=["first action", "second action"])
def test_a_failed_limited_run_keeps_the_answers_past_the_limit(project, below):
    limited = COPY + "    record_limit: 2\n"
    if below:
        limited = limited.replace("    context", "    dependencies: [read]\n    context")
        limited = limited.replace("source.*", "source.*, read.n")
    project.workflow(*([READ] if below else []), limited)
    project.stage(a=_n(1, 2))
    assert project.agac("run") == 0, project.said

    project.stage(a=_n(3, 4, 1, 2))
    assert project.agac("run", down=True) == 3, project.said

    assert sorted(row["n"] for row in project.records("copy")) == [1, 2]


def test_a_limit_set_after_a_full_run_holds_back_no_record_for_good(project):
    """The retry kept the stamp of the full run, whose answers the limited run had cleared."""
    project.workflow(COPY)
    project.stage(a=_n(1, 2, 3, 4, 5))
    assert project.agac("run") == 0, project.said
    assert project.agac("run", "--record-limit", "2", down=True) == 1, project.said
    assert project.agac("retry") == 0, project.said
    assert project.calls() == [1, 2]

    assert project.agac("run") == 0, project.said

    assert project.calls() == [3, 4, 5]
    assert sorted(row["n"] for row in project.records("copy")) == [1, 2, 3, 4, 5]
