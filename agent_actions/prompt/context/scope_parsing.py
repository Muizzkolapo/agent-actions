"""Field reference parsing and action name extraction utilities."""

import functools
import logging
from collections.abc import Mapping
from typing import Any

from agent_actions.input.preprocessing.field_resolution.exceptions import InvalidReferenceError
from agent_actions.input.preprocessing.field_resolution.reference_parser import (
    ReferenceFormat,
    ReferenceParser,
)
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events.io_events import ContextFieldSkippedEvent
from agent_actions.prompt.cache_point import PROMPT_EXTENSIONS
from agent_actions.utils.constants import SPECIAL_NAMESPACES
from agent_actions.utils.template_escape import escape_jinja_in_inline_code

_JINJA_KEYWORDS = frozenset({"loop", "range", "true", "false", "none", "self", "version"})

logger = logging.getLogger(__name__)

__all__ = [
    "parse_field_reference",
    "extract_field_names_from_references",
    "extract_action_names_from_context_scope",
    "extract_action_names_from_template",
    "extract_field_value",
    "extract_action_fields",
]


def parse_field_reference(field_ref: str) -> tuple[str, str]:
    """Parse field reference in 'action.field' format, returning (action_name, field_name).

    Thin wrapper around ReferenceParser for backward compatibility.
    Raises ValueError on malformed input (preserving existing contract).
    """
    try:
        parsed = ReferenceParser().parse(
            field_ref, format_hint=ReferenceFormat.SELECTOR, strict=True
        )
    except InvalidReferenceError as e:
        raise ValueError(str(e)) from e

    assert parsed is not None  # strict=True guarantees non-None return
    return (parsed.action_name, ".".join(parsed.field_path))


def extract_field_names_from_references(
    field_refs: list[str], _return_type: str = "list"
) -> list[str]:
    """
    Extract field names from list of field references.

    Args:
        field_refs: List of references in 'action.field' format
        _return_type: Return type ('list' or other - currently only 'list' supported)

    Returns:
        List of field names extracted from references

    Example:
        ['generate_summary.key_concepts', 'extract.facts'] -> ['key_concepts', 'facts']
    """
    field_names = []

    for field_ref in field_refs:
        try:
            _, field_name = parse_field_reference(field_ref)
            field_names.append(field_name)
        except ValueError as e:
            fire_event(
                ContextFieldSkippedEvent(
                    action_name="unknown",
                    field_ref=field_ref,
                    reason=str(e),
                    directive="extract_field_names",
                )
            )
            continue

    return field_names


def extract_action_names_from_context_scope(context_scope: dict | None) -> set:
    """
    Extract unique action names referenced in context_scope.

    Parses observe and passthrough fields to find all action names.

    Args:
        context_scope: Context scope configuration dict

    Returns:
        Set of action names referenced in context_scope

    Example:
        context_scope = {
            "observe": ["add_answer_text.*", "suggest_distractor_counts.target_word_counts"],
            "passthrough": ["write_scenario_question.question"]
        }
        Returns: {"add_answer_text", "suggest_distractor_counts", "write_scenario_question"}
    """
    if not context_scope:
        return set()

    referenced_actions = set()

    # Collect field references from observe and passthrough
    all_field_refs = []
    all_field_refs.extend(context_scope.get("observe", []))
    all_field_refs.extend(context_scope.get("passthrough", []))

    for field_ref in all_field_refs:
        try:
            action_name, _ = parse_field_reference(field_ref)
            referenced_actions.add(action_name)
        except ValueError as e:
            fire_event(
                ContextFieldSkippedEvent(
                    action_name="unknown",
                    field_ref=field_ref,
                    reason=str(e),
                    directive="extract_action_names",
                )
            )
            continue

    return referenced_actions


def extract_action_names_from_template(
    template: str | None, names: Mapping[str, str] | None = None
) -> set:
    """Return the action names a Jinja2 template references.

    Names scoped by ``{% for %}``, ``{% set %}`` and ``{% macro %}`` are excluded, except
    that a top-level ``{% set a = b %}`` the action's ``as:`` map (*names*) agrees with
    reads ``b``. A syntax error is logged as a warning and raised.
    """
    if not template or not isinstance(template, str):
        return set()

    items = tuple((names or {}).items())
    try:
        hash(items)
    except TypeError:
        return set(_template_action_names.__wrapped__(template, items))
    return set(_template_action_names(template, items))


@functools.lru_cache(maxsize=256)
def _template_action_names(template: str, names_items: tuple) -> frozenset[str]:
    """Parsed once per (template, names); every record of an action asks again."""
    from jinja2 import Environment, nodes
    from jinja2.exceptions import TemplateSyntaxError

    from agent_actions.prompt.aliases import prompt_aliases

    try:
        env = Environment(extensions=PROMPT_EXTENSIONS)  # nosec B701  # prompt text, not HTML
        ast = env.parse(escape_jinja_in_inline_code(template))
    except TemplateSyntaxError as e:
        logger.warning(
            "Jinja2 syntax error in template scope extraction (line %s): %s — "
            "Template snippet: %.200s",
            e.lineno,
            e.message,
            template,
        )
        raise

    referenced_actions: set[str] = set()
    aliases = prompt_aliases(ast, dict(names_items))

    def _walk(node: nodes.Node, local_vars: set[str]) -> None:
        # {% for %} and {% macro %} create child scopes — copy the set
        if isinstance(node, nodes.For):
            new_locals = local_vars.copy()
            if isinstance(node.target, nodes.Name):
                new_locals.add(node.target.name)
            elif isinstance(node.target, nodes.Tuple):
                for item in node.target.items:
                    if isinstance(item, nodes.Name):
                        new_locals.add(item.name)
            for child in node.iter_child_nodes():
                _walk(child, new_locals)
            return

        if isinstance(node, nodes.Macro):
            new_locals = local_vars.copy()
            for arg in node.args:
                if isinstance(arg, nodes.Name):
                    new_locals.add(arg.name)
            for child in node.iter_child_nodes():
                _walk(child, new_locals)
            return

        # {% set %} introduces a name at the current scope level — mutate in place
        # so subsequent siblings (processed by the parent's loop) see it
        if isinstance(node, nodes.Assign):
            target, value = node.target, node.node
            if isinstance(target, nodes.Name) and isinstance(value, nodes.Name):
                if aliases.get(target.name) == value.name:
                    return
            if isinstance(target, nodes.Name):
                local_vars.add(target.name)
            for child in node.iter_child_nodes():
                _walk(child, local_vars)
            return

        if isinstance(node, nodes.Getattr):
            current: nodes.Node = node
            while isinstance(current, nodes.Getattr):
                current = current.node
            if isinstance(current, nodes.Name):
                root = current.name
                if root not in local_vars:
                    root = aliases.get(root, root)
                if (
                    root not in local_vars
                    and root not in SPECIAL_NAMESPACES
                    and root not in _JINJA_KEYWORDS
                ):
                    referenced_actions.add(root)
            return

        for child in node.iter_child_nodes():
            _walk(child, local_vars)

    _walk(ast, set())
    return frozenset(referenced_actions)


def _tells_defined(test: Any, name: str) -> tuple[bool, bool]:
    """Whether *name* is known to be defined where *test* holds, and where it does not."""
    from jinja2 import nodes

    if isinstance(test, nodes.Not):
        holds, fails = _tells_defined(test.node, name)
        return fails, holds
    if isinstance(test, (nodes.And, nodes.Or)):
        left, right = _tells_defined(test.left, name), _tells_defined(test.right, name)
        if isinstance(test, nodes.And):
            return left[0] or right[0], left[1] and right[1]
        return left[0] and right[0], left[1] or right[1]
    if isinstance(test, nodes.Test) and isinstance(test.node, nodes.Name):
        if test.node.name == name:
            return test.name == "defined", test.name == "undefined"
    return False, False


def _drop_guarded_reads(node: Any, name: str, defined: bool = False) -> None:
    """Blank each read of *name* in *node* that cannot fail when *name* is undefined."""
    from jinja2 import nodes

    if isinstance(node, nodes.Name):
        if defined and node.name == name and node.ctx == "load":
            node.name = ""
        return
    safe: list[nodes.Node] = []
    if isinstance(node, (nodes.If, nodes.CondExpr)):
        holds, fails = _tells_defined(node.test, name)
        if isinstance(node, nodes.If):
            safe = [*(node.body if holds else []), *([*node.elif_, *node.else_] if fails else [])]
        else:
            safe = [n for n in (holds and node.expr1, fails and node.expr2) if n]
    elif isinstance(node, (nodes.And, nodes.Or)):
        holds, fails = _tells_defined(node.left, name)
        safe = [node.right] if (holds if isinstance(node, nodes.And) else fails) else []
    elif (isinstance(node, nodes.Test) and node.name in ("defined", "undefined")) or (
        isinstance(node, nodes.Filter) and node.name in ("default", "d")
    ):
        safe = [node.node] if isinstance(node.node, nodes.Name) else []
    for child in node.iter_child_nodes():
        _drop_guarded_reads(child, name, defined or any(child is one for one in safe))


@functools.lru_cache(maxsize=256)
def template_needs_source(template: str) -> bool:
    """Whether a Jinja2 template that parses reads ``source`` where it fails without one."""
    from jinja2 import Environment, meta

    env = Environment(extensions=PROMPT_EXTENSIONS)  # nosec B701  # prompt text, not HTML
    ast = env.parse(escape_jinja_in_inline_code(template))
    _drop_guarded_reads(ast, "source")
    return "source" in meta.find_undeclared_variables(ast)


def extract_field_value(field_context: dict, action_name: str, field_name: str, default=None):
    """Extract field value from nested field_context structure, returning default if not found."""
    from agent_actions.utils.dict import get_nested_value

    if not isinstance(field_context, dict):
        return default  # type: ignore[unreachable]

    if action_name not in field_context:
        return default

    action_data = field_context[action_name]

    if not isinstance(action_data, dict):
        return default

    # Exact key match first (backward compat for flat fields and literal dotted keys)
    if field_name in action_data:
        return action_data[field_name]

    # Nested path traversal for dot-separated paths
    if "." in field_name:
        return get_nested_value(action_data, field_name, default=default)

    return default


def extract_action_fields(field_context: dict, action_name: str) -> dict | None:
    """Return all fields for an action if present and dict-like, otherwise None."""
    if not isinstance(field_context, dict):
        return None  # type: ignore[unreachable]

    action_data = field_context.get(action_name)
    if not isinstance(action_data, dict):
        return None

    return action_data
