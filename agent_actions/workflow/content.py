"""Digests of the project files that an action's config only names.

An edit of a seed file, of the code behind a tool or of a named suite leaves the config as it
was. The stamps of ``executor._READS_STAMPS`` compare the digests made here.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from agent_actions.config.path_config import record_seed_search_folders, resolve_seed_file
from agent_actions.expectations.registry import user_check_file
from agent_actions.llm.providers.tools.builtin import runs_udf
from agent_actions.output.response.expander_merge import rule_entries
from agent_actions.prompt.context.seed_entry import parse_seed_entry
from agent_actions.utils.udf_management.registry import user_udfs

logger = logging.getLogger(__name__)

CODE = "tool_code"
SEED = "seed_data"

# Where ``ProjectContent.read`` leaves, on an action's config, the digests of the files that
# the config only names: a later run compares them as it compares the config itself.
_STAMPS_KEY = "_content_stamps"
_SUITE = "suite"

_NOT_PROJECT_CODE = frozenset({"agent_io", "node_modules", "venv", "site-packages", "__pycache__"})
# What a virtual environment holds, and a conda one, whatever name its folder has.
_ENVIRONMENT = frozenset({"pyvenv.cfg", "conda-meta"})
# The folders of the project root that a run writes.
_GENERATED = frozenset({"artefact", "logs"})
_DISPATCHED = re.compile(r"dispatch_task\(\W*(\w+)")
_WRITES_FILES = re.compile(
    r"\.(?:write\w*|dump|save\w*|to_(?:csv|json|parquet|pickle|excel))\("
    r"|\b(?:sqlite3|shelve|shutil)\b"
    r"|open\([^()]*[\"'][rbt]*[wax+]"
)
_IMPORTS_BY_NAME = re.compile(r"\b(importlib|__import__|runpy)\b")


def digest_of(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()[:16]


def _canonical(value: Any) -> str:
    return json.dumps(typed(value), sort_keys=True)


def typed(value: Any) -> Any:
    """*value* so that JSON encodes two values alike only when a tool would find them equal."""
    if isinstance(value, Mapping):
        pairs = [(_canonical(key), typed(item)) for key, item in value.items()]
        return {"dict": sorted(pairs, key=lambda pair: pair[0])}
    if isinstance(value, (list, tuple)):
        return {type(value).__name__: [typed(item) for item in value]}
    if isinstance(value, (set, frozenset)):
        return {type(value).__name__: sorted(_canonical(item) for item in value)}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return {type(value).__name__: str(value)}


def _stamp(config: Mapping[str, Any], part: str) -> str | None:
    stamps = config.get(_STAMPS_KEY)
    return stamps.get(part) if isinstance(stamps, Mapping) else None


def seed_stamp(config: Mapping[str, Any]) -> str | None:
    """A digest of the seed files *config* names; None when no run read them."""
    return _stamp(config, SEED)


def code_stamp(config: Mapping[str, Any]) -> str | None:
    """A digest of the project code *config* runs, imports included; None when no run read it."""
    return _stamp(config, CODE)


def runs_project_code(config: Mapping[str, Any]) -> bool:
    """Whether *config* runs a function of the project: its guard, a check or a dispatch."""
    return bool(code_stamp(config) or _dispatched_by(config))


def _dispatched_by(config: Mapping[str, Any]) -> set[str]:
    return {name.lower() for name in _DISPATCHED.findall(json.dumps(dict(config), default=str))}


def suite_stamp(config: Mapping[str, Any]) -> str | None:
    """A digest of the rules of the suite *config* names; None when no run read them."""
    return _stamp(config, _SUITE)


class ProjectContent:
    """The files behind each action of one run, read once from the project as the run found it."""

    def __init__(self, project_root: Path) -> None:
        self._root = project_root
        self._files: dict[str, Path] | None = None
        self._digests: dict[Path, str] = {}
        self._below: dict[Path, list[Path]] = {}
        self._names: dict[Path, tuple[set[str], set[str] | None]] = {}

    def read(self, action_configs: Mapping[str, dict[str, Any]]) -> None:
        """Leave on each config the stamps of the files it names."""
        for name, config in action_configs.items():
            config[_STAMPS_KEY] = {
                SEED: self._seed(name, config),
                CODE: self._code(config),
                _SUITE: self._suite(config),
            }

    def _seed(self, name: str, config: Mapping[str, Any]) -> str | None:
        scope = config.get("context_scope")
        entries = scope.get("seed") if isinstance(scope, Mapping) else None
        if not entries:
            return ""
        try:
            folders = record_seed_search_folders(config.get("workflow_config_path"))
            # Each file an entry may choose for a record, the record not being known here.
            found = {
                file: self._digest(resolve_seed_file(file, folders).path)
                for key, raw in entries.items()
                for file in parse_seed_entry(key, raw, name).file_specs()
            }
        except Exception as error:
            logger.debug("Could not read the seed files: %s", error)
            return None
        return digest_of(found)

    def _code(self, config: Mapping[str, Any]) -> str:
        """The project code the action calls: its tool, its guard, the checks of its rules and
        each function that a ``dispatch_task`` in its prompt or schema names.

        A function's code is its file, the project files that file imports, whatever they
        import, and the data files beside them that it names.
        """
        dispatched = _dispatched_by(config)
        called = {str(config.get("conditional_clause")).lower()} | dispatched
        if runs_udf(config):
            called.add(str(config.get("model_name")).lower())
        sources = {Path(meta["file"]) for udf, meta in user_udfs().items() if udf in called}
        if dispatched:
            # The dispatch looks for a file with the name of the function.
            sources |= {
                file
                for dotted, file in self._project_code().items()
                if dotted.rpartition(".")[2].lower() in dispatched
            }
        rules = rule_entries(config.get("expect"), config.get("schema"), self._root)
        checks = {
            user_check_file(str(rule.get("type"))) for rule in rules if isinstance(rule, Mapping)
        }
        sources |= {file for file in checks if file is not None}
        return digest_of(self._reachable(sources)) if sources else ""

    def _suite(self, config: Mapping[str, Any]) -> str:
        """The rules of the suite the action names. Inline rules are in its settings, and the
        rules of its schema file in its schema."""
        expect = config.get("expect")
        if not isinstance(expect, Mapping) or expect.get("suite") is None:
            return ""
        return digest_of(rule_entries(dict(expect), None, self._root))

    def _reachable(self, sources: Iterable[Path]) -> dict[str, str]:
        files = self._project_code()
        waiting = [path.resolve() for path in sources]
        read: dict[str, str] = {}
        seen: set[Path] = set()
        while waiting:
            path = waiting.pop()
            if path in seen:
                continue
            seen.add(path)
            read[self._label(path)] = self._digest(path)
            if path not in self._names:
                self._names[path] = (_data_names(path), _imported(path))
            told, names = self._names[path]
            for beside in self._beside(path) if told else ():
                parts = {
                    *beside.relative_to(path.parent).parts,
                    beside.suffix,
                    f"*{beside.suffix}",
                }
                label = self._label(beside)
                if label.split("/")[0] in _GENERATED:
                    continue
                if beside.suffix not in (".py", ".pyc") and told & parts:
                    read[label] = self._digest(beside)
            waiting += [
                file
                for dotted, file in files.items()
                if names is None or any(_may_be(name, dotted, file, path) for name in names)
            ]
        return read

    def _beside(self, path: Path) -> list[Path]:
        if path.parent not in self._below:
            self._below[path.parent] = _files_below(path.parent)
        return self._below[path.parent]

    def _project_code(self) -> dict[str, Path]:
        """Every Python file of the project, by its dotted name below the project root."""
        if self._files is None:
            self._files = {}
            for path in _files_below(self._root):
                if path.suffix == ".py":
                    parts = path.relative_to(self._root).with_suffix("").parts
                    dotted = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
                    self._files[dotted] = path.resolve()
        return self._files

    def _label(self, path: Path) -> str:
        """*path* as another copy of the project would name it."""
        try:
            return path.relative_to(self._root.resolve()).as_posix()
        except ValueError:
            return path.name

    def _digest(self, path: Path) -> str:
        if path not in self._digests:
            try:
                self._digests[path] = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            except OSError as error:
                self._digests[path] = f"unreadable: {type(error).__name__}"
        return self._digests[path]


def _files_below(folder: Path) -> list[Path]:
    found = []
    for at, folders, names in os.walk(folder):
        if at != str(folder) and not _ENVIRONMENT.isdisjoint([*folders, *names]):
            folders.clear()
            continue
        folders[:] = sorted(
            name for name in folders if not name.startswith(".") and name not in _NOT_PROJECT_CODE
        )
        found += [Path(at) / name for name in sorted(names) if not name.startswith(".")]
    return found


def _may_be(name: str, dotted: str, file: Path, importer: Path) -> bool:
    """Whether the import of *name* in *importer* can be *file*, whose dotted name is *dotted*."""
    if not f".{dotted}".endswith(f".{name}"):
        return False
    # `import json` is a file of the project only from the folder of that file.
    return name.split(".")[0] not in sys.stdlib_module_names or importer.parent in file.parents


def _data_names(path: Path) -> set[str]:
    """Each name in a string of *path*, a part of a path too.

    None where *path* also writes files: one that it writes changes with each run, and the
    code does not say which that is.
    """
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return set()
    if _WRITES_FILES.search(source):
        return set()
    return {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        for name in re.split(r"[/\\]", node.value)
        if name
    }


def _imported(path: Path) -> set[str] | None:
    """The dotted names *path* imports; None when it can import one it names only as it runs."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return None
    if _IMPORTS_BY_NAME.search(source):
        return None
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            named = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = [node.module] if node.module else []
            named = base + [".".join([*base, alias.name]) for alias in node.names]
        else:
            continue
        # A package runs its own file before the module in it.
        names |= {
            ".".join(name.split(".")[:end])
            for name in named
            for end in range(1, name.count(".") + 2)
        }
    return names
