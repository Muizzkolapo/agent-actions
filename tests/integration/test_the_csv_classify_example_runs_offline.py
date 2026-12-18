"""The csv_classify example: an LLM over each row of a CSV file, with checks, offline.

`agac sandbox check` runs the workflow with the mock and sandbox.yml: each CSV row is one
record, retry heals a rate limit, repair heals a short reply, and the guard skips the two
spam rows. The chaos preset completes too. The tool writes the CSV table of a sandbox run
to its own folder, so it never replaces the table of a real run. The table keeps every
column of the CSV file and lists the rules that an answer still fails.
"""

from __future__ import annotations

import csv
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
    return root


def _table(project: Path) -> list[dict[str, str]]:
    path = project / "output" / "sandbox" / "messages_classified.csv"
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_sandbox_check_holds_and_the_table_has_one_row_per_csv_row(project):
    result = run_agac(project, "sandbox", "check", "-w", WORKFLOW)
    assert result.returncode == 0, result.stdout + result.stderr

    rows = _table(project)
    assert list(rows[0]) == [
        *("id", "channel", "message"),
        *("category", "urgency", "summary", "reply", "failed_checks"),
    ]
    assert [row["id"] for row in rows] == [f"M-{n:02d}" for n in range(1, 21)]
    spam = [row for row in rows if row["category"] == "spam"]
    assert [row["id"] for row in spam] == ["M-07", "M-15"]
    assert all(not row["reply"] for row in spam)
    assert all(row["reply"] for row in rows if row["category"] != "spam")
    assert not (project / "output" / "messages_classified.csv").exists()


def test_the_chaos_preset_completes(project):
    result = run_agac(
        project, "run", "-w", WORKFLOW, "-u", "tools", "--sandbox", "--scenario", "chaos"
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]
    assert "SANDBOX scenario chaos:" in output
    assert len(_table(project)) == 20


def test_failed_checks_lists_the_rules_that_an_answer_still_fails(project):
    scenario = project / "broken_labels.yml"
    scenario.write_text(
        "seed: 1\n"
        "actions:\n"
        "  classify_message:\n"
        "    break_rules: {rules: [accepted_values], rate: 1.0, heal_on_attempt: 9}\n"
    )
    result = run_agac(
        project, "run", "-w", WORKFLOW, "-u", "tools", "--sandbox", "--scenario", str(scenario)
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]

    rows = _table(project)
    assert len(rows) == 20
    assert {row["failed_checks"] for row in rows} == {"known_category, known_urgency"}


def test_the_table_takes_its_columns_from_the_csv_file(project):
    staging = project / "agent_workflow" / WORKFLOW / "agent_io" / "staging"
    (staging / "messages.csv").unlink()
    (staging / "tickets.csv").write_text(
        "id,channel,customer,message\n"
        'T-2,chat,Ana,"I cannot log in since this morning."\n'
        'T-1,email,Ben,"How do I share a notebook with my team?"\n'
    )
    (project / "sandbox.yml").unlink()
    result = run_agac(project, "run", "-w", WORKFLOW, "-u", "tools", "--sandbox")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]

    rows = _table(project)
    assert list(rows[0])[:4] == ["id", "channel", "customer", "message"]
    assert [(row["id"], row["customer"]) for row in rows] == [("T-1", "Ben"), ("T-2", "Ana")]
