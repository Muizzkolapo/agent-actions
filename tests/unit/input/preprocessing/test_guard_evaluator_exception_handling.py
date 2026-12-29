"""
Test error handling parity between batch and online modes.

Behavioral tests for guard exception handling.
"""

from unittest.mock import patch

import pytest

from agent_actions.input.preprocessing.filtering.evaluator import GuardEvaluator


class TestGuardBehavior:
    """Behavioral tests that actually trigger exception handling."""

    @pytest.fixture
    def evaluator(self):
        return GuardEvaluator()

    @pytest.mark.parametrize(
        "exception,passthrough_on_error,expected_execute",
        [
            pytest.param(TypeError("Cannot compare"), True, True, id="type_error_passthrough"),
            pytest.param(KeyError("profile"), True, True, id="key_error_passthrough"),
            pytest.param(
                AttributeError("missing_method"), True, True, id="attr_error_passthrough"
            ),
            pytest.param(TypeError("Error"), False, False, id="passthrough_false_filters"),
        ],
    )
    def test_guard_handles_exception(
        self, evaluator, exception, passthrough_on_error, expected_execute
    ):
        guard_config = {
            "clause": "some_clause",
            "behavior": "filter",
            "passthrough_on_error": passthrough_on_error,
        }

        with patch.object(evaluator, "_filter") as mock_filter:
            mock_filter.filter_item.side_effect = exception

            result = evaluator._evaluate_guard(context={}, guard_config=guard_config)

            assert result.should_execute is expected_execute

    def test_a_record_that_passes_a_failed_guard_is_shown(self, evaluator, caplog):
        fired = "agent_actions.input.preprocessing.filtering.evaluator.fire_event"
        guard = {"clause": "score > 3", "behavior": "filter"}

        with patch.object(evaluator, "_filter") as mock_filter, patch(fired) as fire:
            mock_filter.filter_item.side_effect = TypeError("two threads at once")
            assert evaluator._evaluate_guard(context={}, guard_config=guard).should_execute

        [event] = [call.args[0] for call in fire.call_args_list]
        assert event.code == "G002"
        assert event.data == {
            "guard_clause": "score > 3",
            "error": "TypeError: two threads at once",
        }
        assert "passing record" in caplog.text
