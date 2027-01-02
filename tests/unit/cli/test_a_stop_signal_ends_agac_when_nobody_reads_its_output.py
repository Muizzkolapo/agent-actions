"""SIGTERM stops agac also when the reader of its stderr is gone.

A supervisor that dies leaves a closed pipe. A handler that raised `BrokenPipeError` from
there would look like a network fault to the provider call it interrupts, and the client
would send the batch again.
"""

from __future__ import annotations

import os
import signal
from unittest.mock import MagicMock

import pytest

from agent_actions.cli.main import CLI


def test_a_closed_stderr_does_not_stop_the_exit(monkeypatch):
    read, write = os.pipe()
    os.close(read)
    cli = CLI.__new__(CLI)
    cli.logger = MagicMock()
    with os.fdopen(write, "w", buffering=1) as closed:
        monkeypatch.setattr("sys.stderr", closed)
        with pytest.raises(SystemExit) as stopped:
            cli._handle_termination(signal.SIGTERM, None)
        monkeypatch.undo()
        # What the pipe refused stays buffered: the close must not raise it here.
        os.dup2(os.open(os.devnull, os.O_WRONLY), write)
    assert stopped.value.code == 130


def test_a_signal_sent_twice_for_one_key_press_is_one_signal(monkeypatch):
    left = MagicMock()
    monkeypatch.setattr("agent_actions.cli.main.os._exit", left)
    cli = CLI.__new__(CLI)
    with pytest.raises(SystemExit):
        cli._handle_termination(signal.SIGINT, None)

    cli._handle_termination(signal.SIGINT, None)
    left.assert_not_called()

    cli._stopping_since -= 1
    with pytest.raises(SystemExit):
        cli._handle_termination(signal.SIGINT, None)
    left.assert_called_once_with(130)
