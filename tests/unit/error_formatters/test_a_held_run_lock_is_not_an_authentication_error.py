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


def test_a_held_run_lock_wrapped_in_another_error_reads_the_same():
    try:
        try:
            raise _held(14013)
        except RunInProgressError as held:
            raise RuntimeError("The check could not start") from held
    except RuntimeError as wrapped:
        said = format_user_error(wrapped)

    assert "Authentication" not in said


NOT_A_STATUS = [
    "The call for 14013 failed",
    "The call for port 24037 failed",
    "Record 9ce4b8c8-8717-5fdc-b7b9-c403f4291a2e could not be rendered",
    "The call timed out after 12.403s",
    "The tool needs v1.401 or later",
    "Action 'write' failed: 403 words, expected at most 200",
    "Template error at line 401",
    "Wrote 401 records to /tmp/pytest-403/project",
]


@pytest.mark.parametrize("message", NOT_A_STATUS)
def test_a_number_that_is_not_an_http_status_is_not_an_authentication_error(message):
    assert "Authentication" not in format_user_error(RuntimeError(message))


A_STATUS = [
    "The provider answered HTTP 401",
    "HTTP/1.1 403 Forbidden",
    "Error code: 401 - {'error': {'message': 'Incorrect key provided'}}",
    "Client error '403 Forbidden' for url 'https://api.example.com/v1/chat'",
    "The request failed with status code 403",
    "status_code=401",
    "status: 403",
]


@pytest.mark.parametrize("message", A_STATUS)
def test_an_http_status_401_or_403_is_still_an_authentication_error(message):
    assert "Authentication" in format_user_error(RuntimeError(message))


def test_a_framework_error_no_provider_call_caused_holds_no_http_status():
    from agent_actions.errors import ConfigurationError, VendorAPIError

    refused = ConfigurationError("The loader stopped with error 403 at step 2")
    answered = VendorAPIError("The provider answered with status 403")

    assert "Authentication" not in format_user_error(refused)
    assert "Authentication" in format_user_error(answered)
