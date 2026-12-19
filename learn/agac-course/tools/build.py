"""Build notebooks from their Markdown sources, run them in a fresh kernel, and save them.

    python tools/build.py              # every notebook
    python tools/build.py 03 07        # the notebooks whose names start with 03 or 07
    python tools/build.py 03 --force   # also overwrite a notebook that was changed by hand

Source format (``src/NN_name.md``):
  * Markdown, as it should read.
  * A fenced block opened with ```python cell becomes a code cell. ```python cell hidden
    becomes a code cell with its input collapsed. Any other fence stays Markdown.
  * A line ``+++`` starts a new Markdown cell. ``+++ notes`` starts your notes cell: a
    rebuild keeps what you wrote in it.

Safety: the build records a hash of each notebook it writes in ``notebooks/.build/<name>.sha256``.
If a notebook's hash differs (you changed it), the build copies it to
``notebooks/.backup/`` and stops, unless ``--force``. Your notes cell is always kept.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import nbformat
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError

COURSE = Path(__file__).resolve().parent.parent
SRC = COURSE / "src"
NOTEBOOKS = COURSE / "notebooks"
HASHES = NOTEBOOKS / ".build"
BACKUP = NOTEBOOKS / ".backup"
FIGURES = COURSE / "build" / "figures"
NOTES_TAG = "my-notes"

_CELL_FENCE = re.compile(r"^```python cell( hidden)?\s*$")


def parse(text: str) -> list[nbformat.NotebookNode]:
    cells: list[nbformat.NotebookNode] = []
    markdown: list[str] = []
    notes_next = False

    def flush_markdown() -> None:
        nonlocal notes_next
        body = "\n".join(markdown).strip("\n")
        if body:
            cell = nbformat.v4.new_markdown_cell(body)
            if notes_next:
                cell.metadata["tags"] = [NOTES_TAG]
                notes_next = False
            cells.append(cell)
        markdown.clear()

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _CELL_FENCE.match(line)
        if fence:
            flush_markdown()
            code: list[str] = []
            i += 1
            while i < len(lines) and lines[i].rstrip() != "```":
                code.append(lines[i])
                i += 1
            cell = nbformat.v4.new_code_cell("\n".join(code).strip("\n"))
            if fence.group(1):
                cell.metadata["jupyter"] = {"source_hidden": True}
            cells.append(cell)
        elif line.strip() in ("+++", "+++ notes"):
            flush_markdown()
            notes_next = line.strip() == "+++ notes"
        else:
            markdown.append(line)
        i += 1
    flush_markdown()
    return cells


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _notes(path: Path) -> list[str]:
    if not path.exists():
        return []
    old = nbformat.read(path, as_version=4)
    return [c.source for c in old.cells if NOTES_TAG in c.get("metadata", {}).get("tags", [])]


def _export_figures(nb: nbformat.NotebookNode, name: str) -> int:
    folder = FIGURES / name
    shutil.rmtree(folder, ignore_errors=True)
    count = 0
    for index, cell in enumerate(nb.cells):
        for output in cell.get("outputs", []):
            data = output.get("data", {})
            if "image/png" in data:
                folder.mkdir(parents=True, exist_ok=True)
                count += 1
                (folder / f"cell{index:03d}_{count}.png").write_bytes(base64.b64decode(data["image/png"]))
    return count


def build(source: Path, force: bool, timeout: int) -> bool:
    name = source.stem
    target = NOTEBOOKS / f"{name}.ipynb"
    recorded = HASHES / f"{name}.sha256"
    if target.exists() and recorded.exists() and recorded.read_text().strip() != _hash(target):
        BACKUP.mkdir(parents=True, exist_ok=True)
        backup = BACKUP / f"{name}.{datetime.now():%Y%m%d-%H%M%S}.ipynb"
        shutil.copy2(target, backup)
        if not force:
            print(f"✘ {name}: changed by hand since the last build. Saved a copy to {backup}. "
                  "Not overwritten; use --force to rebuild it (your notes cell is kept).")
            return False
        print(f"! {name}: changed by hand; a copy is in {backup}. Rebuilding (--force).")
    kept_notes = _notes(target)

    nb = nbformat.v4.new_notebook()
    nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    nb.metadata["language_info"] = {"name": "python"}
    nb.cells = parse(source.read_text(encoding="utf-8"))
    notes_cells = [c for c in nb.cells if NOTES_TAG in c.metadata.get("tags", [])]
    for cell, text in zip(notes_cells, kept_notes):
        cell.source = text

    started = time.time()
    client = NotebookClient(nb, timeout=timeout, kernel_name="python3",
                            resources={"metadata": {"path": str(NOTEBOOKS)}})
    try:
        client.execute()
    except CellExecutionError as error:
        failed = NOTEBOOKS / f"{name}.FAILED.ipynb"
        nbformat.write(nb, failed)
        print(f"✘ {name}: a cell failed after {time.time() - started:.0f}s. "
              f"The partial notebook is {failed}.\n{str(error)[-3000:]}")
        return False
    for cell in nb.cells:
        cell.metadata.pop("execution", None)
    nbformat.write(nb, target)
    (NOTEBOOKS / f"{name}.FAILED.ipynb").unlink(missing_ok=True)
    HASHES.mkdir(exist_ok=True)
    recorded.write_text(_hash(target) + "\n")
    figures = _export_figures(nb, name)
    print(f"✔ {name}: {len(nb.cells)} cells, {figures} figure(s), {time.time() - started:.0f}s")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("names", nargs="*", help="notebook name prefixes, e.g. 03 or 03_records")
    parser.add_argument("--force", action="store_true", help="overwrite notebooks changed by hand")
    parser.add_argument("--timeout", type=int, default=900, help="seconds one cell may run")
    args = parser.parse_args()
    sources = sorted(SRC.glob("*.md"))
    if args.names:
        sources = [s for s in sources if any(s.stem.startswith(n) for n in args.names)]
    if not sources:
        print("No source matches.")
        return 1
    NOTEBOOKS.mkdir(exist_ok=True)
    ok = True
    for source in sources:
        ok = build(source, args.force, args.timeout) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
