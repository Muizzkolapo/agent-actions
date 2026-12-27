"""Tests for TemplateErrorFormatter with enhanced namespace context."""

import pytest

from agent_actions.errors.operations import TemplateVariableError
from agent_actions.logging.errors.formatters.template import TemplateErrorFormatter


class TestTemplateErrorFormatter:
    """Tests for TemplateErrorFormatter."""

    def test_can_handle_template_variable_error(self):
        """Verify can_handle detects TemplateVariableError."""
        formatter = TemplateErrorFormatter()
        exc = TemplateVariableError(
            missing_variables=["classify.question_type"],
            available_variables=["source.content"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("original error"),
        )
        assert formatter.can_handle(exc, exc, str(exc)) is True

    def test_can_handle_rejects_other_exceptions(self):
        """Verify can_handle returns False for non-template errors."""
        formatter = TemplateErrorFormatter()
        exc = ValueError("some error")
        assert formatter.can_handle(exc, exc, str(exc)) is False

    def test_namespace_context_in_error_message(self):
        """Test that namespace context is displayed in error message."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.question_type"],
            available_variables=["classify.question_category", "classify.difficulty_level"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'question_type'"),
            namespace_context={
                "source": ["page_content", "title"],
                "classify": ["question_category", "difficulty_level", "tags"],
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.question_type"],
            "available_variables": ["classify.question_category", "classify.difficulty_level"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)

        # Verify namespace breakdown is present
        assert "Reference: classify.question_type" in result.details
        assert "Namespace 'classify' exists: YES" in result.details
        assert "Field 'question_type' in namespace: NO" in result.details
        assert "Available in 'classify':" in result.details
        assert "question_category" in result.details

    def test_suggestion_for_similar_field(self):
        """Test that similar field suggestions are provided."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.question_type"],
            available_variables=["classify.question_category"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'question_type'"),
            namespace_context={
                "classify": ["question_category", "difficulty_level", "tags"],
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.question_type"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        # Should suggest similar field
        assert "Did you mean 'classify.question_category'?" in result.details

    def test_missing_namespace_shows_available_namespaces(self):
        """Test that missing namespace shows available namespaces."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["unknown_action.field"],
            available_variables=["source.content", "classify.result"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("'unknown_action' is undefined"),
            namespace_context={
                "source": ["content", "title"],
                "classify": ["result", "confidence"],
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["unknown_action.field"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "Namespace 'unknown_action' exists: NO" in result.details
        assert "Available namespaces:" in result.details
        assert "source" in result.details
        assert "classify" in result.details

    def test_top_level_variable_missing(self):
        """Test handling of top-level variable without namespace."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["undefined_var"],
            available_variables=["source.content"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("'undefined_var' is undefined"),
            namespace_context={
                "source": ["content", "title"],
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["undefined_var"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "Missing variable: 'undefined_var'" in result.details
        assert "Available namespaces:" in result.details

    def test_hint_for_missing_namespace(self):
        """Test that hint suggests adding namespace to context_scope.observe."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["missing_action.field"],
            available_variables=[],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("error"),
            namespace_context={
                "source": ["content"],
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["missing_action.field"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "context_scope.observe" in result.fix
        assert "missing_action" in result.fix

    def test_hint_for_existing_namespace_missing_field(self):
        """Test that hint suggests checking field production."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.missing_field"],
            available_variables=["classify.result"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("error"),
            namespace_context={
                "classify": ["result"],
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["classify.missing_field"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "Check that 'classify' produces the referenced field" in result.fix

    def test_many_fields_truncated(self):
        """Test that more than 10 fields are truncated."""
        formatter = TemplateErrorFormatter()

        many_fields = [f"field_{i}" for i in range(15)]
        exc = TemplateVariableError(
            missing_variables=["ns.missing"],
            available_variables=[f"ns.{f}" for f in many_fields],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("error"),
            namespace_context={
                "ns": many_fields,
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["ns.missing"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "(and 5 more)" in result.details

    def test_empty_missing_variables(self):
        """Test handling when missing variables list is empty."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=[],
            available_variables=["source.content"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("some template error"),
            namespace_context={
                "source": ["content"],
            },
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": [],
        }

        result = formatter.format(exc, exc, str(exc), context)

        assert "some template error" in result.details
        assert result.fix == "Correct the template as the message above says."

    def test_no_namespace_context(self):
        """Test handling when namespace_context is not provided."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.field"],
            available_variables=["source.content"],
            agent_name="test_agent",
            mode="batch",
            cause=Exception("error"),
            # No namespace_context provided
        )

        context = {
            "action_name": "test_agent",
            "missing_variables": ["classify.field"],
        }

        result = formatter.format(exc, exc, str(exc), context)

        # Should still produce valid output
        assert "The prompt template could not be rendered." in result.details
        assert "Reference: classify.field" in result.details
        assert "Namespace 'classify' exists: NO" in result.details


class TestFindSimilar:
    """Tests for the _find_similar helper method."""

    @pytest.mark.parametrize(
        ("name", "candidates", "expected"),
        [
            ("question_type", ["question_category", "tags"], "question_category"),
            ("xyz", ["abc", "def"], None),
            ("QUESTION_TYPE", ["question_category", "tags"], "question_category"),
            ("field", [], None),
        ],
        ids=["exact-similar", "below-threshold", "case-insensitive", "empty-candidates"],
    )
    def test_find_similar(self, name, candidates, expected):
        formatter = TemplateErrorFormatter()
        assert formatter._find_similar(name, candidates) == expected


class TestStorageHints:
    """Tests for FOUND IN STORAGE diagnostic when fields exist in storage but not in schema."""

    def test_storage_hint_displayed_for_undeclared_field(self):
        """FOUND IN STORAGE block appears with counts when field is in storage but not loaded."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.answer_text"],
            available_variables=["classify.question_type"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'answer_text'"),
            namespace_context={
                "classify": ["question_type"],
            },
            storage_hints={
                "classify.answer_text": {
                    "namespace": "classify",
                    "field": "answer_text",
                    "stored_count": 3,
                    "loaded_count": 1,
                },
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.answer_text"],
            "available_variables": ["classify.question_type"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)
        assert "FOUND IN STORAGE" in result.details
        assert "answer_text" in result.details
        assert "3 fields" in result.details
        assert "1 were loaded" in result.details
        assert "not declared in any upstream schema" in result.details

    def test_no_storage_hint_when_field_truly_missing(self):
        """No FOUND IN STORAGE block when storage_hints is empty."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.nonexistent"],
            available_variables=["classify.question_type"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'nonexistent'"),
            namespace_context={
                "classify": ["question_type"],
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.nonexistent"],
            "available_variables": ["classify.question_type"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)
        assert "FOUND IN STORAGE" not in result.details

    def test_storage_hint_fix_suggests_schema(self):
        """Fix text contains schema suggestion when storage hint is present."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.answer_text"],
            available_variables=["classify.question_type"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'answer_text'"),
            namespace_context={
                "classify": ["question_type"],
            },
            storage_hints={
                "classify.answer_text": {
                    "namespace": "classify",
                    "field": "answer_text",
                    "stored_count": 3,
                    "loaded_count": 1,
                },
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.answer_text"],
            "available_variables": ["classify.question_type"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)
        assert "schema:" in result.fix
        assert "answer_text: <type>" in result.fix

    def test_storage_hint_with_similar_field_suggestion(self):
        """Both FOUND IN STORAGE and 'Did you mean' can coexist."""
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["classify.answer_text"],
            available_variables=["classify.answer_texts"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'answer_text'"),
            namespace_context={
                "classify": ["answer_texts", "question_type"],
            },
            storage_hints={
                "classify.answer_text": {
                    "namespace": "classify",
                    "field": "answer_text",
                    "stored_count": 5,
                    "loaded_count": 2,
                },
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["classify.answer_text"],
            "available_variables": ["classify.answer_texts"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)
        assert "FOUND IN STORAGE" in result.details
        assert "Did you mean" in result.details

    def test_storage_hint_for_leaf_only_variable(self):
        """FOUND IN STORAGE works when Jinja reports a leaf attribute (no dot).

        Jinja2 reports ``classify.answer_text`` as just ``answer_text``
        via "has no attribute 'answer_text'".  The formatter must still
        render the FOUND IN STORAGE block using the storage_hints entry
        keyed by the leaf name.
        """
        formatter = TemplateErrorFormatter()

        exc = TemplateVariableError(
            missing_variables=["answer_text"],  # leaf-only, no dot
            available_variables=["classify.question_type"],
            agent_name="write_question",
            mode="batch",
            cause=Exception("'dict object' has no attribute 'answer_text'"),
            namespace_context={
                "classify": ["question_type"],
            },
            storage_hints={
                "answer_text": {
                    "namespace": "classify",
                    "field": "answer_text",
                    "stored_count": 3,
                    "loaded_count": 1,
                },
            },
        )

        context = {
            "action_name": "write_question",
            "missing_variables": ["answer_text"],
            "available_variables": ["classify.question_type"],
            "mode": "batch",
        }

        result = formatter.format(exc, exc, str(exc), context)
        assert "FOUND IN STORAGE" in result.details
        assert "classify" in result.details
        assert "answer_text" in result.details
        assert "3 fields" in result.details
        assert "schema:" in result.fix
        assert "answer_text: <type>" in result.fix
