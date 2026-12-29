"""Two records with the same value and other grounding texts each get a verdict of their own.

The verdict cache served the second record the verdict that the judge gave on the first
one's text: a wrong answer passed, and the run said nothing.
"""

import json
import threading

import pytest

from agent_actions.cli.exit_codes import EXIT_PAUSED
from tests._support.agac_cli import run_agac
from tests._support.chat_and_batch_provider import Provider

FLOW = """\
name: w
description: "An answer that a judge checks against its article"
version: "1.0.0"
defaults:
  json_mode: true
  model_vendor: openai
  model_name: m
  api_key: OPENAI_API_KEY
  run_mode: {mode}
actions:
  - name: article
    kind: tool
    impl: article
    intent: "Carry the article"
    schema: {{body: string}}
    context_scope: {{observe: [source.body]}}
  - name: answer
    dependencies: [article]
    intent: "Answer from the article"
    schema: {{open: string}}
    prompt: "Is the shop open? {{{{ article.body }}}}"
    context_scope: {{observe: [article.body]}}
    expect:
      repair: none
      expectations:
        - id: grounded
          type: llm_judge
          field: open
          params: {{rule: "The article says so", context: [article.body]}}
"""
TOOL = """\
from agent_actions import udf_tool

@udf_tool()
def article(data):
    return {"body": data["source"]["body"]}
"""
BODIES = {"The shop is open.": True, "The shop is closed.": False, "The shop is open. ": True}


@pytest.mark.parametrize("mode", ["online", "batch"])
def test_a_verdict_is_given_on_the_record_s_own_context(tmp_path, monkeypatch, mode):
    provider = Provider(
        lambda body: "\n".join(str(message["content"]) for message in body["messages"]),
        lambda asked: (
            {"passed": "shop is open" in asked, "reason": "r"}
            if "Value under test" in asked
            else {"open": "yes"}
        ),
    )
    provider.done = True
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{provider.server_address[1]}")
    monkeypatch.setenv("OPENAI_API_KEY", "not-used")
    flow = tmp_path / "agent_workflow" / "w"
    for path, text in {
        tmp_path / "agent_actions.yml": "schema_path: schema\ntool_path: [tools]\n",
        tmp_path / "tools" / "t.py": TOOL,
        flow / "agent_config" / "w.yml": FLOW.format(mode=mode),
        flow / "agent_io" / "staging" / "a.json": json.dumps([{"body": b} for b in BODIES]),
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    try:
        for _ in range(4):
            done = run_agac(tmp_path, "run", "-w", "w")
            if done.returncode != EXIT_PAUSED:
                break
        records = run_agac(tmp_path, "records", "-w", "w", "-A", "answer")
    finally:
        provider.shutdown()
        provider.server_close()

    assert done.returncode == 0, done.stdout + done.stderr
    verdicts = {
        row["content"]["article"]["body"]: row["content"]["answer"]["expect"]["overall_pass"]
        for row in json.loads(records.stdout)
    }
    assert verdicts == BODIES
