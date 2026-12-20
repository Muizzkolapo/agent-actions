"""A tuning of a prompt that reads ``retrieve.<entry>`` names its block, and can be accepted.

The sandbox template's ``ticket_facts`` reads ``retrieve.similar.matches``, which the load
writes as the step ``ticket_facts__similar``. The proposal named no block, so ``--accept``
refused it, and its prompts and diff showed the step name instead of what the block holds.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_actions.prompt.handler import PromptLoader
from tests._support.agac_cli import run_agac

WORKFLOW = "support_desk"
ACTION = "ticket_facts"
ENV = {"OPENAI_API_KEY": ""}
IO = Path("agent_workflow") / WORKFLOW / "agent_io"
STORE_FILE = Path("prompt_store") / f"{WORKFLOW}.md"


def _agac(project: Path, *args: str) -> str:
    result = run_agac(project, *args, env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


@pytest.fixture(scope="module")
def tuned(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("tune_retrieve")
    _agac(root, "init", "starter", "--template", "sandbox")
    project = root / "starter"
    _agac(project, "run", "-w", WORKFLOW, "--sandbox", "--wait")
    _agac(project, "tune", "-w", WORKFLOW, "-A", ACTION, "--sandbox", "--sample", "2")
    return project


def _block(project: Path) -> str:
    content = (project / STORE_FILE).read_text(encoding="utf-8")
    return PromptLoader.extract_prompt(content, "Ticket_Facts")


def test_the_proposal_names_the_block_and_reads_as_it_does(tuned):
    folder = tuned / IO / "sandbox" / "tune" / ACTION
    proposal = json.loads((folder / "proposal.json").read_text(encoding="utf-8"))

    assert proposal["prompt_source"] == {"file": str(STORE_FILE), "block": "Ticket_Facts"}
    assert proposal["current_prompt"] == _block(tuned)
    assert "retrieve.similar.matches" in proposal["tuned_prompt"]
    for written in (proposal["tuned_prompt"], (folder / "prompt.txt").read_text(encoding="utf-8")):
        assert f"{ACTION}__similar" not in written


def test_accept_writes_the_block_and_the_next_run_loads_it(tuned):
    sandboxed = tuned / IO / "sandbox" / "tune" / ACTION / "proposal.json"
    proposal = json.loads(sandboxed.read_text(encoding="utf-8"))
    won = proposal["current_prompt"] + "\nCopy the quote word for word."
    # A sandbox proposal is never accepted: the same proposal, as a real tuning that won.
    folder = tuned / IO / "tune" / ACTION
    folder.mkdir(parents=True)
    (folder / "proposal.json").write_text(
        json.dumps(proposal | {"sandbox": False, "verdict": "better", "tuned_prompt": won}),
        encoding="utf-8",
    )

    _agac(tuned, "tune", "-w", WORKFLOW, "-A", ACTION, "--accept")

    assert _block(tuned) == won
    _agac(tuned, "run", "-w", WORKFLOW, "--sandbox", "--rerun", ACTION)
