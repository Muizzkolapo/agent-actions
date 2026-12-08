"""Tests that Pydantic field validators raise ValueError (not ConfigValidationError)
so Pydantic can properly collect them into ValidationError."""

import pytest
from pydantic import ValidationError

from agent_actions.config.schema import ActionConfig


class TestSchemaValidators:
    def test_invalid_guard_type_raises_validation_error(self):
        """Guard with invalid type should produce a Pydantic ValidationError."""
        with pytest.raises(ValidationError):
            ActionConfig(name="test", intent="test", guard=123)

    def test_valid_guard_string_passes(self):
        """Valid guard string should not raise."""
        action = ActionConfig(name="test", intent="test", guard="field == 'value'")
        assert action.guard == "field == 'value'"
