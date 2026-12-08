"""A refusal for a held run lock keeps its words, whatever the holder's pid is.

The message names the pid of the holder. The authentication formatter looked for "401"
and "403" anywhere in a message, so a pid such as 14013 turned "another run is in
progress" into an authentication error that asked for an API key.
"""

from __future__ import annotations

import pytest

from agent_actions.errors import RunInProgressError
from agent_actions.logging.errors import format_user_error


def _held(pid: int) -> RunInProgressError:
    return RunInProgressError(
        f"Another run of workflow 'w' is in progress (pid {pid}). "
        "Wait for it to finish or stop it, then run again.",
        context={"workflow": "w", "pid": pid},
    )


@pytest.mark.parametrize("pid", [401, 403, 4013, 14013, 24037, 5120])
def test_a_held_run_lock_reads_as_a_run_in_progress(pid):
    said = format_user_error(_held(pid))

    assert "is in progress" in said
    assert "Authentication" not in said


@pytest.mark.parametrize("number", ["14013", "port 24037", "record 4010"])
def test_the_digits_of_a_longer_number_are_not_a_status_code(number):
    said = format_user_error(RuntimeError(f"The call for {number} failed"))

    assert "Authentication" not in said


@pytest.mark.parametrize("status", ["HTTP 401", "status 403: forbidden", "(401)"])
def test_a_status_code_on_its_own_is_still_an_authentication_error(status):
    said = format_user_error(RuntimeError(f"The provider answered {status}"))

    assert "Authentication" in said
