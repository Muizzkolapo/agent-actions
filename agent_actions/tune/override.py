"""What a tuning run changes in the workflow it loads, held for the config pipeline.

``agac tune`` answers a sample of records in a copy of the store. Each such run loads
the workflow through the normal pipeline; ``tuning_run`` holds what to change on the
way: the prompt under test, the repair policy, the judge's votes, and the actions to
keep (the tuned action and what it reads, so nothing that reads it runs).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TuneOverride:
    action: str
    prompt: str
    keep: frozenset[str]
    repair: bool = False
    judge_votes: int | None = None


_override: TuneOverride | None = None


@contextmanager
def tuning_run(override: TuneOverride) -> Iterator[None]:
    global _override
    previous = _override
    _override = override
    try:
        yield
    finally:
        _override = previous


def current() -> TuneOverride | None:
    return _override


def keep_only(user_agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The actions a tuning run loads: the tuned one and the ones it reads from."""
    if _override is None:
        return user_agents
    return [agent for agent in user_agents if agent.get("agent_type") in _override.keep]


def apply(action_configs: dict[str, dict[str, Any]]) -> None:
    """Put the prompt under test, the repair policy and the judge's votes on the action."""
    if _override is None:
        return
    config = action_configs[_override.action]
    config["prompt"] = _override.prompt
    # A tuning reads its answers at once, also for an action that runs as a batch.
    config["run_mode"] = "online"
    expect = config.get("expect")
    if not isinstance(expect, dict):
        return
    expect = dict(expect)
    expect.pop("judge_mode", None)
    if _override.repair:
        expect.setdefault("repair", "auto")
    else:
        # A scoring run reads the first answer: repair would hide what the prompt did.
        expect.update(repair="none", structural="retry", on_exhausted="return_last")
    if _override.judge_votes is not None and isinstance(expect.get("expectations"), list):
        expect["expectations"] = [
            _with_votes(rule, _override.judge_votes) for rule in expect["expectations"]
        ]
    config["expect"] = expect


def _with_votes(rule: Any, votes: int) -> Any:
    if not isinstance(rule, dict) or rule.get("type") != "llm_judge":
        return rule
    params = dict(rule.get("params") or {})
    params["votes"] = max(int(params.get("votes", 1)), votes)
    return {**rule, "params": params}
