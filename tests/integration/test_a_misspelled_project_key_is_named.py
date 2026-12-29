"""A key of `agent_actions.yml` that nothing reads is named: its setting kept the default."""

import json
from pathlib import Path

from tests._support.agac_cli import run_agac

FLOW = """\
name: w
description: "One tool"
version: "1.0.0"
actions:
  - name: copy
    kind: tool
    impl: copy
    intent: "Copy a number"
    schema: {n: integer}
    context_scope: {observe: [source.n]}
"""
TOOL = """\
from agent_actions import udf_tool

@udf_tool()
def copy(data):
    return {"n": data["source"]["n"]}
"""


def test_the_run_names_each_key_and_says_nothing_of_a_key_of_your_own(tmp_path: Path) -> None:
    files = {
        "agent_actions.yml": (
            "schema_path: schema\ntool_path: [tools]\nrequired_by_defualt: true\n"
            "temperature: 0\nteam: billing\nx-owner: ana\n"
        ),
        "agent_workflow/w/agent_config/w.yml": FLOW,
        "agent_workflow/w/agent_io/staging/a.json": json.dumps([{"n": 1}]),
        "tools/copy.py": TOOL,
        "schema/.keep": "",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    done = run_agac(tmp_path, "run", "-w", "w")

    said = " ".join((done.stdout + done.stderr).split())
    assert done.returncode == 0, said
    assert (
        "the key 'required_by_defualt' of agent_actions.yml configures nothing; "
        "did you mean 'required_by_default'?" in said
    )
    assert (
        "the key 'temperature' of agent_actions.yml configures nothing; "
        "write it under 'default_agent_config:'" in said
    )
    assert "'team'" not in said
    assert "x-owner" not in said
