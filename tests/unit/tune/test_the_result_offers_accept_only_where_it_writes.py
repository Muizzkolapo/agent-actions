"""What ``agac tune`` prints at the end offers ``--accept`` only where it writes the prompt.

``--accept`` refuses a sandbox proposal, yet the result printed the command, with
``--sandbox``, for a sandbox tuning that scored better; and it named the mock's answers
model calls, where a sandbox tuning calls no model. It also refuses a proposal whose
prompt no single prompt_store block holds (``prompt_source`` null), yet the result
printed the command for it too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_actions.cli.tune import _print_result

SOURCE = {"file": "prompt_store/desk.md", "block": "Facts"}


def _proposal(*, sandbox: bool, verdict: str, prompt_source: dict | None = SOURCE) -> dict:
    return {
        "sandbox": sandbox,
        "verdict": verdict,
        "prompt_source": prompt_source,
        "best_round": 1,
        "rounds": [{"round": 0, "score": 0.5}, {"round": 1, "score": 0.75}],
        "holdout_check": {"current": {"score": 0.6}, "tuned": {"score": 0.8}},
        "calls": {"main": 6, "judge": 6, "total": 12},
    }


def _printed(capsys, proposal: dict) -> str:
    _print_result(proposal, Path("tune/facts"), "desk", "facts")
    return capsys.readouterr().out


def test_a_better_proposal_prints_the_accept_command(capsys):
    out = _printed(capsys, _proposal(sandbox=False, verdict="better"))

    assert "Model calls: 12 (main 6, judge 6)" in out
    assert "  agac tune -w desk -A facts --accept\n" in out


@pytest.mark.parametrize("verdict", ["better", "not_better", "unchanged"])
def test_a_sandbox_tuning_prints_mock_calls_and_no_accept_command(capsys, verdict):
    out = _printed(capsys, _proposal(sandbox=True, verdict=verdict))

    assert "Mock calls: 12 (main 6, judge 6)" in out
    assert "Model calls" not in out
    assert "agac tune -w desk -A facts --accept" not in out


def test_a_better_proposal_with_no_block_says_to_copy_the_prompt_by_hand(capsys):
    out = _printed(capsys, _proposal(sandbox=False, verdict="better", prompt_source=None))

    assert "agac tune -w desk -A facts --accept" not in out
    assert f"copy {Path('tune/facts') / 'prompt.txt'} into the prompt by hand" in out
