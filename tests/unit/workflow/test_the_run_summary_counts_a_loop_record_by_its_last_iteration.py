"""The run summary counts a record of a loop by the last iteration that ran for it.

A record that failed its checks in one iteration and passed in a later one did not fail
them. Each action of the branch counts on its own, so a checked action that is not the
loop's `result` is still counted, and the loop name, which repeats the result, is not
counted twice.
"""

from __future__ import annotations

from types import SimpleNamespace

from agent_actions.record.reasons import EXPECTATIONS_FAILED
from agent_actions.storage.backend import DISPOSITION_SUCCESS
from agent_actions.workflow.execution_events import WorkflowEventLogger

LOOP = {"name": "round", "max_iterations": 3, "until": "check.passed == true", "result": "check"}


def _iteration(k: int, local: str) -> dict:
    return {
        "name": f"round_iter{k}__{local}",
        "_include": {"local_name": local, "loop": {**LOOP, "iteration": k}},
    }


PICK = {"name": "round", "kind": "tool", "_builtin": {"tool": "pick", "loop": LOOP}}
CONFIGS = {
    "spec": {"name": "spec"},
    **{c["name"]: c for k in (1, 2, 3) for c in (_iteration(k, "write"), _iteration(k, "check"))},
    "round": PICK,
    "publish": {"name": "publish"},
}


class _Store:
    def __init__(self, failed: dict[str, list[str]], ran: dict[str, list[str]]):
        self._failed, self._ran = failed, ran

    def get_disposition(self, name, *, disposition, snapshots):
        assert disposition == DISPOSITION_SUCCESS and snapshots is False
        return [
            {
                "record_id": record,
                "reason": EXPECTATIONS_FAILED if record in self._failed.get(name, []) else None,
            }
            for record in self._ran.get(name, [])
        ]


def _count(failed: dict[str, list[str]], ran: dict[str, list[str]]) -> int:
    runner = SimpleNamespace(action_configs=CONFIGS, storage_backend=_Store(failed, ran))
    executor = SimpleNamespace(deps=SimpleNamespace(action_runner=runner))
    services = SimpleNamespace(core=SimpleNamespace(action_executor=executor))
    logger = WorkflowEventLogger("wf", list(CONFIGS), SimpleNamespace(), services)
    return logger._records_that_failed_their_checks()


EVERY = ["a", "b", "c"]


def test_the_pick_of_the_test_is_a_loop_pick():
    from agent_actions.config.loops import is_loop_pick, loop_of

    assert is_loop_pick(PICK) and loop_of(_iteration(1, "write")) == {**LOOP, "iteration": 1}


def test_a_record_that_passed_in_a_later_iteration_is_not_counted():
    ran = {"round_iter1__write": EVERY, "round_iter2__write": ["b"], "round": EVERY}
    failed = {"round_iter1__write": ["b"]}

    assert _count(failed, ran) == 0


def test_a_checked_action_that_is_not_the_result_is_counted_by_its_last_iteration():
    ran = {
        "round_iter1__write": EVERY,
        "round_iter2__write": ["b", "c"],
        "round_iter3__write": ["c"],
        "round": EVERY,
    }
    failed = {
        "round_iter1__write": ["b", "c"],
        "round_iter2__write": ["c"],
        "round_iter3__write": ["c"],
    }

    assert _count(failed, ran) == 1


def test_the_loop_name_does_not_count_the_result_a_second_time():
    ran = {"round_iter1__check": EVERY, "round": EVERY}
    failed = {"round_iter1__check": ["a"], "round": ["a"]}

    assert _count(failed, ran) == 1


def test_an_action_outside_a_loop_counts_each_record_as_before():
    ran = {"spec": EVERY, "publish": EVERY}
    failed = {"spec": ["a"], "publish": ["a", "b"]}

    assert _count(failed, ran) == 3
