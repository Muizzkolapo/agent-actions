"""`agac tune --sandbox` runs the whole loop offline on the csv_classify example.

The mock's answers do not depend on the prompt, so no rewrite can help: the loop runs
its rounds with the rule-based tuner, keeps the current prompt, and `--accept` refuses
any sandbox proposal. What it proves is the wiring: the sandbox scenario's rule break reaches the
tuning (cut to the actions it loads), and the tool that reads the tuned action, which
writes the CSV table, never runs.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "csv_classify"
WORKFLOW = "csv_classify"
_RUN_OUTPUT = shutil.ignore_patterns("store", "target", "sandbox", ".agac", "*.db", "output")


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / WORKFLOW
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    result = run_agac(root, "run", "-w", WORKFLOW, "-u", "tools", "--sandbox", "--wait")
    assert result.returncode == 0, result.stdout + result.stderr
    return root


def _digests(root: Path) -> dict[str, str]:
    io = root / "agent_workflow" / WORKFLOW / "agent_io"
    files = [
        io / "store" / f"{WORKFLOW}.sandbox.db",
        io / "sandbox" / ".agent_status.json",
        root / "output" / "sandbox" / "messages_classified.csv",
    ]
    return {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def test_a_sandbox_tuning_runs_its_rounds_and_keeps_the_current_prompt(project):
    before = _digests(project)
    prompts = (project / "prompt_store" / f"{WORKFLOW}.md").read_text()

    result = run_agac(project, "tune", "-w", WORKFLOW, "-A", "draft_reply", "--sandbox")
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert "round 0 (current prompt): sample score 0.000" in output
    assert "round 1: sample score 0.000 (added 1 rule line(s))" in output
    assert "No rewrite beat the current prompt on the sample" in output
    folder = (
        project / "agent_workflow" / WORKFLOW / "agent_io" / "sandbox" / "tune" / "draft_reply"
    )
    proposal = json.loads((folder / "proposal.json").read_text())
    assert proposal["verdict"] == "unchanged"
    assert proposal["sandbox"] is True
    assert proposal["stopped"] == "no_gain"
    scenario = (folder / "runs" / "sample" / "scenario.yml").read_text()
    assert "draft_reply" in scenario and "classify_message" in scenario
    assert "write_table" not in scenario
    assert sorted(p.name for p in (folder / "runs").iterdir()) == ["sample"]
    logs = {p.name for p in (folder / "runs" / "sample").glob("*.log")}
    assert {"round-0.log", "round-1.log"} <= logs
    assert _digests(project) == before
    assert (project / "prompt_store" / f"{WORKFLOW}.md").read_text() == prompts

    accepted = run_agac(
        project, "tune", "-w", WORKFLOW, "-A", "draft_reply", "--accept", "--sandbox"
    )
    assert accepted.returncode == 1
    assert "comes from a sandbox tuning" in accepted.stdout + accepted.stderr


def test_gold_that_can_check_nothing_is_refused_and_a_record_it_does_not_know_is_named(project):
    """An unknown field was a miss with every prompt; labels of an unknown record were left
    out, and the score was then of the rules alone."""
    records = run_agac(
        project, "records", "-w", WORKFLOW, "-A", "classify_message", "--sandbox"
    ).stdout
    first = json.loads(records)[0]
    known = first["source_guid"]
    field = next(name for name in first["content"]["classify_message"] if name != "expect")
    file = project / "gold.json"

    def tune(gold: dict) -> tuple[int, str]:
        file.write_text(json.dumps(gold))
        done = run_agac(
            project, "tune", "-w", WORKFLOW, "-A", "classify_message", "--sandbox",
            "--dry-run", "--sample", "2", "--holdout", "2", "--gold", str(file),
        )  # fmt: skip
        return done.returncode, " ".join((done.stdout + done.stderr).split())

    code, said = tune({known: {"catgory": "billing"}})
    assert code == 1
    assert "--gold gives a value for catgory, which 'classify_message' does not have" in said
    code, said = tune({"M-404": {field: "x"}})
    assert code == 1
    assert "--gold names no record that 'classify_message' answered in the last run" in said
    code, said = tune({known: {field: "x"}, "M-404": {field: "x"}})
    assert code == 0, said
    assert "answered no record named M-404 in the last run; its labels are not used" in said


def test_a_tool_action_is_refused(project):
    result = run_agac(project, "tune", "-w", WORKFLOW, "-A", "write_table", "--sandbox")

    assert result.returncode == 1
    assert "'write_table' is a tool action" in result.stdout + result.stderr


def test_a_dry_run_counts_the_answers_of_the_mock_as_mock_calls(project):
    result = run_agac(
        project, "tune", "-w", WORKFLOW, "-A", "draft_reply", "--sandbox", "--dry-run"
    )
    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert " mock calls: " in output and "0 by the tuner." in output
    assert "model calls" not in output
