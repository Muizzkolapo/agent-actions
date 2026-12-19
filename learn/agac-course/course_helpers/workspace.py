"""Fresh project folders under work/, and files written from text."""

from __future__ import annotations

import json
import shutil
import textwrap
from pathlib import Path
from typing import Any

from course_helpers.paths import WORK


def fresh_workspace(name: str) -> Path:
    """An empty folder ``work/<name>``; an older one is removed first, so each run starts clean."""
    folder = WORK / name
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    return folder


def write_files(root: Path, files: dict[str, str | list | dict]) -> None:
    """Write each ``{relative path: content}`` under *root*.

    Text is dedented, so a notebook can indent it inside a call. A list or a dict is
    written as JSON.
    """
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, (list, dict)):
            path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")
        else:
            path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8")


def write_yaml(root: Path, relative: str, text: str) -> None:
    """Write one YAML file from indented text; the same as ``write_files`` for one file."""
    write_files(root, {relative: text})


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))
