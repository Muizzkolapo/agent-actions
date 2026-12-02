"""`hitl.render_fields` names how the review page shows a field (as markdown, as HTML in a
sandboxed frame, as code or as plain text), and `hitl.preview_mode` the view it opens in.

A reviewer of formatted output saw HTML turned into markdown and code passed through the
markdown renderer, so they could not judge the output as its end user would see it.
"""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

from agent_actions.config.schema import HitlConfig
from agent_actions.errors import ConfigurationError
from agent_actions.llm.providers.hitl.client import HitlClient
from agent_actions.llm.providers.hitl.server import HitlServer
from agent_actions.output.response.expander_action_types import process_hitl_action

TEMPLATE = (
    Path(__file__).resolve().parents[3]
    / "agent_actions/llm/providers/hitl/templates/approval.html"
)


def _review(render_fields, observe):
    return {
        "name": "review",
        "kind": "hitl",
        "hitl": {"instructions": "Check it", "render_fields": render_fields},
        "context_scope": {"observe": observe},
    }


def test_each_mode_and_both_views_are_accepted():
    config = HitlConfig(
        instructions="Check it",
        render_fields={"question": "html", "snippet": "code", "note": "text", "body": "markdown"},
        preview_mode="raw",
    )

    assert config.render_fields["question"] == "html"
    assert config.preview_mode == "raw"


def test_by_default_every_field_is_markdown_in_the_rendered_view():
    config = HitlConfig(instructions="Check it")

    assert config.render_fields == {}
    assert config.preview_mode == "rendered"


def test_an_unknown_mode_or_view_is_refused():
    with pytest.raises(ValidationError, match="render_fields"):
        HitlConfig(instructions="Check it", render_fields={"question": "pdf"})
    with pytest.raises(ValidationError, match="preview_mode"):
        HitlConfig(instructions="Check it", preview_mode="split")


def test_a_field_the_action_does_not_observe_is_refused_at_load():
    action = _review({"answer": "html"}, ["write.question"])

    with pytest.raises(ConfigurationError) as caught:
        process_hitl_action({}, action, {})

    message = str(caught.value)
    assert (
        "HITL action 'review': render_fields names 'answer', which it does not observe" in message
    )
    assert "write.question" in message


@pytest.mark.parametrize(
    ("name", "observe"),
    [
        ("write.question", ["write.question"]),
        ("question", ["write.question"]),
        ("write.anything", ["write.*"]),
    ],
)
def test_an_observed_field_is_accepted_by_its_reference_or_its_name(name, observe):
    agent: dict = {}

    process_hitl_action(agent, _review({name: "html"}, observe), {})

    assert agent["hitl"]["render_fields"] == {name: "html"}


def test_the_client_hands_the_modes_and_the_view_to_the_server():
    agent_config = {
        "name": "review",
        "hitl": {
            "instructions": "Check it",
            "render_fields": {"question": "html"},
            "preview_mode": "raw",
        },
    }
    with patch("agent_actions.llm.providers.hitl.client.HitlServer") as server_class:
        server = Mock()
        server.start_and_wait.return_value = {"hitl_status": "approved", "timestamp": "t"}
        server_class.return_value = server

        HitlClient.invoke(agent_config, {"question": "<p>Hi</p>"})

    assert server_class.call_args[1]["field_modes"] == [{"question": "html"}]
    assert server_class.call_args[1]["preview_mode"] == "raw"


def test_the_page_receives_the_modes_and_the_view():
    server = HitlServer(
        port=3001,
        instructions="Check it",
        context_data=[{"question": "<p>Hi</p>"}],
        field_modes=[{"question": "html"}],
        preview_mode="raw",
    )

    body = server.app.test_client().get("/api/context").get_json()

    assert body["field_modes"] == [{"question": "html"}]
    assert body["preview_mode"] == "raw"


def test_the_page_puts_html_in_a_frame_that_runs_no_script():
    page = TEMPLATE.read_text()

    assert '<iframe class="fv-html" sandbox="" srcdoc="' in page
    assert "allow-scripts" not in page
