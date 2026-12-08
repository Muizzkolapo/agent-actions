"""Tests for ConfigValidator to improve coverage."""

from unittest.mock import patch

import pytest

from agent_actions.validation.config_validator import ConfigValidator


@pytest.fixture
def validator():
    """Create a ConfigValidator with events disabled."""
    return ConfigValidator(fire_events=False)


# ---------------------------------------------------------------------------
# validate() dispatch and top-level routing
# ---------------------------------------------------------------------------


class TestValidateDispatch:
    """Test the top-level validate() routing logic."""

    @pytest.mark.parametrize(
        ("data", "fragment"),
        [
            pytest.param("not a dict", "dictionary", id="non-dict"),
            pytest.param({"agent_name": "foo"}, "operation", id="missing-op"),
            pytest.param({"operation": "does_not_exist"}, "unknown operation", id="unknown-op"),
        ],
    )
    def test_bad_request_returns_false_with_error(self, validator, data, fragment):
        result = validator.validate(data)
        assert result is False
        assert any(fragment in e.lower() for e in validator.get_errors())

    def test_validate_agent_entries_missing_fields(self, validator):
        """validate_agent_entries without required fields should error."""
        result = validator.validate(
            {"operation": "validate_agent_entries", "agent_config_data": []}
        )
        assert result is False
        assert any("agent_name_context" in e for e in validator.get_errors())

    def test_validate_agent_config_file_meta_missing_fields(self, validator):
        """validate_agent_config_file_meta without config_path/project_dir should error."""
        result = validator.validate(
            {"operation": "validate_agent_config_file_meta", "agent_name": "test"}
        )
        assert result is False

    def test_validate_agent_entries_dispatches_correctly(self, validator):
        """Valid validate_agent_entries call with empty list should warn but pass."""
        result = validator.validate(
            {
                "operation": "validate_agent_entries",
                "agent_config_data": [],
                "agent_name_context": "test_agent",
            }
        )
        # Empty list produces a warning, not an error
        assert result is True
        assert len(validator.get_warnings()) > 0


# ---------------------------------------------------------------------------
# _parse_properties_dict
# ---------------------------------------------------------------------------


class TestParsePropertiesDict:
    """Test JSON/Python literal parsing of properties part."""

    def test_valid_json(self, validator):
        result = validator._parse_properties_dict('{"name": "string"}')
        assert result == {"name": "string"}

    def test_valid_python_literal(self, validator):
        result = validator._parse_properties_dict("{'name': 'string'}")
        assert result == {"name": "string"}

    def test_invalid_string(self, validator):
        result = validator._parse_properties_dict("not valid at all")
        assert result is None

    def test_empty_string(self, validator):
        result = validator._parse_properties_dict("")
        assert result is None


# ---------------------------------------------------------------------------
# _validate_property_type
# ---------------------------------------------------------------------------


class TestValidatePropertyType:
    """Test single property type validation."""

    @pytest.mark.parametrize(
        "type_str",
        ["string", "number", "integer", "boolean", "object"],
    )
    def test_valid_basic_types(self, validator, type_str):
        assert validator._validate_property_type(type_str) is True

    @pytest.mark.parametrize(
        "type_str",
        ["string!", "number!", "integer!", "boolean!", "object!"],
    )
    def test_valid_required_types(self, validator, type_str):
        assert validator._validate_property_type(type_str) is True

    def test_invalid_type(self, validator):
        assert validator._validate_property_type("array") is False

    def test_empty_string(self, validator):
        assert validator._validate_property_type("") is False


# ---------------------------------------------------------------------------
# _is_valid_array_object_type
# ---------------------------------------------------------------------------


class TestIsValidArrayObjectType:
    """Test array[object:...] notation validation."""

    def test_valid_json_notation(self, validator):
        result = validator._is_valid_array_object_type(
            'array[object:{"name": "string", "age": "number"}]'
        )
        assert result is True

    def test_valid_python_notation(self, validator):
        result = validator._is_valid_array_object_type("array[object:{'name': 'string'}]")
        assert result is True

    def test_invalid_prefix(self, validator):
        assert validator._is_valid_array_object_type("object:{}") is False

    def test_invalid_properties(self, validator):
        assert validator._is_valid_array_object_type("array[object:invalid]") is False

    def test_invalid_property_type(self, validator):
        result = validator._is_valid_array_object_type('array[object:{"name": "unknown_type"}]')
        assert result is False


# ---------------------------------------------------------------------------
# _is_valid_schema_type
# ---------------------------------------------------------------------------


class TestIsValidSchemaType:
    """Test composite schema type checking."""

    def test_basic_valid_type(self, validator):
        valid = {"string", "number"}
        assert validator._is_valid_schema_type("string", valid, set()) is True

    def test_array_valid_type(self, validator):
        valid_array = {"array[string]"}
        assert validator._is_valid_schema_type("array[string]", set(), valid_array) is True

    def test_array_object_fallthrough(self, validator):
        result = validator._is_valid_schema_type('array[object:{"x": "string"}]', set(), set())
        assert result is True

    def test_invalid_type(self, validator):
        assert validator._is_valid_schema_type("invalid", set(), set()) is False


# ---------------------------------------------------------------------------
# _validate_agent_entries_list_logic
# ---------------------------------------------------------------------------


class TestValidateAgentEntriesListLogic:
    """Test agent entry list validation."""

    def test_non_list_adds_error(self, validator):
        validator._validate_agent_entries_list_logic("not_a_list", "agent1")
        assert validator.has_errors()
        assert any("must be a list" in e for e in validator.get_errors())

    def test_empty_list_adds_warning(self, validator):
        validator.clear_errors()
        validator.clear_warnings()
        validator._validate_agent_entries_list_logic([], "agent1")
        assert not validator.has_errors()
        assert len(validator.get_warnings()) > 0

    def test_valid_entries_delegates_to_orchestrator(self, validator):
        """List of entries should be passed to the orchestrator."""
        with patch.object(validator, "_validate_single_agent_entry_logic") as mock:
            validator._validate_agent_entries_list_logic(
                [{"model_vendor": "openai", "model_name": "gpt-4", "prompt": "test"}],
                "agent1",
            )
            mock.assert_called_once()


# ---------------------------------------------------------------------------
# _validate_config_file_access
# ---------------------------------------------------------------------------


class TestValidateConfigFileAccess:
    """Test config file access validation."""

    def test_nonexistent_file(self, validator, tmp_path):
        result = validator._validate_config_file_access(tmp_path / "nope.yaml")
        assert result is False
        assert validator.has_errors()

    def test_path_is_directory(self, validator, tmp_path):
        result = validator._validate_config_file_access(tmp_path)
        assert result is False
        assert any("not a file" in e for e in validator.get_errors())

    def test_valid_file(self, validator, tmp_path):
        f = tmp_path / "config.yaml"
        f.write_text("hello")
        result = validator._validate_config_file_access(f)
        assert result is True
        assert not validator.has_errors()


# ---------------------------------------------------------------------------
# _find_name_conflicts
# ---------------------------------------------------------------------------


class TestFindNameConflicts:
    """Test name conflict detection."""

    def test_no_conflict(self, validator):
        locations = {"agent1": ["/path/a.yaml"]}
        conflicts = validator._find_name_conflicts("agent1", locations, "/path/a.yaml")
        assert conflicts == []

    def test_has_conflict(self, validator):
        locations = {"agent1": ["/path/a.yaml", "/path/b.yaml"]}
        conflicts = validator._find_name_conflicts("agent1", locations, "/path/a.yaml")
        assert conflicts == ["/path/b.yaml"]

    def test_case_insensitive(self, validator):
        locations = {"agent1": ["/path/a.yaml"]}
        conflicts = validator._find_name_conflicts("Agent1", locations)
        assert conflicts == ["/path/a.yaml"]
