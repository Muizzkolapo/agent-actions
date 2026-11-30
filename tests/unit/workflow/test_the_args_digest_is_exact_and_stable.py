"""The `args_hash` digest names an edit exactly when the tool would receive something else,
and it is the same in every process."""

import datetime
import subprocess
import sys
from pathlib import Path

from agent_actions.workflow.executor import _compute_args_hash

REPO = Path(__file__).resolve().parents[3]


def _digest(args):
    return _compute_args_hash({"args": args})


def test_the_type_of_a_dict_key_is_part_of_the_digest():
    assert _digest({"m": {1: "a"}}) != _digest({"m": {"1": "a"}})
    assert _digest({"m": {True: "a"}}) != _digest({"m": {"True": "a"}})
    day = datetime.date(2024, 1, 2)
    assert _digest({"m": {day: "a"}}) != _digest({"m": {"2024-01-02": "a"}})


def test_a_date_does_not_digest_like_a_dict_that_spells_it():
    day = datetime.date(2024, 1, 2)
    assert _digest({"since": day}) != _digest({"since": {"type": "date", "value": "2024-01-02"}})


def test_a_set_digests_alike_in_every_process():
    code = (
        "from agent_actions.workflow.executor import _compute_args_hash;"
        "print(_compute_args_hash({'args': {'tags': {'alpha', 'beta', 'gamma', 'delta', 'eps'}}}))"
    )
    digests = {
        subprocess.run(
            [sys.executable, "-c", code],
            env={"PYTHONHASHSEED": seed, "PYTHONPATH": str(REPO)},
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for seed in ("1", "2", "3", "4")
    }

    assert len(digests) == 1


def test_a_date_in_a_list_does_not_digest_like_its_text():
    assert _digest({"d": [datetime.date(2024, 1, 2)]}) != _digest({"d": ["2024-01-02"]})


def test_empty_args_digest_as_no_args():
    assert _digest({}) == _digest(None) == ""
