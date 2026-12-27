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


def _agac_json(root: Path, command: str, *args: str) -> str:
    return run_agac(root, command, "-w", "facts", "--sandbox", *args).stdout


def _votes(root: Path, field: str) -> int:
    done = run_agac(root, "records", "-w", "facts", "-A", "vote", "--sandbox", "--field", field)
    return sum(value is not None for value in json.loads(done.stdout or "[]"))


@pytest.mark.parametrize("failed", ["judge_1", "judge_2", "judge_3"])
def test_the_vote_goes_on_without_the_failed_version_and_a_retry_repairs_it(root, failed):
    scenario = (root / "sandbox.yml").read_text()
    (root / "sandbox.yml").write_text(scenario.replace("judge_2", failed))
    code, said = _agac(root, "run")
    assert code == 3, said
    assert "Could not align versions" not in said
    assert _votes(root, "content.vote.winner") == 3
    assert _votes(root, f"content.{failed}.verdict") == 2

    (root / "sandbox.yml").unlink()
    code, said = _agac(root, "retry")
    assert code == 0, said
    assert _votes(root, "content.vote.winner") == _votes(root, f"content.{failed}.verdict") == 3


@pytest.mark.parametrize("failed_at_score", ["one", "two"])
def test_a_retry_that_starts_beside_the_vote_answers_it_again_too(root, failed_at_score):
    """`score` fails first and `vote` does not read it, but the retry repairs `judge_2` as well."""
    score = (
        "  - name: score\n    intent: Score a page\n    schema: { points: string }\n"
        '    context_scope: { observe: [source.text] }\n    prompt: "Score {{ source.text }}"\n'
    )
    config = root / "agent_workflow/facts/agent_config/facts.yml"
    # With an action that reads it, `score` runs before the judges, so the retry starts there.
    report = (
        "  - name: report\n    intent: Report\n    dependencies: [score]\n"
        "    schema: { line: string }\n    context_scope: { observe: [score.points] }\n"
        '    prompt: "Report {{ score.points }}"\n'
    )
    config.write_text(CONFIG + score + report)
    with (root / "sandbox.yml").open("a") as scenario:
        scenario.write(
            f"  - match: {{ source.text: {failed_at_score} }}\n"
            "    actions: { score: { error: server_error } }\n"
        )
    code, said = _agac(root, "run")
    assert (code, _votes(root, "content.judge_2.verdict")) == (3, 2), said

    (root / "sandbox.yml").unlink()
    code, said = _agac(root, "retry")
    assert code == 0, said
    assert "From action: score" in said
    stored = json.loads(_agac_json(root, "records", "-A", "judge_1"))
    record = next(r for r in stored if r["content"]["source"]["text"] == "one")
    asked = ("-A", "vote", "--run", "all", "--count", "--record", record["source_guid"])
    assert _agac_json(root, "traces", *asked).strip() == "2"
