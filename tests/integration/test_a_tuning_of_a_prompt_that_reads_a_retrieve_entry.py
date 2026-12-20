"""A tuning of a prompt that reads ``retrieve.<entry>`` names its block, and can be accepted.

The sandbox template's ``ticket_facts`` reads ``retrieve.similar.matches``, which the load
writes as the step ``ticket_facts__similar``. The proposal named no block, so ``--accept``
refused it, and its prompts and diff showed the step name instead of what the block holds.
The test project also gives the versioned ``score`` an entry: its versions ``score_1`` and
``score_2`` read the steps of ``score``. And its ``Answer_Card`` block names its step
(``answer_card__help``) itself, which the proposal keeps as the block holds it.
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
CONFIG_FILE = Path("agent_workflow") / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
# Each tuned action: its block, the name the block reads the matches by, and the other name.
TUNED = [
    (ACTION, "Ticket_Facts", "retrieve.similar.matches", f"{ACTION}__similar"),
    ("score_1", "Score", "retrieve.kb.matches", "score__kb"),
    ("answer_card", "Answer_Card", "answer_card__help.matches", "retrieve.help"),
]


def _agac(project: Path, *args: str) -> str:
    result = run_agac(project, *args, env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new), encoding="utf-8")


@pytest.fixture(scope="module")
def tuned(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("tune_retrieve")
    _agac(root, "init", "starter", "--template", "sandbox")
    project = root / "starter"
    scope = "      observe: [read_ticket.text, read_ticket.priority, ticket_facts.category]\n"
    entry = "      retrieve:\n        kb: {from: help_center, query: read_ticket.text}\n"
    _edit(project / CONFIG_FILE, scope, scope + entry)
    _edit(
        project / STORE_FILE,
        "{{ read_ticket.text }}\n{end_prompt}\n\n{prompt Answer_Card}",
        "{{ read_ticket.text }}\nHelp: {% for m in retrieve.kb.matches %}{{ m.id }} {% endfor %}"
        "\n{end_prompt}\n\n{prompt Answer_Card}",
    )
    _edit(project / STORE_FILE, "retrieve.help.matches", "answer_card__help.matches")
    _agac(project, "run", "-w", WORKFLOW, "--sandbox", "--wait")
    for action, *_ in TUNED:
        _agac(project, "tune", "-w", WORKFLOW, "-A", action, "--sandbox", "--sample", "2")
    return project


def _block(project: Path, name: str) -> str:
    content = (project / STORE_FILE).read_text(encoding="utf-8")
    return PromptLoader.extract_prompt(content, name)


@pytest.mark.parametrize(("action", "block", "reads", "other"), TUNED)
def test_the_proposal_names_the_block_and_reads_as_it_does(tuned, action, block, reads, other):
    folder = tuned / IO / "sandbox" / "tune" / action
    proposal = json.loads((folder / "proposal.json").read_text(encoding="utf-8"))

    assert proposal["prompt_source"] == {"file": str(STORE_FILE), "block": block}
    assert proposal["current_prompt"] == _block(tuned, block)
    assert reads in proposal["tuned_prompt"]
    for written in (proposal["tuned_prompt"], (folder / "prompt.txt").read_text(encoding="utf-8")):
        assert other not in written


@pytest.mark.parametrize(("action", "block"), [(action, block) for action, block, *_ in TUNED])
def test_accept_writes_the_block_and_the_next_run_loads_it(tuned, action, block):
    sandboxed = tuned / IO / "sandbox" / "tune" / action / "proposal.json"
    proposal = json.loads(sandboxed.read_text(encoding="utf-8"))
    won = proposal["current_prompt"] + "\nAnswer in plain words."
    # A sandbox proposal is never accepted: the same proposal, as a real tuning that won.
    folder = tuned / IO / "tune" / action
    folder.mkdir(parents=True)
    (folder / "proposal.json").write_text(
        json.dumps(proposal | {"sandbox": False, "verdict": "better", "tuned_prompt": won}),
        encoding="utf-8",
    )

    _agac(tuned, "tune", "-w", WORKFLOW, "-A", action, "--accept")

    assert _block(tuned, block) == won
    _agac(tuned, "run", "-w", WORKFLOW, "--sandbox", "--rerun", action)
