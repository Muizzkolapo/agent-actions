"""Refuse a rewritten prompt template whose variables differ from the original's.

A dropped variable is not caught later: the run accepts it and every record is
answered without that input. So the tuner's rewrite is checked here first.
"""

from __future__ import annotations

from jinja2 import Environment, TemplateSyntaxError, meta, nodes

from agent_actions.prompt.cache_point import PROMPT_EXTENSIONS
from agent_actions.utils.template_escape import escape_jinja_in_inline_code


def template_variables(template: str) -> set[str]:
    """The names the template reads: dotted paths (``source.message``) and bare names.

    Read as the prompt renderer reads it: with the prompt's own tags, and `{{ }}` inside
    inline code as text. Raises ``TemplateSyntaxError`` for a template that does not parse.
    """
    environment = Environment(extensions=PROMPT_EXTENSIONS)  # nosec B701  # prompt text, not HTML
    ast = environment.parse(escape_jinja_in_inline_code(template))
    found: set[str] = set()
    for node in ast.find_all(nodes.Getattr):
        parts: list[str] = []
        current: nodes.Node = node
        while isinstance(current, nodes.Getattr):
            parts.append(current.attr)
            current = current.node
        if isinstance(current, nodes.Name):
            found.add(".".join([current.name, *reversed(parts)]))
    roots = {name.split(".", 1)[0] for name in found}
    return found | {name for name in meta.find_undeclared_variables(ast) if name not in roots}


def reads_field(template: str, field: str) -> bool:
    """Whether *template* may read *field* of a record: by its name, or with all it is given."""
    try:
        environment = Environment(extensions=PROMPT_EXTENSIONS)  # nosec B701  # prompt text, not HTML
        ast = environment.parse(escape_jinja_in_inline_code(template))
    except TemplateSyntaxError:
        return True
    reads: list[nodes.Getattr | nodes.Getitem] = [
        *ast.find_all(nodes.Getattr),
        *ast.find_all(nodes.Getitem),
    ]
    for node in reads:
        if isinstance(node, nodes.Getattr):
            if node.attr == field:
                return True
        elif not isinstance(node.arg, nodes.Const) or node.arg.value == field:
            return True
    given = meta.find_undeclared_variables(ast)
    parts = {id(node.node) for node in reads}
    return any(name.name in given and id(name) not in parts for name in ast.find_all(nodes.Name))


def rewrite_problems(original: str, rewritten: str) -> list[str]:
    """What makes *rewritten* unusable in place of *original*; empty when it is usable."""
    if not rewritten.strip():
        return ["the rewrite is empty"]
    try:
        new = template_variables(rewritten)
    except TemplateSyntaxError as error:
        return [f"the rewrite is not a valid template: {error.message}"]
    old = template_variables(original)
    problems = []
    if old - new:
        problems.append("it drops " + ", ".join(sorted(old - new)))
    if new - old:
        problems.append("it adds " + ", ".join(sorted(new - old)))
    return problems
