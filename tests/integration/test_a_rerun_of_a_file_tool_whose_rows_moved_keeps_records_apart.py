"""A `--rerun` of a File fan-out tool that inserts rows keeps every record apart below.

The tool writes one row per key. The rerun writes the same keys again and a new key in
the middle, so the rows after it move. A row written again as it was keeps its stored
identity, and with it the correlation id of its stored position; the new row takes that
position. The two rows must not share a correlation id: the loop result below groups
records by it, and would give one record the result of the other and lose the other.
Tools only, in a sandbox run: no model is called.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "fan_rerun"
QUESTIONS = [{"question_id": f"q{n}", "text": f"question {n}"} for n in range(3)]

CONFIG = """name: fan_rerun
description: "Fan out per question, then a 2-iteration loop per key"
version: "0.1"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: ollama_local
  model_name: mock
  data_source: { type: local, folder: ./staging, file_type: [json] }
actions:
  - name: place
    kind: tool
    impl: place
    intent: Read the question
    schema: { question_id: string }
    context_scope: { observe: [source.question_id] }
  - name: fan_out
    kind: tool
    impl: fan_out
    granularity: File
    intent: One record per key
    schema: { question_id: string, key: string }
    dependencies: [place]
    context_scope: { observe: [place.question_id] }
  - name: lookup
    kind: tool
    impl: lookup
    intent: Copy the key
    schema: { key: string }
    dependencies: [fan_out]
    context_scope: { observe: [fan_out.key] }
  - loop: round
    include: key_round
    max_iterations: 2
    inputs: { item: lookup }
    feedback: { prior: check }
    until: check.ok == true
    result: check
"""

BRANCH = """branch: key_round
description: Check one key
inputs:
  item: one key record
  prior: the check of the previous round
outputs: [check]
actions:
  - name: check
    kind: tool
    impl: check
    intent: Check the key
    schema: { ok: boolean, key: string, round: integer }
    dependencies: [item]
    context_scope: { observe: [item.key, prior.round] }
"""

TOOLS = '''import os
from typing import Any

from agent_actions import udf_tool
from agent_actions.config.schema import Granularity
from agent_actions.utils.udf_management.registry import FileUDFResult


@udf_tool()
def place(data: dict[str, Any]) -> dict[str, Any]:
    return {"question_id": (data.get("source") or {}).get("question_id")}


@udf_tool(granularity=Granularity.FILE)
def fan_out(data: list[dict]) -> FileUDFResult:
    """Four keys per question; INSERT adds one key in the middle of each."""
    outputs = []
    for i, item in enumerate(data):
        content = item.get("content", item)
        place = content.get("place")
        qid = place.get("question_id") if isinstance(place, dict) else None
        qid = qid or content.get("place.question_id") or content.get("question_id")
        keys = [f"{qid}.k{k}" for k in range(4)]
        if os.environ.get("INSERT"):
            keys[2:2] = [f"{qid}.new"]
        outputs.extend({"source_index": i, "data": {"question_id": qid, "key": key}}
                       for key in keys)
    return FileUDFResult(outputs=outputs)


@udf_tool()
def lookup(data: dict[str, Any]) -> dict[str, Any]:
    return {"key": (data.get("fan_out") or {}).get("key")}


@udf_tool()
def check(data: dict[str, Any]) -> dict[str, Any]:
    """Every key fails round 1, so every record runs both iterations."""
    rnd = int((data.get("prior") or {}).get("round") or 0) + 1
    return {"ok": rnd >= 2, "key": (data.get("item") or {}).get("key"), "round": rnd}
'''


def _make(root: Path) -> Path:
    workflow_dir = root / "agent_workflow" / WORKFLOW
    (workflow_dir / "agent_config").mkdir(parents=True)
    (workflow_dir / "agent_io" / "staging").mkdir(parents=True)
    (root / "branches").mkdir()
    (root / "schema").mkdir()
    (root / "tools" / WORKFLOW).mkdir(parents=True)
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: mock, model_vendor: ollama_local}\n"
        "schema_path: schema\ntool_path: [tools]\n"
    )
    (workflow_dir / "agent_config" / f"{WORKFLOW}.yml").write_text(CONFIG)
    (workflow_dir / "agent_io" / "staging" / "questions.json").write_text(json.dumps(QUESTIONS))
    (root / "branches" / "key_round.yml").write_text(BRANCH)
    (root / "tools" / WORKFLOW / "fan_tools.py").write_text(TOOLS)
    return root


def _agac(root: Path, *args: str, insert: bool = False) -> str:
    result = run_agac(
        root, *args, "-w", WORKFLOW, "--sandbox", env={"INSERT": "1" if insert else ""}
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _records(root: Path, action: str) -> list[dict]:
    return json.loads(_agac(root, "records", "-A", action))


@pytest.fixture(scope="module")
def rerun(tmp_path_factory) -> Path:
    root = _make(tmp_path_factory.mktemp("fan_rerun") / "project")
    _agac(root, "run", "--fresh")
    _agac(root, "run", "--rerun", "fan_out", insert=True)
    return root


def test_the_rerun_wrote_the_new_keys_and_kept_the_old_ones(rerun):
    keys = sorted(row["content"]["fan_out"]["key"] for row in _records(rerun, "fan_out"))

    assert keys == sorted(
        f"{q['question_id']}.{k}" for q in QUESTIONS for k in ("k0", "k1", "new", "k2", "k3")
    )


def test_no_two_rows_of_the_fan_out_share_a_correlation_id(rerun):
    rows = _records(rerun, "fan_out")
    shared = {
        cid: n for cid, n in Counter(r["version_correlation_id"] for r in rows).items() if n > 1
    }

    assert shared == {}


def test_each_record_holds_the_loop_result_of_its_own_key(rerun):
    lookup = _records(rerun, "lookup")
    results = _records(rerun, "round")

    assert len(results) == len(lookup) == 5 * len(QUESTIONS)
    assert [
        (r["content"]["lookup"]["key"], r["content"]["round"]["key"])
        for r in results
        if r["content"]["lookup"]["key"] != r["content"]["round"]["key"]
    ] == []
