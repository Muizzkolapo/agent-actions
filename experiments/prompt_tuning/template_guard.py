"""Refuse a rewritten prompt template whose variables differ from the original's."""

from jinja2 import Environment, meta, nodes


def references(template: str) -> set[str]:
    """Dotted names the template reads (source.message, classify_message.category, seed.x ...)."""
    env = Environment()
    ast = env.parse(template)
    found = set()
    for node in ast.find_all(nodes.Getattr):
        parts, cur = [], node
        while isinstance(cur, nodes.Getattr):
            parts.append(cur.attr)
            cur = cur.node
        if isinstance(cur, nodes.Name):
            found.add(".".join([cur.name, *reversed(parts)]))
    names = meta.find_undeclared_variables(ast)
    roots = {r.split(".")[0] for r in found}
    return found | {n for n in names if n not in roots}


def check(original: str, rewritten: str) -> list[str]:
    try:
        new = references(rewritten)
    except Exception as e:
        return [f"the rewrite is not a valid template: {e}"]
    old = references(original)
    problems = []
    if old - new:
        problems.append("drops " + ", ".join(sorted(old - new)))
    if new - old:
        problems.append("adds " + ", ".join(sorted(new - old)))
    return problems


if __name__ == "__main__":
    import sys
    from pathlib import Path

    base = Path(sys.argv[1]).read_text()
    for p in sys.argv[2:]:
        print(Path(p).name, check(base, Path(p).read_text()) or "ok")
