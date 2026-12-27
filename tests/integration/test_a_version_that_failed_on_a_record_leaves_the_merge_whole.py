"""One version fails on one record: the merge goes on without it, and a retry repairs it."""

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

CONFIG = """name: facts
description: Three judges and one vote
version: "1.0.0"
defaults: { model_vendor: openai, model_name: m, api_key: OPENAI_API_KEY }
actions:
  - name: judge
    intent: Judge a page
    versions: { range: [1, 3] }
    schema: { verdict: string }
    context_scope: { observe: [source.text] }
    prompt: "Keep or drop? {{ source.text }}"
  - name: vote
    intent: Count the verdicts
    dependencies: [judge]
    version_consumption: { source: judge, pattern: merge }
    schema: { winner: string }
    context_scope: { observe: [judge.*] }
    prompt: "Which verdict wins? {{ judge_1 }} {{ judge_2 }} {{ judge_3 }}"
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    flow = tmp_path / "agent_workflow" / "facts"
    (flow / "agent_config").mkdir(parents=True)
    (flow / "agent_io" / "staging").mkdir(parents=True)
    (tmp_path / "agent_actions.yml").write_text("project_name: demo\nschema_path: schema\n")
    (flow / "agent_config" / "facts.yml").write_text(CONFIG)
    rows = [{"text": text} for text in ("one", "two", "three")]
    (flow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(rows))
    (tmp_path / "sandbox.yml").write_text(
        "records:\n  - match: { source.text: one }\n"
        "    actions: { judge_2: { error: server_error } }\n"
    )
    return tmp_path


def _agac(root: Path, *args: str) -> tuple[int, str]:
    done = run_agac(root, args[0], "-w", "facts", "--sandbox", *args[1:])
    return done.returncode, done.stdout + done.stderr


def _votes(root: Path, field: str) -> int:
    done = run_agac(root, "records", "-w", "facts", "-A", "vote", "--sandbox", "--field", field)
    return sum(value is not None for value in json.loads(done.stdout or "[]"))


def test_the_vote_goes_on_without_the_failed_version_and_a_retry_repairs_it(root):
    code, said = _agac(root, "run")
    assert code == 3, said
    assert "Could not align versions" not in said
    assert _votes(root, "content.vote.winner") == 3
    assert _votes(root, "content.judge_2.verdict") == 2

    (root / "sandbox.yml").unlink()
    code, said = _agac(root, "retry")
    assert code == 0, said
    assert _votes(root, "content.vote.winner") == _votes(root, "content.judge_2.verdict") == 3
