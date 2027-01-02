"""The results of a finished batch are read again later when the provider cannot be reached now.

Its records are not failed: `agac retry` would send them again, and the answers that the
provider holds would be paid for twice.
"""

from __future__ import annotations

from contextlib import suppress

import httpx
import pytest

from agent_actions.errors import ProcessingError
from tests.integration.test_a_quota_answer_in_a_batch_result_stops_the_run import (
    FILES,
    _action,
    _failures,
    _sent,
)


class _ServerError(Exception):
    status_code = 503


def _lost_connection() -> Exception:
    error = Exception("Connection error.")
    error.__cause__ = httpx.ReadError("reset")
    return error


@pytest.mark.parametrize("error", [_lost_connection(), _ServerError("overloaded")])
def test_the_next_run_reads_the_batch_and_sends_nothing(tmp_path, error):
    action = _action(tmp_path)
    download = action.provider.retrieve_results

    def not_now(batch_id, output_directory=None):
        if action.provider.names[batch_id] == "page2.json":
            raise error
        return download(batch_id, output_directory)

    action.provider.retrieve_results = not_now
    action.run(FILES)

    assert _failures(action) == []
    assert action.held("page1.json") == ["processed:a1@batch-1"]

    action.provider.retrieve_results = download
    action.run(FILES)

    assert _sent(action) == [["a1"], ["b1"]]
    assert action.held("page2.json") == ["processed:b1@batch-2"]


def test_a_batch_that_the_provider_kept_nothing_of_fails_its_records(tmp_path):
    action = _action(tmp_path)

    def nothing(batch_id, output_directory=None):
        raise ValueError("the provider kept no result of it")

    action.provider.retrieve_results = nothing

    with suppress(ProcessingError):
        action.run(FILES)

    assert len(_failures(action)) == 2
