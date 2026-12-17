"""``agent_actions.is_sandbox_run()`` tells a tool whether the command runs with ``--sandbox``."""

import agent_actions
from agent_actions.config.sandbox import sandbox_mode


def test_it_is_exported_from_the_package():
    assert "is_sandbox_run" in agent_actions.__all__
    from agent_actions import is_sandbox_run

    assert callable(is_sandbox_run)


def test_it_follows_the_sandbox_mode_and_comes_back_after_it():
    assert agent_actions.is_sandbox_run() is False
    with sandbox_mode(True):
        assert agent_actions.is_sandbox_run() is True
        with sandbox_mode(False):
            assert agent_actions.is_sandbox_run() is False
        assert agent_actions.is_sandbox_run() is True
    assert agent_actions.is_sandbox_run() is False
