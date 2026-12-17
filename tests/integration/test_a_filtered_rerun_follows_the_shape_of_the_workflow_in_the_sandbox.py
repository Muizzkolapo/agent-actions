"""A filtered rerun runs the action it names and what reads it, whatever the action is.

The sandbox template uses each feature once: a guard, a retrieve entry, versions and their
merge, a loop, a router with three branches and a join, a golden check, and a HITL action as
the last step.
The three high-priority tickets are answered again from each kind of action, offline, and
only the actions that read the named one run, on those tickets alone.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "support_desk"
ENV = {"OPENAI_API_KEY": ""}
HIGH_PRIORITY = 'source.priority == "high"'
RAN = re.compile(r"✓ (\w+)\s+(\d+) records?")

# The three high-priority tickets pass their reply check in round 1, so round 2 runs on none.
LOOP = {
    "reply_round_iter1__draft_reply": 3,
    "reply_round_iter1__check_reply": 3,
    "reply_round_iter2__draft_reply": 0,
    "reply_round_iter2__check_reply": 0,
}
# One ticket is a billing ticket, two are engineering tickets.
DESKS = {"billing_team": 1, "engineering_team": 2, "support_team": 0, "assigned": 3}
AFTER_DECIDE = {"decide": 3, "tag_reply": 3, "golden_check": 3, "approve_reply": 3}
AFTER_THE_CARD = {"check_card": 3, **LOOP, "reply_round": 3, **AFTER_DECIDE}


@pytest.fixture(scope="module")
def finished(tmp_path_factory) -> Path:
    """The template, run once in the sandbox to its end."""
    root = tmp_path_factory.mktemp("sandbox_rerun")
    created = run_agac(root, "init", "starter", "--template", "sandbox", env=ENV)
    assert created.returncode == 0, created.stdout + created.stderr
    project = root / "starter"
    first = run_agac(project, "run", "-w", WORKFLOW, "--sandbox", "--wait", env=ENV)
    assert first.returncode == 0, first.stdout + first.stderr
    return project


@pytest.fixture
def project(finished: Path, tmp_path: Path) -> Path:
    import shutil

    copy = tmp_path / "starter"
    shutil.copytree(finished, copy)
    return copy


def _rerun(project: Path, action: str, *flags: str):
    return run_agac(
        project,
        "run",
        "-w",
        WORKFLOW,
        "--sandbox",
        "--rerun",
        action,
        "--where",
        HIGH_PRIORITY,
        *flags,
        env=ENV,
    )


@pytest.mark.parametrize(
    ("action", "ran"),
    [
        # The retrieve step of answer_card has the dependencies of answer_card, so it reads
        # ticket_facts. The retrieve step of ticket_facts reads only read_ticket: it keeps
        # its matches.
        (
            "ticket_facts",
            {
                "ticket_facts": 3,
                "check_facts": 3,
                "score_1": 3,
                "score_2": 3,
                "merge_scores": 3,
                "answer_card__help": 3,
                "answer_card": 3,
                **AFTER_THE_CARD,
                "by_desk": 3,
                **DESKS,
            },
        ),
        # A versioned action is named as the config writes it, and each version runs.
        ("score", {"score_1": 3, "score_2": 3, "merge_scores": 3, **AFTER_DECIDE}),
        ("score_1", {"score_1": 3, "merge_scores": 3, **AFTER_DECIDE}),
        ("answer_card", {"answer_card": 3, **AFTER_THE_CARD}),
        # A loop is named by the action that starts its first round: each round runs.
        ("reply_round_iter1__draft_reply", {**LOOP, "reply_round": 3, **AFTER_DECIDE}),
        # A router: its three branches, the join, and what reads the join.
        ("by_desk", {"by_desk": 3, **DESKS, **AFTER_DECIDE}),
        # One branch holds two of the three tickets.
        (
            "engineering_team",
            {
                "engineering_team": 2,
                "assigned": 2,
                "decide": 2,
                "approve_reply": 2,
                "golden_check": 2,
                "tag_reply": 2,
            },
        ),
        # The HITL step is the last action: it reads tag_reply and golden_check.
        ("tag_reply", {"tag_reply": 3, "approve_reply": 3}),
        ("golden_check", {"golden_check": 3, "approve_reply": 3}),
        ("approve_reply", {"approve_reply": 3}),
    ],
)
def test_only_the_named_action_and_what_reads_it_run_on_the_matching_tickets(project, action, ran):
    result = _rerun(project, action, "--wait")

    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]
    assert {name: int(count) for name, count in RAN.findall(output)} == ran, output[-3000:]


def test_a_filtered_rerun_of_a_loop_names_the_action_that_starts_it(project):
    result = _rerun(project, "reply_round", "--wait")

    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode != 0, output[-3000:]
    assert "'reply_round' is a loop" in output
    assert "--rerun reply_round_iter1__draft_reply" in output
    assert not RAN.findall(output)


def test_a_filtered_rerun_of_an_action_does_not_search_again(project):
    result = _rerun(project, "answer_card", "--wait")

    output = result.stdout + result.stderr
    assert result.returncode == 0, output[-3000:]
    ran = dict(RAN.findall(output))
    assert ran["answer_card"] == "3"
    # Its retrieve step keeps its matches: name the step to search again.
    assert "answer_card__help" not in ran


def test_the_rerun_reads_and_writes_the_sandbox_output_only(project):
    result = _rerun(project, "ticket_facts", "--wait")

    assert result.returncode == 0, result.stdout + result.stderr
    io_dir = project / "agent_workflow" / WORKFLOW / "agent_io"
    assert not (io_dir / "store" / f"{WORKFLOW}.db").exists()
    assert not (io_dir / ".agent_status.json").exists()


def test_a_dry_run_counts_the_tickets_and_runs_nothing(project):
    result = _rerun(project, "ticket_facts", "--dry-run")

    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, output
    assert "3 of 12 record(s) of 'ticket_facts' match; the other 9 keep their answers" in output
    assert not RAN.findall(output)
