"""An `llm_judge` rule on an action that runs on a declared `endpoints:` endpoint.

An endpoint runs with structured output only, so the judge asks it for a verdict object.
The stub server passes one row, fails one and answers the third in prose, which is no verdict.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

WORKFLOW = "judged"
CONFIG = f"""name: {WORKFLOW}
description: "a writer whose answers a model judges"
version: "0.1.0"
defaults:
  json_mode: true
  granularity: Record
  run_mode: online
  model_vendor: lab
  model_name: writer
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: reply
    intent: "Reply to each message"
    schema: reply
    prompt: ${WORKFLOW}.Reply
    context_scope: {{ observe: [source.message] }}
    expect:
      repair: none
      expectations:
        - id: polite
          type: llm_judge
          field: text
          params: {{ rule: "The reply is polite.", model: judge }}
"""


class _Model(FakeEndpoint):
    def answer(self, body: Any, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
        asked = "\n".join(str(m.get("content") or "") for m in body["messages"])
        row = next(name for name in ("kind", "rude", "prose") if name in asked)
        said = json.dumps({"text": row})
        if body["model"] == "judge":
            verdict = json.dumps({"passed": row == "kind", "reason": "read it"})
            said = "I would rather not say." if row == "prose" else verdict
        return 200, {
            "id": "stub",
            "object": "chat.completion",
            "created": 0,
            "model": body["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": said},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }


@pytest.fixture
def model() -> Iterator[_Model]:
    with _Model() as endpoint:
        yield endpoint


def _project(root: Path) -> Path:
    files = {
        "agent_actions.yml": "schema_path: schema\n"
        "endpoints:\n  lab:\n    url: ${LAB_URL}\n    auth: none\n",
        f"prompt_store/{WORKFLOW}.md": "{prompt Reply}\nReply: {{ source.message }}\n"
        "{end_prompt}\n",
        f"schema/{WORKFLOW}/reply.yml": "name: reply\nfields:\n"
        "  - { id: text, type: string, required: true }\n",
        f"agent_workflow/{WORKFLOW}/agent_config/{WORKFLOW}.yml": CONFIG,
        f"agent_workflow/{WORKFLOW}/agent_io/staging/rows.json": json.dumps(
            [{"message": message} for message in ("kind", "rude", "prose")]
        ),
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_the_judge_asks_the_endpoint_for_a_verdict_object_and_reads_it(tmp_path, model):
    root = _project(tmp_path)

    result = run_agac(root, "run", "-w", WORKFLOW, env={"LAB_URL": model.base_url})

    said = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, said
    assert "reply 3 records in" in said and "2 records failed their checks" in said
    judged = [r["body"] for r in model.requests if (r["body"] or {}).get("model") == "judge"]
    assert len(judged) == 3
    for body in judged:
        asked = body["response_format"]["json_schema"]["schema"]
        assert set(asked["properties"]) == {"passed", "reason"}
