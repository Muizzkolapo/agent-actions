"""Show files, folders, JSON and tables in a notebook."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from IPython.display import Markdown, display

_LANGUAGES = {".yml": "yaml", ".yaml": "yaml", ".json": "json", ".py": "python", ".md": "markdown"}
_HIDDEN = {"__pycache__", ".ipynb_checkpoints"}


def md(text: str) -> None:
    """Show *text* as Markdown."""
    display(Markdown(text))


def show_file(path: Path | str, root: Path | str | None = None, lines: tuple[int, int] | None = None) -> None:
    """Show a file with its path as the title. *lines* = (first, last), counted from 1."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if lines is not None:
        first, last = lines
        text = "\n".join(text.splitlines()[first - 1 : last])
    title = path.relative_to(root) if root else path.name
    fence = "````" if "```" in text else "```"
    md(f"**`{title}`**\n\n{fence}{_LANGUAGES.get(path.suffix, '')}\n{text.rstrip()}\n{fence}")


def show_json(value: Any, title: str | None = None, limit: int = 60) -> None:
    """Show a JSON value, cut after *limit* lines."""
    text = json.dumps(value, indent=2, ensure_ascii=False, default=str)
    lines = text.splitlines()
    if len(lines) > limit:
        text = "\n".join(lines[:limit]) + f"\n... ({len(lines) - limit} more lines)"
    md((f"**{title}**\n\n" if title else "") + f"```json\n{text}\n```")


def tree(root: Path | str, depth: int = 4, skip: Iterable[str] = ()) -> None:
    """Print the folders and files under *root*, like the ``tree`` command."""
    root = Path(root)
    hidden = _HIDDEN | set(skip)
    lines = [root.name + "/"]

    def walk(folder: Path, prefix: str, level: int) -> None:
        entries = sorted(p for p in folder.iterdir() if p.name not in hidden)
        for i, entry in enumerate(entries):
            last = i == len(entries) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{entry.name}{'/' if entry.is_dir() else ''}")
            if entry.is_dir() and level < depth:
                walk(entry, prefix + ("    " if last else "│   "), level + 1)

    walk(root, "", 1)
    print("\n".join(lines))


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def table(rows: Sequence[Sequence[Any]] | Sequence[dict], headers: Sequence[str] | None = None,
          title: str | None = None, read: str | None = None) -> None:
    """Show *rows* as a table.

    *title* names it; *read* is the line that says how to read it (put it below the table).
    Rows can be lists (with *headers*) or dicts (their keys are the headers).
    """
    if rows and isinstance(rows[0], dict):
        headers = list(headers or rows[0].keys())
        rows = [[row.get(h) for h in headers] for row in rows]  # type: ignore[union-attr]
    headers = list(headers or [])
    out = []
    if title:
        out.append(f"**{title}**\n")
    out.append("| " + " | ".join(_cell(h) for h in headers) + " |")
    out.append("|" + "|".join("---" for _ in headers) + "|")
    for row in rows:
        out.append("| " + " | ".join(_cell(v) for v in row) + " |")
    if read:
        out.append(f"\n*How to read it:* {read}")
    md("\n".join(out))
