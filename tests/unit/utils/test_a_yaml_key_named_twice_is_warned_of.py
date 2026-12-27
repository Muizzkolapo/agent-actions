"""A YAML file that names a key twice is read as PyYAML reads it, and a warning names the key."""

import pytest
import yaml

from agent_actions.logging.core.manager import get_manager
from agent_actions.utils.repeated_keys import load_yaml

TWICE = "a: 1\nb:\n  - {x: 1, y: 2, x: 3}\n'a': 2\n"
MERGED = "base: &b {x: 1, y: 2}\nmore: &m\n  <<: *b\n  x: 2\nlast:\n  <<: *m\n  y: 3\nagain: *m\n"


@pytest.mark.parametrize("text", [TWICE, MERGED, "1: a\n'1': b\n", "", "- a\n- a\n"])
def test_the_values_are_those_of_pyyaml(text: str) -> None:
    assert load_yaml(text, "f.yml") == yaml.safe_load(text)


def test_each_repeated_key_is_named_with_its_line_and_a_merged_key_is_none(caplog) -> None:
    with get_manager().context(correlation_id="yaml-places"):
        for text in (TWICE, MERGED, "1: a\n'1': b\n"):
            load_yaml(text, "f.yml")

    assert [record.args[1:3] for record in caplog.records] == [('"a"', 4), ('"x"', 3)]


def test_a_run_says_it_once(caplog) -> None:
    with get_manager().context(correlation_id="yaml-twice"):
        for _ in range(2):
            load_yaml("guard: 1\nguard: 2\n", "w.yml")

    assert [record.getMessage() for record in caplog.records] == [
        'w.yml has the key "guard" more than once in one mapping (line 2). The last value '
        "counts, and the others are not read. Give each key of a mapping once."
    ]
