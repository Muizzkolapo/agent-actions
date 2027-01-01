"""Tests for _check_template_scope_coverage() in the static analyzer.

Verifies that template namespace references must be declared in
context_scope.observe or passthrough. Framework namespaces are always
available and should not trigger errors.
"""

import pytest

from agent_actions.validation.static_analyzer import analyze_workflow


class TestTemplateScopeCoverage:
    """Static analyzer catches template namespaces not covered by context_scope."""

    def test_uncovered_dependency_in_template(self):
        """Template references dep not in context_scope → error."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "write_question",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Based on {{ classify.category }}, write a question about "
                    "{{ source.text }}",
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace 'classify'" in e.message
        ]
        assert len(coverage_errors) == 1
        assert "context_scope.observe" in coverage_errors[0].message
        assert "classify.*" in coverage_errors[0].hint

    def test_covered_dependency_no_error(self):
        """Template references dep declared in context_scope → no coverage error."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "write_question",
                    "context_scope": {
                        "observe": ["source.*", "classify.category"],
                    },
                    "prompt": "Based on {{ classify.category }}, write about {{ source.text }}",
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

    def test_framework_namespaces_not_flagged(self):
        """version, seed, workflow, loop should not trigger coverage errors."""
        workflow_config = {
            "actions": [
                {
                    "name": "processor",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": (
                        "Item {{ version.i }} of {{ version.length }}. "
                        "Seed: {{ seed.rubric }}. "
                        "Workflow: {{ workflow.name }}. "
                        "Loop: {{ loop.index }}."
                    ),
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

    @pytest.mark.parametrize(
        ("prompt", "found"),
        [
            ("Check {{ source.text }}", 1),
            ("{% for line in source.lines %}{{ line }}{% endfor %}", 1),
            ("Write `source.text` as {{ classify.category }}", 0),
            ("{% set source = classify %}{{ source.category }}", 0),
            ("{% if source is defined %}{{ source.text }}{% endif %}", 0),
            ("{% if source is defined and source.text %}x{% endif %}", 0),
            ("{% if source is not defined %}x{% else %}{{ source.text }}{% endif %}", 0),
            ("{% if source is undefined %}x{% elif source.text %}y{% endif %}", 0),
            ("{{ source.text if source is defined else 'none' }}", 0),
            ("{{ (source | default({'text': 'none'})).text }}", 0),
            ("{% if source is defined %}x{% else %}{{ source.text }}{% endif %}", 1),
            ("{% if source is defined %}x{% endif %}{{ source.text }}", 1),
            ("{{ source.text | default('none') }}", 1),
            ("{% if source.text is defined %}x{% endif %}", 1),
        ],
    )
    def test_source_that_no_reference_observes_is_flagged(self, prompt, found):
        """The render gives no `source` then, and each record fails: 'source' is undefined."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "check",
                    "context_scope": {"observe": ["classify.category"]},
                    "prompt": prompt,
                },
            ]
        }

        errors = [
            e
            for e in analyze_workflow(workflow_config).errors
            if "template references namespace 'source'" in e.message
        ]
        assert len(errors) == found
        assert all(e.hint == "Add 'source.*' to context_scope.observe." for e in errors)

    @pytest.mark.parametrize(
        ("scope", "found"),
        [({"seed": {"style": "$file:style.json"}}, 0), ({"drop": ["source.id"]}, 1)],
    )
    def test_a_scope_without_a_directive_gives_the_whole_source(self, scope, found):
        action = {"name": "draft", "context_scope": scope, "prompt": "Write {{ source.text }}"}
        errors = [
            e
            for e in analyze_workflow({"actions": [action]}).errors
            if "template references namespace 'source'" in e.message
        ]
        assert len(errors) == found

    def test_an_observed_source_is_not_flagged(self):
        workflow_config = {
            "actions": [
                {
                    "name": "processor",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Process {{ source.text }} with {{ source.title }}",
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

    def test_passthrough_namespace_not_flagged(self):
        """Namespaces in passthrough should not trigger coverage errors."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "writer",
                    "context_scope": {
                        "observe": ["source.*"],
                        "passthrough": ["classify.category"],
                    },
                    "prompt": "Write about {{ classify.category }}",
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

    def test_no_prompt_skipped(self):
        """Actions without a prompt (tool/hitl) should be skipped."""
        workflow_config = {
            "actions": [
                {
                    "name": "tool_action",
                    "kind": "tool",
                    "context_scope": {"observe": ["source.*"]},
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

    def test_no_context_scope_skipped(self):
        """Actions without context_scope are skipped (caught by _check_context_scope_required)."""
        workflow_config = {
            "actions": [
                {
                    "name": "processor",
                    "prompt": "{{ classify.category }}",
                    # no context_scope
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        # Should have context_scope_required error, not a coverage error
        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        assert len(coverage_errors) == 0

        required_errors = [e for e in result.errors if "has no context_scope" in e.message]
        assert len(required_errors) == 1

    def test_multiple_uncovered_namespaces(self):
        """Multiple uncovered namespaces each get their own error."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify",
                    "schema": {"category": "string"},
                },
                {
                    "name": "summarize",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Summarize",
                    "schema": {"summary": "string"},
                },
                {
                    "name": "writer",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Use {{ classify.category }} and {{ summarize.summary }}",
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e
            for e in result.errors
            if "template references namespace" in e.message and e.location.agent_name == "writer"
        ]
        uncovered_ns = {e.referenced_agent for e in coverage_errors}
        assert "classify" in uncovered_ns
        assert "summarize" in uncovered_ns

    @pytest.mark.parametrize(
        ("prompt", "local_names"),
        [
            (
                "{% for skill in seed.data.skills %}"
                "- {{ skill.name }} ({{ skill.level }})"
                "{% endfor %}",
                ("skill",),
            ),
            (
                "{% for skill in seed.exam.skills %}"
                "### {{ skill.skill_area }}"
                "{% for section in skill.sections %}"
                "**{{ section.section_name }}**"
                "{% endfor %}"
                "{% endfor %}",
                ("skill", "section"),
            ),
            ("{% set total = source.metadata %}Count: {{ total.count }}", ("total",)),
            ("{% macro render_item(item) %}Name: {{ item.name }}{% endmacro %}", ("item",)),
        ],
        ids=["for", "nested-for", "set", "macro"],
    )
    def test_template_local_vars_not_flagged(self, prompt, local_names):
        """Jinja for/set/macro names are not treated as action namespace references."""
        workflow_config = {
            "actions": [
                {
                    "name": "processor",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": prompt,
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e for e in result.errors if "template references namespace" in e.message
        ]
        flagged = {e.referenced_agent for e in coverage_errors}
        for name in local_names:
            assert name not in flagged

    def test_loop_var_same_name_as_action_not_flagged(self):
        """A loop var sharing a name with an action should not be flagged inside its scope."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "writer",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": (
                        "{% for classify in seed.items %}Item: {{ classify.label }}{% endfor %}"
                    ),
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e
            for e in result.errors
            if "template references namespace" in e.message and e.location.agent_name == "writer"
        ]
        assert len(coverage_errors) == 0

    def test_real_action_ref_outside_loop_still_flagged(self):
        """Action references outside any loop scope should still be flagged."""
        workflow_config = {
            "actions": [
                {
                    "name": "classify",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": "Classify this",
                    "schema": {"category": "string"},
                },
                {
                    "name": "writer",
                    "context_scope": {"observe": ["source.*"]},
                    "prompt": (
                        "{% for item in seed.items %}"
                        "Item: {{ item.name }}"
                        "{% endfor %}"
                        "Category: {{ classify.category }}"
                    ),
                },
            ]
        }

        result = analyze_workflow(workflow_config)

        coverage_errors = [
            e
            for e in result.errors
            if "template references namespace 'classify'" in e.message
            and e.location.agent_name == "writer"
        ]
        assert len(coverage_errors) == 1
