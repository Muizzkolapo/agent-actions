"""The second `guard:` of an action takes the place of the first: the run says so."""

from pathlib import Path

import yaml

from tests._support.agac_cli import run_agac

FIELDS = {"observe": ["source.*"]}


def test_a_run_names_the_key_of_the_workflow_and_its_line(tmp_path: Path) -> None:
    flow = tmp_path / "agent_workflow" / "w"
    (flow / "agent_config").mkdir(parents=True)
    (flow / "agent_io" / "staging").mkdir(parents=True)
    (flow / "agent_io" / "staging" / "in.json").write_text('[{"n": 1}, {"n": 2}]')
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "t.py").write_text(
        "from agent_actions import udf_tool\n\n\n@udf_tool()\n"
        "def seen(data):\n    return {'n': data['source']['n']}\n"
    )
    project = {"default_agent_config": {}, "schema_path": "schema", "tool_path": ["tools"]}
    (tmp_path / "agent_actions.yml").write_text(yaml.safe_dump(project))
    action = {"name": "a", "kind": "tool", "impl": "seen", "intent": "x"}
    action |= {"schema": {"n": "integer"}, "context_scope": FIELDS}
    whole = {"name": "w", "description": "x", "version": "1.0.0", "actions": [action]}
    written = yaml.safe_dump(whole, sort_keys=False).replace(
        "  impl: seen\n",
        "  impl: seen\n"
        '  guard: {condition: "source.n >= 2", on_false: filter}\n'
        '  guard: {condition: "source.n >= 1", on_false: filter}\n',
    )
    (flow / "agent_config" / "w.yml").write_text(written)
    line = written.split("\n").index('  guard: {condition: "source.n >= 1", on_false: filter}') + 1

    ran = run_agac(tmp_path, "run", "-w", "w")

    said = " ".join((ran.stdout + ran.stderr).split())
    assert ran.returncode == 0, said
    assert (
        said.count(f'w.yml has the key "guard" more than once in one mapping (line {line})') == 1
    )
