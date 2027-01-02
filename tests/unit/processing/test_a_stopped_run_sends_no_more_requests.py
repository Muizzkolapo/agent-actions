"""A run that stops sends nothing more for the records in flight.

It waited for each of them to end: every repair round, judge vote and retry that the record
still needed was sent, and paid for, after Ctrl-C.
"""

import contextvars
import threading
import time
from unittest.mock import patch

import pytest

from agent_actions.errors import RateLimitError
from agent_actions.llm.realtime.services.invocation import ClientInvocationService
from agent_actions.processing.recovery.retry import RetryService
from agent_actions.processing.recovery.run_stop import RunStopping, stop_flag


class _Client:
    sent = 0

    @classmethod
    def invoke(cls, *_):
        cls.sent += 1
        return [{"word": "one"}]


def _ask():
    return ClientInvocationService.invoke_client("openai", {}, "p", "c", None, "record")


@pytest.fixture(autouse=True)
def client():
    _Client.sent = 0
    with patch(
        "agent_actions.llm.realtime.services.invocation._resolve_client", return_value=_Client
    ):
        yield


def test_a_request_goes_out_until_the_run_stops():
    with stop_flag() as stopping:
        in_flight = contextvars.copy_context()
        assert in_flight.run(_ask) == [{"word": "one"}]
        stopping.set()
        with pytest.raises(RunStopping):
            in_flight.run(_ask)
    assert _Client.sent == 1
    assert _ask() == [{"word": "one"}]


def test_a_retry_does_not_wait_out_its_time_when_the_run_stops():
    def limited():
        raise RateLimitError("slow down", context={"retry_after": 30})

    with stop_flag() as stopping:
        threading.Timer(0.1, stopping.set).start()
        began = time.monotonic()
        with pytest.raises(RunStopping):
            RetryService(max_attempts=3).execute(limited)
    assert time.monotonic() - began < 10
