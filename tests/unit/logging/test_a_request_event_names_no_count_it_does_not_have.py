"""The tokens of a call are known from its answer, so its request event names none."""

from agent_actions.logging.events.llm_events import LLMRequestEvent


def test_the_request_event_does_not_say_zero_prompt_tokens():
    event = LLMRequestEvent(provider="openai", model="m", action_name="classify")

    assert event.message == "LLM request to openai/m"
    assert "prompt_tokens" not in event.data
