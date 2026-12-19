"""Checks of a rewritten prompt template, as expect rules of the tuner action."""

from jinja2 import Environment, nodes

from agent_actions import expectation_check


def _references(template: str) -> set[str]:
    found = set()
    for node in Environment().parse(template).find_all(nodes.Getattr):
        parts, cur = [], node
        while isinstance(cur, nodes.Getattr):
            parts.append(cur.attr)
            cur = cur.node
        if isinstance(cur, nodes.Name):
            found.add(".".join([cur.name, *reversed(parts)]))
    return found


@expectation_check("keeps_variables", params=("must_keep",), required=("must_keep",))
def keeps_variables(value, params):
    try:
        refs = _references(str(value))
    except Exception as exc:  # a template that does not parse
        return False, f"the template does not parse: {exc}"
    want = set(params["must_keep"])
    if refs - want:
        return False, "adds " + ", ".join(sorted(refs - want))
    if want - refs:
        return False, "drops " + ", ".join(sorted(want - refs))
    return True, ""


@expectation_check("max_lines", params=("max",), required=("max",))
def max_lines(value, params):
    count = len([line for line in str(value).splitlines() if line.strip()])
    if count > int(params["max"]):
        return False, f"the template has {count} lines, more than {params['max']}"
    return True, ""
