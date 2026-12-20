"""A tuning of a prompt that reads ``retrieve.<entry>`` finds the block that holds it.

The load writes ``retrieve.<entry>`` in the prompt as the name of the step it aliases. A
tuning compared that text with each prompt_store block, found none, and named no block:
``--accept`` refused a better proposal, and the proposal's files showed the step names.
A version (``score_1``) reads the entries of its action (``score``), and a block may name
a step itself (``<action>__<entry>``): it is found, and written, as it is.
"""

from __future__ import annotations

import pytest

from agent_actions.config.retrieve import _aliased_prompt, written_prompt
from agent_actions.llm.providers.tools.builtin import BUILTIN_KEY, RETRIEVE
from agent_actions.tune.loop import prompt_block, retrieve_entries
from agent_actions.tune.proposal import PromptSource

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

    assert retrieve_entries("facts", configs) == STEPS


def test_a_version_reads_the_retrieve_entries_of_its_action():
    configs = {
        "score__kb": _step("score", "kb"),
        "score_1": {"kind": "llm", "version_base_name": "score"},
        "score_2": {"kind": "llm", "version_base_name": "score"},
    }

    assert retrieve_entries("score_1", configs) == {"kb": "score__kb"}


def _store(tmp_path, block: str) -> None:
    (tmp_path / "prompt_store").mkdir()
    (tmp_path / "prompt_store" / "desk.md").write_text(
        "{prompt Facts}\n" + block + "\n{end_prompt}\n\n{prompt Other}\nHello.\n{end_prompt}\n",
        encoding="utf-8",
    )


def test_the_block_is_found_from_the_written_prompt(tmp_path):
    _store(tmp_path, BLOCK)
    loaded = _aliased_prompt(BLOCK, STEPS, "facts")

    source, written = prompt_block(tmp_path, loaded, STEPS)

    assert source == PromptSource("prompt_store/desk.md", "Facts")
    assert written_prompt(loaded, written) == BLOCK


def test_a_block_that_names_its_step_is_found_and_written_as_it_is(tmp_path):
    block = "Similar: {% for m in facts__similar.matches %}{{ m.id }} {% endfor %}"
    _store(tmp_path, block)

    source, written = prompt_block(tmp_path, block, STEPS)

    assert source == PromptSource("prompt_store/desk.md", "Facts")
    assert written_prompt(block, written) == block


def test_a_prompt_no_block_holds_is_written_with_its_retrieve_entries(tmp_path):
    _store(tmp_path, "Something else.")
    loaded = _aliased_prompt(BLOCK, STEPS, "facts")

    source, written = prompt_block(tmp_path, loaded, STEPS)

    assert source is None
    assert written_prompt(loaded, written) == BLOCK
