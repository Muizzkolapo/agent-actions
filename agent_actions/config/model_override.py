"""``agac run --model ACTION=MODEL``: the model of LLM actions for one run, not the YAML's."""

from __future__ import annotations

import logging
import shlex
from collections.abc import Iterable, Mapping
from typing import Any

from agent_actions.errors import ConfigurationError
from agent_actions.utils.constants import DEFAULT_ACTION_KIND

logger = logging.getLogger(__name__)

EVERY_LLM_ACTION = "*"


def parse_model_override(value: str) -> tuple[str, str]:
    """``ACTION=MODEL`` as ``(action, model)``; ValueError names what is wrong."""
    action, sep, model = value.partition("=")
    action, model = action.strip(), model.strip()
    if not sep or not action or not model:
        raise ValueError(
            f"'{value}' is not ACTION=MODEL; write it as classify=gpt-4o-mini, "
            f"or '{EVERY_LLM_ACTION}=gpt-4o-mini' for every LLM action"
        )
    return action, model


def parse_model_overrides(values: Iterable[str]) -> tuple[tuple[str, str], ...]:
    """Each ``ACTION=MODEL`` once; one action given two different models is refused."""
    chosen: dict[str, str] = {}
    for value in values:
        action, model = parse_model_override(value)
        if chosen.get(action, model) != model:
            raise ValueError(f"'{action}' is given two models: {chosen[action]} and {model}")
        chosen[action] = model
    return tuple(chosen.items())


def _is_llm(config: Mapping[str, Any] | None) -> bool:
    if config is None:
        return False
    kind = config.get("kind") or DEFAULT_ACTION_KIND
    return getattr(kind, "value", kind) == DEFAULT_ACTION_KIND


def _named_actions(name: str, action_configs: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The actions *name* stands for, as ``--rerun`` reads it: itself, each version, or
    each iteration of a loop."""
    from agent_actions.config.loops import loop_members
    from agent_actions.prompt.context.scope_inference import expand_version_base_names

    expanded = expand_version_base_names([name], list(action_configs))
    members = [m for n in expanded for m in (loop_members(n, action_configs) or [n])]
    return list(dict.fromkeys(members))


def apply_model_overrides(
    action_configs: Mapping[str, dict[str, Any]],
    overrides: Iterable[tuple[str, str]],
    workflow_name: str,
) -> dict[str, tuple[Any, str]]:
    """Set ``model_name`` of the LLM actions *overrides* name; return ``{action: (was, now)}``.

    ``*`` names every LLM action, a name that stands for several actions (a version base
    name, a loop) names each LLM one of them, and an exact action name wins over both.
    A name that reaches no LLM action is refused, before any config is changed.
    """
    llm_actions = [name for name, config in action_configs.items() if _is_llm(config)]
    ranked: list[tuple[int, list[str], str]] = []
    unknown: list[str] = []
    for name, model in overrides:
        if name == EVERY_LLM_ACTION:
            ranked.append((0, llm_actions, model))
            if not llm_actions:
                unknown.append(name)
            continue
        targets = [
            a for a in _named_actions(name, action_configs) if _is_llm(action_configs.get(a))
        ]
        if not targets:
            unknown.append(name)
            continue
        # A loop is named by its pick, an action too, but it stands for its iterations.
        one_action = targets == [name]
        ranked.append((2 if one_action else 1, targets, model))
    if unknown:
        quoted = ", ".join(f"'{name}'" for name in unknown)
        verb = "names no LLM action" if len(unknown) == 1 else "name no LLM action"
        raise ConfigurationError(
            f"--model: {quoted} {verb} of {workflow_name}. "
            f"LLM actions: {', '.join(llm_actions) or 'none'}",
            context={
                "unknown": unknown,
                "workflow": workflow_name,
                "hint": "Name an LLM action, a versioned action or a loop as the config "
                f"writes it, or '{EVERY_LLM_ACTION}' for every LLM action",
            },
        )
    chosen: dict[str, str] = {}
    for _, targets, model in sorted(ranked, key=lambda entry: entry[0]):
        chosen.update(dict.fromkeys(targets, model))
    applied: dict[str, tuple[Any, str]] = {}
    for action, model in chosen.items():
        config = action_configs[action]
        applied[action] = (config.get("model_name"), model)
        config["model_name"] = model
    for action, (was, now) in applied.items():
        logger.info("--model: %s answers with %s this run (its config sets %s)", action, now, was)
    return applied


def default_label(overrides: Iterable[tuple[str, str]]) -> str:
    """The run label of a run that overrides models and was given no ``--label``."""
    return "model " + ",".join(f"{action}={model}" for action, model in overrides)


def model_flags(overrides: Iterable[tuple[str, str]]) -> str:
    """The ``--model`` flags of *overrides* for a printed command, each with a leading space."""
    return "".join(f" --model {shlex.quote(f'{action}={model}')}" for action, model in overrides)
