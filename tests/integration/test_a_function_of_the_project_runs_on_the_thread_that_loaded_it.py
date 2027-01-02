"""A check and a dispatched function of a project run where the run loaded them, unless the
action asks for more than one record at a time.

A SQLite connection that a module opens refuses each other thread, so a check that reads
one failed each record, with no setting changed.
"""

import json

import pytest

from tests._support.agac_cli import run_agac

CHECK = """\
import sqlite3

from agent_actions import expectation_check

words = sqlite3.connect(":memory:")

@expectation_check("listed")
def listed(value, params):
    return words.execute("select 1").fetchone() == (1,), "no list"
"""
DISPATCHED = """\
import sqlite3

words = sqlite3.connect(":memory:")

def opener(context_data, *args):
    return "Word " + str(words.execute("select 1").fetchone()[0])
"""
FLOW = """\
name: w
description: x
defaults: {model_vendor: agac-provider, model_name: m, json_mode: true}
actions:
  - name: tell
    intent: x
    schema: {told: string}
    prompt: $w.Tell
    context_scope: {observe: [source.n]}
"""
RULE = "    expect: {repair: none, expectations: [{id: l, type: listed, field: told}]}\n"


@pytest.mark.parametrize(
    ("prompt", "rule"),
    [("Tell {{ source.n }}", RULE), ("dispatch_task('opener') {{ source.n }}", "")],
    ids=["a check", "a dispatched function"],
)
def test_an_object_of_the_loading_thread_is_usable(tmp_path, prompt, rule):
    for name, text in {
        "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        "schema/.keep": "",
        "tools/checks.py": CHECK,
        "tools/opener.py": DISPATCHED,
        "prompt_store/w.md": f"{{prompt Tell}}\n{prompt}\n{{end_prompt}}\n",
        "agent_workflow/w/agent_config/w.yml": FLOW + rule,
        "agent_workflow/w/agent_io/staging/a.json": json.dumps([{"n": 1}, {"n": 2}]),
    }.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    done = run_agac(tmp_path, "run", "-w", "w")

    said = done.stdout + done.stderr
    assert done.returncode == 0, said
    assert "ProgrammingError" not in said
    records = json.loads(run_agac(tmp_path, "records", "-w", "w").stdout)
    assert len([r for r in records if r["content"].get("tell")]) == 2, said
