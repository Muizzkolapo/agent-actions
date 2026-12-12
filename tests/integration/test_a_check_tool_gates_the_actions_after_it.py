"""A check tool measures a field across the records of a file and gates the actions after it.

`impl: agac.check_distinct` (or `check_distribution`, `check_length_spread`) on a FILE tool
action, with its settings under `args:`. Each record gets `passed`, `value` and `limit`; the
next action reads `<check>.passed`. A value outside the limit fails the records of the file,
so the next action does not run on them; `on_fail: warn` writes `passed: false` instead.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "w"
EXPLANATIONS = ["However, the sky is blue.", "However, grass is green.", "Water is wet."]

_PROJECT = """\
default_agent_config:
  api_key: OLLAMA_API_KEY
  model_name: mock
tool_path: ["tools"]
schema_path: schema
"""

_WORKFLOW = """\
name: w
description: "A check gates the next action"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: agac-provider
  model_name: mock
  api_key: OLLAMA_API_KEY
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: write
    kind: tool
    intent: "Write"
    schema: check_tool_write_out
    impl: check_tool_write
    context_scope: {{ observe: [source.e] }}
  - name: openers
    kind: tool
{granularity}    dependencies: [write]
    intent: "The explanations open in different ways"
    impl: agac.check_distinct
    args: {args}
    context_scope: {{ observe: [write.explanation] }}
  - name: publish
    kind: tool
    dependencies: [openers]
    intent: "Publish"
    schema: check_tool_write_out
    impl: check_tool_publish
    context_scope: {{ observe: [write.explanation, openers.passed] }}
"""

_TOOLS = """\
from agent_actions import udf_tool


@udf_tool
def check_tool_write(data, *args):
    return [{"explanation": data["source"]["e"]}]


@udf_tool
def check_tool_publish(data, *args):
    return [{"explanation": f"{data['openers']['passed']}: {data['write']['explanation']}"}]
"""

_SCHEMA = """\
name: check_tool_write_out
fields:
  - id: explanation
    type: string
"""


def _project(tmp_path: Path, args: str, granularity: str = "    granularity: file\n") -> Path:
    root = tmp_path / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(
        _WORKFLOW.format(args=args, granularity=granularity)
    )
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    (workflow / "agent_io" / "staging" / "rows.json").write_text(
        json.dumps([{"e": e} for e in EXPLANATIONS])
    )
    (root / "prompt_store").mkdir()
    (root / "prompt_store" / f"{WORKFLOW}.md").write_text("")
    (root / "schema" / WORKFLOW).mkdir(parents=True)
    (root / "schema" / WORKFLOW / "check_tool_write_out.yml").write_text(_SCHEMA)
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "tools" / WORKFLOW / "check_tool_tools.py").write_text(_TOOLS)
    (root / "agent_actions.yml").write_text(_PROJECT)
    (root / ".env").write_text("OLLAMA_API_KEY=not-used\n")
    return root


def _store(project: Path) -> sqlite3.Connection:
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store"
    return sqlite3.connect(f"file:{next(store.glob('*.db'))}?mode=ro", uri=True)


def _outputs(project: Path, action: str) -> list[dict]:
    from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

    con = _store(project)
    try:
        paths = [
            p
            for (p,) in con.execute(
                "select distinct relative_path from target_data where action_name = ?", (action,)
            )
        ]
    finally:
        con.close()
    store = next((project / "agent_workflow" / WORKFLOW / "agent_io" / "store").glob("*.db"))
    backend = SQLiteBackend(str(store), WORKFLOW)
    backend.initialize()
    return [row["content"][action] for p in paths for row in backend.read_target(action, p)]


def _dispositions(project: Path, action: str) -> list[tuple[str, str | None]]:
    con = _store(project)
    try:
        return sorted(
            con.execute(
                "select disposition, reason from record_disposition "
                "where action_name = ? and record_id is not null",
                (action,),
            ).fetchall()
        )
    finally:
        con.close()


def _run(project: Path):
    result = run_agac(project, "run", "-w", WORKFLOW, "--fresh")
    return result, result.stdout + result.stderr


def test_a_check_inside_its_limit_passes_every_record_on(tmp_path):
    project = _project(tmp_path, "{ field: write.explanation, first_words: 1, min_ratio: 0.5 }")

    result, output = _run(project)

    assert result.returncode == 0, output
    assert _outputs(project, "openers") == [{"passed": True, "value": 0.6667, "limit": 0.5}] * 3
    assert sorted(o["explanation"] for o in _outputs(project, "publish")) == sorted(
        f"True: {e}" for e in EXPLANATIONS
    )


def test_a_check_outside_its_limit_fails_its_records_and_the_next_action_does_not_run(
    tmp_path,
):
    project = _project(tmp_path, "{ field: write.explanation, first_words: 1, min_ratio: 0.9 }")

    result, output = _run(project)

    assert result.returncode != 0, output
    reason = (
        "agac.check_distinct on write.explanation over 3 record(s): 2 distinct value(s), "
        "ratio 0.67 (min_ratio 0.9); outside the limit"
    )
    failed = _dispositions(project, "openers")
    assert len(failed) >= 3 and all(d == "failed" and reason in r for d, r in failed), failed
    assert _outputs(project, "publish") == []


def test_warn_passes_the_records_on_with_passed_false(tmp_path):
    project = _project(
        tmp_path,
        "{ field: write.explanation, first_words: 1, min_ratio: 0.9, on_fail: warn }",
    )

    result, output = _run(project)

    assert result.returncode == 0, output
    assert {o["passed"] for o in _outputs(project, "openers")} == {False}
    assert all(o["explanation"].startswith("False: ") for o in _outputs(project, "publish"))


@pytest.mark.parametrize(
    ("args", "granularity", "refusal"),
    [
        (
            "{ field: write.explanation, min_ratio: 7 }",
            "    granularity: file\n",
            "'min_ratio' must be between 0 and 1, not 7",
        ),
        (
            "{ field: write.title, min_ratio: 0.5 }",
            "    granularity: file\n",
            "args names the field 'write.title', which the action does not observe",
        ),
        (
            "{ field: write.explanation, min_ratio: 0.5 }",
            "",
            "measures all the records of a file, so the action needs 'granularity: file'",
        ),
        (
            "{ field: explanation, min_ratio: 0.5 }",
            "    granularity: file\n",
            "'field' must be a field reference such as 'write.summary', not 'explanation'",
        ),
        (
            "{ field: write.explanation, ratio: 0.5 }",
            "    granularity: file\n",
            "args names 'ratio', which tool 'agac.check_distinct' does not take",
        ),
    ],
)
def test_preflight_refuses_a_check_it_cannot_run(tmp_path, args, granularity, refusal):
    project = _project(tmp_path, args, granularity)

    result, output = _run(project)

    assert result.returncode != 0, output
    assert refusal in " ".join(output.split()), output


def test_a_check_takes_no_schema_of_its_own(tmp_path):
    project = _project(tmp_path, "{ field: write.explanation, min_ratio: 0.5 }")
    config = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(
        config.read_text().replace(
            "    impl: agac.check_distinct\n",
            "    impl: agac.check_distinct\n    schema: check_tool_write_out\n",
        )
    )

    result, output = _run(project)

    assert result.returncode != 0, output
    assert "writes its own output (passed, value, limit): remove its 'schema'" in " ".join(
        output.split()
    ), output


def test_a_check_takes_no_version_consumption(tmp_path):
    """A version merge writes its output flat, so `<check>.passed` would read nothing."""
    project = _project(tmp_path, "{ field: write_1.explanation, min_ratio: 0.5 }")
    config = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(
        config.read_text()
        .replace(
            "    impl: check_tool_write\n",
            "    impl: check_tool_write\n    versions: { range: [1, 2] }\n",
        )
        .replace(
            "    impl: agac.check_distinct\n",
            "    impl: agac.check_distinct\n    version_consumption: { source: write }\n",
        )
    )

    result, output = _run(project)

    assert result.returncode != 0, output
    assert "remove its 'version_consumption'" in " ".join(output.split()), output


def test_validate_udfs_counts_only_the_projects_tools(tmp_path):
    project = _project(tmp_path, "{ field: write.explanation, min_ratio: 0.5 }")

    result = run_agac(project, "validate-udfs", "-w", WORKFLOW, "-u", "tools")
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert "2 Tools discovered and registered" in output, output
