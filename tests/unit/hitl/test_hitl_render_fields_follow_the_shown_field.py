"""A `render_fields` reference gives its mode to its own field only, wherever the page shows it.

The page guessed a shown field's action from its key: a bare key matched a reference to any
action, so a field of another action that shares the name took its mode, and a `_N` suffix
was read as a version, so a separate action `write_2` took the mode named for `write`. The
load accepted `vote_3.summary`, a name no shown field can match.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from agent_actions.errors import ConfigurationError
from agent_actions.input.context.normalizer import normalize_all_agent_configs
from agent_actions.output.response.expander_action_types import process_hitl_action
from agent_actions.processing.strategies.hitl import HITLStrategy
from agent_actions.processing.types import ProcessingContext


def _modes_sent(observe, render_fields, contents):
    agent_config = {
        "kind": "hitl",
        "granularity": "file",
        "hitl": {"instructions": "Check it", "render_fields": render_fields},
        "context_scope": {"observe": observe},
    }
    records = [{"source_guid": f"sg-{i}", "content": c} for i, c in enumerate(contents)]
    context = ProcessingContext(
        agent_config=agent_config, agent_name="review", source_data=records
    )
    with patch(
        "agent_actions.processing.strategies.hitl.run_dynamic_agent",
        return_value=({"hitl_status": "approved"}, True),
    ) as run:
        HITLStrategy().invoke(records, context)
    sent = run.call_args.kwargs
    return sent["agent_config"]["_hitl_field_modes"], sent["context"]


def test_a_reference_to_a_whole_observed_action_skips_the_other_actions_field_of_that_name():
    modes, shown = _modes_sent(
        ["source.*", "write.page"],
        {"source.page": "html"},
        [{"source": {"page": "<h1>S</h1>", "title": "T"}, "write": {"page": "**w**"}}],
    )

    assert shown == [{"source.page": "<h1>S</h1>", "title": "T", "page": "**w**"}]
    assert modes == [{"source.page": "html"}]


def test_a_reference_to_a_named_field_skips_a_field_of_that_name_from_a_whole_action():
    modes, shown = _modes_sent(
        ["write.*", "check.summary", "source.page"],
        {"write.summary": "code"},
        [{"write": {"summary": "x = 1"}, "check": {"summary": "**ok**"}, "source": {"page": "p"}}],
    )

    assert shown == [{"write.summary": "x = 1", "summary": "**ok**", "page": "p"}]
    assert modes == [{"write.summary": "code"}]


def test_an_action_named_like_a_version_is_its_own_action():
    modes, _ = _modes_sent(
        ["write.summary", "write_2.summary"],
        {"write.summary": "html"},
        [{"write": {"summary": "<b>a</b>"}, "write_2": {"summary": "**b**"}}],
    )

    assert modes == [{"write.summary": "html"}]


def test_a_bare_name_gives_its_mode_to_every_field_of_that_name():
    modes, _ = _modes_sent(
        ["write.*", "check.*"],
        {"summary": "text", "check.summary": "code"},
        [{"write": {"summary": "a"}, "check": {"summary": "b"}}],
    )

    assert modes == [{"write.summary": "text", "check.summary": "code"}]


def test_each_record_gets_the_modes_of_the_fields_it_shows():
    modes, _ = _modes_sent(
        ["write.*"],
        {"write.body": "html"},
        [{"write": {"body": "<p>1</p>"}}, {"write": {"note": "n"}}],
    )

    assert modes == [{"body": "html"}, {}]


def test_a_review_with_no_render_fields_sends_no_modes():
    agent_config = {"kind": "hitl", "granularity": "file", "hitl": {"instructions": "Check it"}}
    records = [{"source_guid": "sg-1", "content": {"write": {"body": "b"}}}]
    context = ProcessingContext(
        agent_config=agent_config, agent_name="review", source_data=records
    )
    with patch(
        "agent_actions.processing.strategies.hitl.run_dynamic_agent",
        return_value=({"hitl_status": "approved"}, True),
    ) as run:
        HITLStrategy().invoke(records, context)

    assert "_hitl_field_modes" not in run.call_args.kwargs["agent_config"]


def _configs(review_render_fields, *, versioned):
    configs = {
        "write_1": {"name": "write_1"},
        "write_2": {"name": "write_2"},
        "review": {
            "name": "review",
            "context_scope": {"observe": ["write.summary"]},
            "hitl": {"instructions": "Check it", "render_fields": review_render_fields},
        },
    }
    if versioned:
        for name in ("write_1", "write_2"):
            configs[name].update(is_versioned_agent=True, version_base_name="write")
    return configs


def test_a_reference_to_a_versioned_action_names_every_version_and_a_version_name_wins():
    configs = _configs(
        {"write.summary": "html", "write_2.summary": "code", "note": "text"}, versioned=True
    )

    normalize_all_agent_configs(configs)

    assert configs["review"]["context_scope"]["observe"] == ["write_1.summary", "write_2.summary"]
    assert configs["review"]["hitl"]["render_fields"] == {
        "write_1.summary": "html",
        "write_2.summary": "code",
        "note": "text",
    }


def test_a_reference_to_an_action_with_no_versions_stays_as_written():
    configs = _configs({"write.summary": "html"}, versioned=False)

    normalize_all_agent_configs(configs)

    assert configs["review"]["hitl"]["render_fields"] == {"write.summary": "html"}


@pytest.mark.parametrize("name", ["vote_3.summary", "vote_1.summary"])
def test_the_load_refuses_a_version_name_the_review_does_not_observe(name):
    action = {
        "name": "review",
        "kind": "hitl",
        "hitl": {"instructions": "Check it", "render_fields": {name: "html"}},
        "context_scope": {"observe": ["vote.*"]},
    }

    with pytest.raises(ConfigurationError, match=f"render_fields names '{name}'"):
        process_hitl_action({}, action, {})


def test_the_load_accepts_a_version_the_review_observes_by_its_own_name():
    action = {
        "name": "review",
        "kind": "hitl",
        "hitl": {"instructions": "Check it", "render_fields": {"vote_1.summary": "html"}},
        "context_scope": {"observe": ["vote_1.summary"]},
    }

    process_hitl_action({}, action, {})
