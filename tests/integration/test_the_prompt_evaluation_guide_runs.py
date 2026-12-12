"""The prompt evaluation guide's project loads, runs in the sandbox and reports each model.

The project is ``fixtures/prompt_evaluation``. Every file of it is shown, word for word,
in a code block of ``guides/prompt-evaluation.md``, so the guide cannot drift from what
this test runs.
"""

import json
import re
import shutil
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

FIXTURE = Path(__file__).parent / "fixtures" / "prompt_evaluation"
GUIDE = (
    Path(__file__).resolve().parents[2]
    / "docs.agent-actions"
    / "docs"
    / "guides"
    / "prompt-evaluation.md"
)
WORKFLOW = "answer_eval"
VERSIONS = ["write_answer_1", "write_answer_2", "write_answer_3"]
RULES = {"answered", "short", "no_hedging", "accurate", "grounded", "clear"}
MODELS = {"gpt-6-luna", "claude-haiku-5-5", "gemini-3.8-flash"}
_FENCE = re.compile(r"^```[a-z]*\n(.*?)^```", re.S | re.M)


def _project_files() -> list[Path]:
    """The project's own files: not what a run writes into it (output, stores, logs, cache)."""
    return sorted(
        path
        for path in FIXTURE.rglob("*")
        if path.is_file()
        and not {"__pycache__", "artefact", "templates"} & set(path.parts)
        and not ("agent_io" in path.parts and "staging" not in path.parts)
    )


@pytest.mark.parametrize("path", _project_files(), ids=lambda path: str(path.relative_to(FIXTURE)))
def test_the_guide_shows_each_file_as_the_project_holds_it(path):
    blocks = _FENCE.findall(GUIDE.read_text(encoding="utf-8"))
    relative = str(path.relative_to(FIXTURE))
    assert path.read_text(encoding="utf-8") in blocks, f"the guide does not show {relative}"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)
    root = tmp_path / "project"
    shutil.copytree(FIXTURE, root)
    return root


def _ok(result) -> str:
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    return result.stdout


def test_the_sandbox_run_reports_every_rule_for_every_model_and_picks_a_winner(project):
    _ok(run_agac(project, "inspect", "-w", WORKFLOW))
    _ok(run_agac(project, "run", "-w", WORKFLOW, "--sandbox"))

    report = json.loads(
        _ok(run_agac(project, "expect", "report", "-w", WORKFLOW, "--sandbox", "--json"))
    )
    actions = {entry["action"]: entry for entry in report["actions"]}
    assert sorted(actions) == VERSIONS
    for version in VERSIONS:
        assert actions[version]["records_total"] == 3
        assert {rule["id"] for rule in actions[version]["rules"]} == RULES
    judged = [
        rule
        for entry in actions.values()
        for rule in entry["rules"]
        if rule["type"] == "llm_judge"
    ]
    assert any(rule["failed"] for rule in judged), "the scenario fails no judge call"

    winners = json.loads(
        _ok(
            run_agac(
                project,
                "records",
                "-w",
                WORKFLOW,
                "--sandbox",
                "-A",
                "pick_best",
                "--field",
                "content.pick_best.best_model",
            )
        )
    )
    assert len(winners) == 3
    assert set(winners) <= MODELS


def test_step_8_diffs_a_prompt_change_across_two_runs(project):
    _ok(run_agac(project, "run", "-w", WORKFLOW, "--sandbox", "--label", "baseline"))
    prompts = project / "prompt_store" / "eval.md"
    old = "Answer the question from the source text only."
    prompts.write_text(prompts.read_text().replace(old, "Answer from the source text only."))
    _ok(run_agac(project, "run", "-w", WORKFLOW, "--sandbox", "--rerun", "write_answer_2"))

    report = json.loads(
        _ok(
            run_agac(
                project,
                "traces",
                "-w",
                WORKFLOW,
                "--sandbox",
                "-A",
                "write_answer_2",
                "--diff",
                "previous",
                "current",
                "--json",
            )
        )
    )

    assert report["a"]["label"] == "baseline"
    assert report["summary"]["pairs"] == report["summary"]["prompt_changed"] == 3
    for pair in report["pairs"]:
        assert f"-{old} If the text does not answer it, say so." in pair["prompt_diff"]
