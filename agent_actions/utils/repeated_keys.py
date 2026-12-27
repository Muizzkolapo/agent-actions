"""JSON and YAML that name one key twice: the last value counts, and a warning names the key."""

import json
import logging
from typing import Any

import yaml

from agent_actions.logging.core.manager import get_manager
from agent_actions.logging.once import first_in_this_run
from agent_actions.utils import deep_json
from agent_actions.utils.terminal_text import printable

logger = logging.getLogger(__name__)

_NAMED = 5
_KEY_LENGTH = 60


def loads_file(text: str | bytes, name: str) -> Any:
    """``deep_json.loads`` of an input; *name* is how a warning calls it."""
    repeated: dict[str, None] = {}
    loaded = deep_json.loads(text, repeated)
    if repeated and first_in_this_run("repeated key of a file", name):
        logger.warning(
            "%s has the key %s more than once in one object. The last value counts, and the "
            "others are not read. Give each key of an object once.",
            name,
            _names(repeated),
        )
    return loaded


def loads_answer(text: str) -> Any:
    """``json.loads`` of a model's answer, for the action at work."""
    repeated: dict[str, None] = {}
    loaded = json.loads(text, object_pairs_hook=deep_json.last_of_equal_keys(repeated))
    action = str(get_manager().get_context("action_name") or "")
    if repeated and first_in_this_run("repeated key of an answer", action):
        logger.warning(
            "An answer%s has the key %s more than once in one object. The last value counts, "
            "and the others are lost. Ask in the prompt or the schema for a list, or for a "
            "name of its own for each value.",
            f" of action '{action}'" if action else "",
            _names(repeated),
        )
    return loaded


def load_yaml(text: str | bytes, name: str, path: str | None = None) -> Any:
    """``yaml.safe_load`` of a file that a person writes. A warning calls it *name*, and a
    parse error *path*."""
    loader = _Loader(text)
    loader.name = path or name
    try:
        loaded = loader.get_single_data()
    finally:
        loader.dispose()
    for key, line in loader.repeated:
        if first_in_this_run("repeated key of a file", name, key, str(line)):
            logger.warning(
                "%s has the key %s more than once in one mapping (line %d). The last value "
                "counts, and the others are not read. Give each key of a mapping once.",
                name,
                _names({key: None}),
                line,
            )
    return loaded


class _Loader(yaml.SafeLoader):
    """What ``yaml.safe_load`` reads, with the line of each key that a mapping repeats."""

    def __init__(self, stream: str | bytes) -> None:
        super().__init__(stream)
        self.repeated: dict[tuple[str, int], None] = {}
        self._judged: set[int] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        # Before the keys of a `<<` join them: a mapping may set those again. One that an
        # alias names comes here once more, with them.
        seen = set()
        for key, _ in () if id(node) in self._judged else node.value:
            if isinstance(key, yaml.ScalarNode) and key.tag != "tag:yaml.org,2002:merge":
                if (key.tag, key.value) in seen:
                    self.repeated[key.value, key.start_mark.line + 1] = None
                seen.add((key.tag, key.value))
        self._judged.add(id(node))
        super().flatten_mapping(node)


def _names(repeated: dict[str, None]) -> str:
    named = [
        f'"{printable(key[:_KEY_LENGTH])}{"..." if len(key) > _KEY_LENGTH else ""}"'
        for key in list(repeated)[:_NAMED]
    ]
    more = len(repeated) - len(named)
    return ", ".join(named) + (f" and {more} more" if more else "")
