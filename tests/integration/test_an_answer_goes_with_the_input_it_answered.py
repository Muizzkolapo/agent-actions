"""An input file changed and each of its records failed: no answer to a record that is staged no
more stays stored, is read by the next action or is written to a table as if it were current."""

import json
import sqlite3
import threading

import pytest

from tests._support.agac_cli import run_agac
from tests._support.chat_and_batch_provider import Provider

WORKFLOW = """\
name: w
description: x
outputs:
  - {action: last, connection: house, table: ends, carry: [id], key: [id], mode: replace}
actions:
  - name: first
    kind: tool
    impl: first
    intent: x
    schema: {text: string}
    context_scope: {observe: [source.*]}
  - name: last
    kind: tool
    impl: last
    intent: x
    schema: {text: string}
    dependencies: [first]
    context_scope: {observe: [first.text, source.*]}
"""
TOOLS = """\
from agent_actions import udf_tool


def _answer(data, name):
    if data["source"]["text"] == f"bad for {name}":
        raise ValueError("broken")
    return {"text": data["source"]["text"]}


@udf_tool()
def first(data):
    return _answer(data, "first")


@udf_tool()
def last(data):
    return _answer(data, "last")
"""


class _Project:
    def __init__(self, root) -> None:
        self.root = root
        for name, text in {
            "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n"
            "connections: {house: {type: sqlite, path: house.db}}\n",
            "agent_workflow/w/agent_config/w.yml": WORKFLOW,
            "tools/tools.py": TOOLS,
            "schema/.keep": "",
        }.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)

    env: dict[str, str] = {}

    def run(self, **files: list[str]) -> int:
        staging = self.root / "agent_workflow/w/agent_io/staging"
        staging.mkdir(parents=True, exist_ok=True)
        for name, texts in files.items():
            rows = [{"id": f"{name}{n}", "text": text} for n, text in enumerate(texts)]
            (staging / f"{name}.json").write_text(json.dumps(rows))
        done = run_agac(self.root, "run", "-w", "w", env=self.env)
        if done.returncode == 4:
            done = run_agac(self.root, "run", "-w", "w", env=self.env)
        self.said = done.stdout + done.stderr
        return done.returncode

    def answers(self, action: str) -> list[str]:
        listed = run_agac(self.root, "records", "-w", "w", "--action", action).stdout
        rows = [r["content"] for r in json.loads(listed)] if listed.startswith("[") else []
        return sorted(row[action]["text"] for row in rows if row.get(action))

    def table(self) -> list[str]:
        with sqlite3.connect(self.root / "house.db") as house:
            return [text for (text,) in house.execute("SELECT text FROM ends ORDER BY text")]


@pytest.mark.parametrize("action", ["first", "last"])
def test_a_file_whose_changed_records_all_fail_keeps_no_answer_of_before(tmp_path, action):
    project = _Project(tmp_path)
    assert project.run(a=["old 1", "old 2"], b=["same"]) == 0, project.said

    assert project.run(a=[f"bad for {action}"] * 2) == 3, project.said

    assert project.answers(action) == ["same"]
    assert project.table() == ["same"]


@pytest.mark.parametrize("action", ["first", "last"])
def test_an_action_that_answered_no_staged_record_fails(tmp_path, action):
    project = _Project(tmp_path)
    assert project.run(a=["old 1", "old 2"]) == 0, project.said

    assert project.run(a=[f"bad for {action}"]) == 1, project.said

    assert project.answers(action) == []
    # A run that failed writes no table.
    assert project.table() == ["old 1", "old 2"]


@pytest.mark.parametrize("mode", ["online", "batch"])
def test_a_model_that_answered_no_staged_record_keeps_no_answer_of_before(tmp_path, mode):
    project = _Project(tmp_path)
    flow = tmp_path / "agent_workflow/w/agent_config/w.yml"
    flow.write_text(
        "name: w\ndescription: x\nactions:\n"
        "  - {name: first, intent: x, prompt: 'ASK {{ source.text }}', schema: {text: string},\n"
        "     model_vendor: openai, model_name: m, api_key: OPENAI_API_KEY, json_mode: true,\n"
        f"     run_mode: {mode}, context_scope: {{observe: [source.text]}}}}\n"
    )
    api = Provider(
        lambda body: next(
            text for text in ("bad", "old") if text in str(body["messages"]).split("ASK ")[1]
        ),
        lambda asked: "no JSON" if asked == "bad" else {"text": asked},
    )
    api.done = True
    threading.Thread(target=api.serve_forever, daemon=True).start()
    project.env = {
        "OPENAI_API_KEY": "not-used",
        "OPENAI_BASE_URL": f"http://127.0.0.1:{api.server_address[1]}",
    }
    try:
        assert project.run(a=["old 1", "old 2"]) == 0, project.said
        assert project.answers("first") == ["old", "old"]

        assert project.run(a=["bad 1", "bad 2"]) == 1, project.said
    finally:
        api.shutdown()
        api.server_close()

    stored = run_agac(tmp_path, "records", "-w", "w", "--action", "first").stdout
    assert [row["_state"] for row in json.loads(stored)] == ["failed", "failed"]
