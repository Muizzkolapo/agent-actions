"""The run summary counts a record of a loop by the last iteration that ran for it.

A record that failed its checks in one iteration and passed in a later one did not fail
them. Each action of the branch counts on its own, and so does each variant of a
versioned one. A checked action that is not the loop's `result` is still counted, and
the loop name, which repeats the result, is not counted twice. The configs are the ones
the load makes of a `- loop:` entry.
"""

from __future__ import annotations

from types import SimpleNamespace

from agent_actions.config.loops import is_loop_pick, loop_of
from agent_actions.record.reasons import EXPECTATIONS_FAILED
from agent_actions.storage.backend import DISPOSITION_SUCCESS
from agent_actions.workflow.execution_events import WorkflowEventLogger
from tests.unit.config.test_a_loop_entry_is_unrolled_and_checked_at_load import _expanded


def _configs(versions_of: str | None = None) -> dict[str, dict]:
    """The actions of the expanded loop; *versions_of* names a branch action with two variants."""
    configs: dict[str, dict] = {}
    for action in _expanded()["actions"]:
        local = (action.get("_include") or {}).get("local_name")
        versioned = versions_of is not None and local == versions_of
        names = [f"{action['name']}_{n}" for n in (1, 2)] if versioned else []
        for name in names or [action["name"]]:
            configs[name] = {**action, "name": name}
    return configs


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


def _count(failed: dict[str, list[str]], ran: dict[str, list[str]], configs=None) -> int:
    """The count, with *ran* the records that hold a success row of each action."""
    configs = configs or _configs()
    assert set(failed) | set(ran) <= set(configs), (
        "the test names an action the load does not make"
    )
    runner = SimpleNamespace(action_configs=configs, storage_backend=_Store(failed, ran))
    executor = SimpleNamespace(deps=SimpleNamespace(action_runner=runner))
    services = SimpleNamespace(core=SimpleNamespace(action_executor=executor))
    logger = WorkflowEventLogger("wf", list(configs), SimpleNamespace(), services)
    return logger._records_that_failed_their_checks()


EVERY = ["a", "b", "c"]


def test_the_load_marks_the_iterations_and_the_pick_as_the_count_reads_them():
    configs = _configs()

    assert is_loop_pick(configs["round"])
    assert loop_of(configs["round_iter2__write"])["iteration"] == 2
    assert loop_of(configs["spec"]) is None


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


def test_a_record_with_no_answer_in_a_later_iteration_counts_by_the_last_one_it_holds():
    """Record b failed its checks in iteration 1 and holds no success row of iteration 2."""
    ran = {"round_iter1__write": EVERY, "round_iter2__write": []}
    failed = {"round_iter1__write": ["b"]}

    assert _count(failed, ran) == 1


def test_each_variant_of_a_versioned_action_counts_on_its_own():
    configs = _configs(versions_of="write")
    ran = {"round_iter1__write_1": EVERY, "round_iter1__write_2": EVERY}

    assert _count({"round_iter1__write_2": ["a"]}, ran, configs) == 1
    assert _count({"round_iter1__write_1": ["a"]}, ran, configs) == 1
    both = {"round_iter1__write_1": ["a"], "round_iter1__write_2": ["a"]}
    assert _count(both, ran, configs) == 2


def test_the_loop_name_does_not_count_the_result_a_second_time():
    ran = {"round_iter1__check": EVERY, "round": EVERY}
    failed = {"round_iter1__check": ["a"], "round": ["a"]}

    assert _count(failed, ran) == 1


def test_an_action_outside_a_loop_counts_each_record_as_before():
    assert _count({"spec": ["a", "b"]}, {"spec": EVERY}) == 2
