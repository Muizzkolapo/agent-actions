"""An edit of a file that an action names without holding it is reported, as any other edit.

The seed file, a module that the tool or the guard imports, the code of a check and the
rules of a named suite: after an edit of one of them the run said "already complete" and
nothing more, with the answers from before the edit.
"""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

FLOW = """\
name: w
description: "One tool, and the files that it names"
version: "1.0.0"
actions:
  - name: label
    kind: tool
    impl: label
    intent: "Label a record"
    schema: {word: string}
    context_scope: {observe: [source.n, seed.words], seed: {words: "$file:words.json"}}
    expect: {repair: none, suite: rules}
  - name: after
    kind: tool
    impl: after
    dependencies: [label]
    guard: {condition: "udf:wanted", on_false: skip}
    intent: "Read the label"
    schema: {word: string}
    context_scope: {observe: [label.word]}
"""
HERE = "import os, sys\nsys.path.insert(0, os.path.dirname(__file__))\n"
FILES = {
    "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
    "agent_workflow/w/agent_config/w.yml": FLOW,
    "agent_workflow/w/agent_io/staging/a.json": json.dumps([{"n": 1}]),
    "agent_workflow/w/seed_data/words.json": '{"1": "one"}',
    "schema/rules.yml": "expectations:\n  - {id: known, type: known_word, field: word}\n",
    "tools/label/label.py": f"""{HERE}
from label_text import text
from agent_actions import udf_tool

@udf_tool()
def label(data):
    return {{"word": text(data)}}
""",
    "tools/label/label_text.py": 'def text(data):\n    return data["seed"]["words"]["1"]\n',
    "tools/after/after.py": f"""{HERE}
from after_wanted import holds
from agent_actions import udf_tool

@udf_tool()
def after(data):
    return {{"word": data["label"]["word"]}}

@udf_tool()
def wanted(data):
    return holds(data)
""",
    "tools/after/after_wanted.py": "def holds(data):\n    return True\n",
    "tools/checks/checks.py": """
from agent_actions import expectation_check

@expectation_check("known_word")
def known_word(value, params):
    return value == "one", "not known"
""",
}
CASES = {
    "agent_workflow/w/seed_data/words.json": ("one", "uno", "label", "seed data"),
    "tools/label/label_text.py": ("return ", "return  ", "label", "a file its code uses"),
    "tools/after/after_wanted.py": ("True", "False", "after", "a file its code uses"),
    "tools/checks/checks.py": ("one", "uno", "label", "a file its code uses"),
    "schema/rules.yml": ("id: known", "id: other", "label", "rules of its suite"),
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    for name, text in FILES.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _run(tmp_path)
    return tmp_path


def _run(project: Path, *args: str) -> str:
    done = run_agac(project, "run", "-w", "w", *args)
    said = " ".join((done.stdout + done.stderr).split())
    assert done.returncode == 0, said
    return said


@pytest.mark.parametrize("name", CASES)
def test_the_run_names_the_edit_until_the_rerun(project, name):
    was, now, action, label = CASES[name]
    assert "was edited since" not in _run(project)
    path = project / name
    before = path.read_text()
    path.write_text(before.replace(was, now, 1))

    said = _run(project)

    assert f"{action} was edited since it completed ({label})" in said
    assert said.count("was edited since") == 1, said
    # An action keeps its answers until somebody asks for new ones, so the next run says it too.
    assert "was edited since" in _run(project)
    path.write_text(before)
    assert "was edited since" not in _run(project)
    path.write_text(before.replace(was, now, 1))
    _run(project, "--rerun", action)
    assert "was edited since" not in _run(project)


def test_a_store_from_before_these_stamps_names_no_edit(project):
    status = project / "agent_workflow/w/agent_io/.agent_status.json"
    held = json.loads(status.read_text())
    for details in held.values():
        for stamp in (details, details.get("answered_under") or {}):
            for key in ("seed_hash", "code_hash", "suite_hash"):
                stamp.pop(key, None)
    status.write_text(json.dumps(held))

    assert "was edited since" not in _run(project)


READS = """
from pathlib import Path
from agent_actions import udf_tool

TABLE = Path(__file__).parent / "lists" / "words.txt"

@udf_tool()
def label(data):
    return {"word": TABLE.read_text().strip()}
"""
WRITES = """
from pathlib import Path
from agent_actions import udf_tool

CACHE = Path(__file__).parent / "cache.json"

@udf_tool()
def label(data):
    CACHE.write_text('{"1": "one"}')
    return {"word": "one"}
"""


@pytest.mark.parametrize(
    ("code", "name", "reported"),
    [
        (READS, "lists/words.txt", True),
        (READS, "lists/.DS_Store", False),
        (READS, "notes.txt", False),
        (WRITES, "cache.json", False),
    ],
    ids=["the code names it", "a hidden file", "the code does not name it", "the code writes it"],
)
def test_only_a_data_file_that_the_code_reads_counts(tmp_path, code, name, reported):
    for path, text in {
        **FILES,
        "tools/label/label.py": code,
        "tools/label/lists/words.txt": "one",
    }.items():
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    _run(tmp_path)
    assert "was edited since" not in _run(tmp_path)

    (tmp_path / "tools/label" / name).write_text("another")

    assert ("a file its code uses" in _run(tmp_path)) is reported


@pytest.mark.parametrize(
    ("name", "reported"),
    [("artefact/table.json", False), ("logs/table.json", False), ("lists/table.json", True)],
)
def test_what_a_run_writes_is_no_edit_of_a_module_at_the_root(tmp_path, name, reported):
    """A tool that imports by name reads each module, one at the root of the project too."""
    for path, text in {
        **FILES,
        "tools/label/label_text.py": "import importlib\n" + FILES["tools/label/label_text.py"],
        "report.py": 'TABLE = "table.json"\n',
        name: "{}",
    }.items():
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    _run(tmp_path)
    assert "was edited since" not in _run(tmp_path)

    (tmp_path / name).write_text('{"another": 1}')

    assert ("a file its code uses" in _run(tmp_path)) is reported


@pytest.mark.parametrize(
    ("marker", "module"),
    [("pyvenv.cfg", "lib/site-packages/json"), (None, "lib/site-packages/json"), (None, "json")],
)
def test_a_library_is_no_code_of_an_action(tmp_path, marker, module):
    """`import json` took in the packages of a virtual environment in the project."""
    helper = FILES["tools/label/label_text.py"]
    files = {**FILES, "tools/label/label_text.py": f"import json\n{helper}"}
    files[f"env/{module}.py"] = "SIZE = 1\n"
    if marker:
        files[f"env/{marker}"] = ""
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    _run(tmp_path)

    (tmp_path / f"env/{module}.py").write_text("SIZE = 2\n")

    assert "was edited since" not in _run(tmp_path)
