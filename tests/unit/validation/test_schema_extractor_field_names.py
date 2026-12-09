"""Wave 8 Group D regression tests — Validation P1 fixes."""

import json
from pathlib import Path
from unittest.mock import patch

import jsonschema

from agent_actions.validation.project_validator import ProjectValidator
from agent_actions.validation.schema_validator import SchemaValidator

# D-2 covered `SchemaExtractor._extract_field_name`, which discarded a ref's namespace.
# Every directive now parses through the runtime's `parse_field_reference`, the method is
# gone, and `tests/unit/validation/static_analyzer/test_schema_extractor.py` pins its successor.

# ---------------------------------------------------------------------------
# D-3  ·  ProjectValidator — _complete_validation fires at all exit points
# ---------------------------------------------------------------------------


class TestProjectValidatorCompleteValidationAlwaysFires:
    """D-3 — _complete_validation is called on every code path."""

    def _make_validator(self) -> ProjectValidator:
        return ProjectValidator(fire_events=False)

    def test_non_dict_input_calls_complete_validation(self):
        v = self._make_validator()
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            result = v.validate("not a dict")
        # _prepare_validation returns False → early exit → _complete_validation still called
        mock_cv.assert_called_once()
        assert result is False

    def test_invalid_field_types_calls_complete_validation(self):
        """When field-type checks fail, _complete_validation still fires."""
        v = self._make_validator()
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            result = v.validate(
                {
                    "project_name": 123,  # not a string → triggers early False branch
                    "output_dir": Path("/tmp"),
                    "project_dir": Path("/tmp/proj"),
                    "template": "default",
                    "available_templates": ["default"],
                    "force": False,
                }
            )
        mock_cv.assert_called_once()
        assert result is False

    def test_valid_input_calls_complete_validation(self, tmp_path):
        v = self._make_validator()
        project_dir = tmp_path / "my_project"
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            v.validate(
                {
                    "project_name": "my_project",
                    "output_dir": tmp_path,
                    "project_dir": project_dir,
                    "template": "default",
                    "available_templates": ["default"],
                    "force": False,
                }
            )
        mock_cv.assert_called_once()


# ---------------------------------------------------------------------------
# D-3  ·  PathValidator (workflow) — _complete_validation fires at all exits
# ---------------------------------------------------------------------------


class TestPathValidatorCompleteValidationAlwaysFires:
    """D-3 — agent_actions.validation.path_validator always calls _complete_validation."""

    def _make_validator(self):
        from agent_actions.validation.path_validator import PathValidator

        return PathValidator(fire_events=False)

    def test_non_dict_calls_complete_validation(self):
        v = self._make_validator()
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            result = v.validate("not a dict")
        mock_cv.assert_called_once()
        assert result is False

    def test_missing_operation_calls_complete_validation(self):
        v = self._make_validator()
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            result = v.validate({"path": "/tmp"})
        mock_cv.assert_called_once()
        assert result is False

    def test_valid_operation_calls_complete_validation(self, tmp_path):
        v = self._make_validator()
        f = tmp_path / "test.txt"
        f.write_text("hello")
        with patch.object(v, "_complete_validation", wraps=v._complete_validation) as mock_cv:
            v.validate({"operation": "validate_file", "path": f})
        mock_cv.assert_called_once()


# ---------------------------------------------------------------------------
# D-5  ·  SchemaValidator._process_schema_file — no fall-through after ValidationError
# ---------------------------------------------------------------------------


class TestProcessSchemaFileNoFallThrough:
    """D-5 — _check_common_schema_issues_static not called after ValidationError."""

    def test_validation_error_handler_does_not_call_common_issues(self, tmp_path):
        """When _validate_against_meta_schema_static raises ValidationError,
        _check_common_schema_issues_static must NOT be called."""
        v = SchemaValidator(fire_events=False)

        # Write a schema file that passes structural checks but will fail meta-schema
        schema_data = {"type": "object", "properties": {"x": {"type": "string"}}}
        schema_file = tmp_path / "input.json"
        schema_file.write_text(json.dumps(schema_data))

        fake_error = jsonschema.exceptions.ValidationError("bad schema")

        with (
            patch.object(v, "_validate_against_meta_schema_static", side_effect=fake_error),
            patch.object(v, "_check_common_schema_issues_static", return_value=[]) as mock_common,
        ):
            v._process_schema_file(
                file_path=schema_file,
                schema_name="input",
                agent_name="agent_a",
            )

        mock_common.assert_not_called()

    def test_os_error_handler_does_not_call_common_issues(self, tmp_path):
        """When _validate_against_meta_schema_static raises OSError,
        _check_common_schema_issues_static must NOT be called."""
        v = SchemaValidator(fire_events=False)

        schema_data = {"type": "object", "properties": {"x": {"type": "string"}}}
        schema_file = tmp_path / "input.json"
        schema_file.write_text(json.dumps(schema_data))

        with (
            patch.object(
                v, "_validate_against_meta_schema_static", side_effect=OSError("disk err")
            ),
            patch.object(v, "_check_common_schema_issues_static", return_value=[]) as mock_common,
        ):
            v._process_schema_file(
                file_path=schema_file,
                schema_name="input",
                agent_name="agent_a",
            )

        mock_common.assert_not_called()
