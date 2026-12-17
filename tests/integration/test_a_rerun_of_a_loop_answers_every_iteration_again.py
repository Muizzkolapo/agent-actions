"""``agac run --rerun <loop>`` answers every iteration of the loop and the loop again.

The workflow is the one of ``test_a_loop_runs_a_branch_again_for_a_record_that_fails``: the
loop ``round`` runs ``write`` and the tool ``check`` up to 3 times. After a run, the test
changes the code of ``check``, so each line that ``check`` logs shows which code answered.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_actions.cli.exit_codes import EXIT_SUCCESS
from tests.integration.test_a_loop_runs_a_branch_again_for_a_record_that_fails import (
    WORKFLOW,
    _agac,
    _calls,
    _project,
    _round,
    _run_to_the_end,
)

CALLS = "calls.log"


def _change_the_check(root: Path) -> None:
    """Edit the tool inside the loop, and forget what the first run logged."""
    tools = root / "tools" / WORKFLOW / "flow_tools.py"
    text = tools.read_text()
    assert text.count('_log("check:"') == 1
    tools.write_text(text.replace('_log("check:"', '_log("check-v2:"'))
    (root / CALLS).unlink()


def _ran(root: Path, prefix: str) -> list[str]:
    return sorted(call for call in _calls(root) if call.startswith(prefix))


@pytest.mark.parametrize("run_mode", ["online", "batch"])
def test_a_rerun_of_the_loop_runs_the_changed_tool_in_every_iteration(tmp_path, run_mode):
    root = _project(tmp_path, run_mode, {"early": 1, "late": 2})
    _run_to_the_end(root, "--fresh")
    _change_the_check(root)

    _run_to_the_end(root, "--rerun", "round")

    assert _ran(root, "check") == ["check-v2:early:1", "check-v2:late:1", "check-v2:late:2"]
    assert _ran(root, "publish:") == ["publish:early", "publish:late"]
    by_topic = _round(root)
    assert (by_topic["early"]["tries"], by_topic["late"]["tries"]) == (1, 2)


def test_a_filtered_rerun_of_the_loop_names_the_action_to_give(tmp_path):
    root = _project(tmp_path, "online", {"early": 1, "late": 2})
    _run_to_the_end(root, "--fresh")
    _change_the_check(root)

    code, output = _agac(root, "run", "--rerun", "round", "--where", 'spec.topic == "late"')

    assert code != EXIT_SUCCESS, output
    assert "'round' is a loop" in output
    assert "--rerun round_iter1__write" in output
    assert _calls(root) == []


def test_the_named_action_reruns_every_iteration_for_the_chosen_records(tmp_path):
    root = _project(tmp_path, "online", {"early": 1, "late": 2})
    _run_to_the_end(root, "--fresh")
    _change_the_check(root)

    code, output = _agac(
        root, "run", "--rerun", "round_iter1__write", "--where", 'spec.topic == "late"'
    )

    assert code == EXIT_SUCCESS, output
    assert _ran(root, "check") == ["check-v2:late:1", "check-v2:late:2"]
    assert _ran(root, "publish:") == ["publish:late"]
    assert _round(root)["late"]["tries"] == 2
