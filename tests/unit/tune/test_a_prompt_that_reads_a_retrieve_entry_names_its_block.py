"""A tuning of a prompt that reads ``retrieve.<entry>`` finds the block that holds it.

The load writes ``retrieve.<entry>`` in the prompt as the name of the step it aliases. A
tuning compared that text with each prompt_store block, found none, and named no block:
``--accept`` refused a better proposal, and the proposal's files showed the step names.
"""

from __future__ import annotations

import pytest

from agent_actions.config.retrieve import (
    _aliased_prompt,
    retrieve_steps_of,
    written_prompt,
)
from agent_actions.llm.providers.tools.builtin import BUILTIN_KEY, RETRIEVE
from agent_actions.tune.proposal import PromptSource, find_prompt_source

STEPS = {"similar": "facts__similar", "help": "facts__help"}
BLOCK = (
    "Ticket {{ source.ticket_id }}\n"
    "Similar: {% for m in retrieve.similar.matches %}{{ m.id }} {% endfor %}\n"
    "Help: {{ retrieve.help.matches[0].text if retrieve.help.matches else 'none' }}\n"
    "Literal: {{ 'retrieve.similar' }} and {{ 'facts__similar' }}\n"
    "{% raw %}{{ facts__similar.matches }}{% endraw %} {# retrieve.help #}"
)


def _step(action: str, entry: str) -> dict:
    return {"kind": "tool", BUILTIN_KEY: {"tool": RETRIEVE, "action": action, "entry": entry}}


def test_the_written_prompt_is_the_block_the_load_aliased():
    loaded = _aliased_prompt(BLOCK, STEPS, "facts")

    assert "facts__similar.matches" in loaded and "retrieve.similar.matches" not in loaded
    assert written_prompt(loaded, STEPS) == BLOCK


@pytest.mark.parametrize(
    "kept",
    [
        "{{ 'facts__similar' }}",
        "{% raw %}{{ facts__similar.matches }}{% endraw %}",
        "{# facts__similar #}",
        "facts__similar outside a tag",
        "{{ facts__similarity.score }}",
    ],
)
def test_a_step_name_in_a_string_raw_block_comment_or_plain_text_is_kept(kept):
    assert written_prompt(kept, STEPS) == kept


def test_an_action_without_entries_keeps_its_prompt():
    assert written_prompt("{{ facts__similar.matches }}", {}) == "{{ facts__similar.matches }}"


def test_the_steps_are_the_retrieve_entries_of_the_action_only():
    configs = {
        "facts": {"kind": "llm"},
        "facts__similar": _step("facts", "similar"),
        "facts__help": _step("facts", "help"),
        "reply__similar": _step("reply", "similar"),
        "facts__notes": {"kind": "tool"},
    }

    assert retrieve_steps_of("facts", configs) == STEPS


def test_the_block_is_found_from_the_written_prompt(tmp_path):
    (tmp_path / "prompt_store").mkdir()
    (tmp_path / "prompt_store" / "desk.md").write_text(
        "{prompt Facts}\n" + BLOCK + "\n{end_prompt}\n\n{prompt Other}\nHello.\n{end_prompt}\n",
        encoding="utf-8",
    )
    loaded = _aliased_prompt(BLOCK, STEPS, "facts")

    assert find_prompt_source(tmp_path, loaded) is None
    assert find_prompt_source(tmp_path, written_prompt(loaded, STEPS)) == PromptSource(
        "prompt_store/desk.md", "Facts"
    )
