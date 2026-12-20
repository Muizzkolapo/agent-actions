"""The tunings of a project as the dashboard shows them, read from their proposal files.

Each ``agent_io/tune/<action>/proposal.json`` (and its sandbox twin) becomes one entry:
the proposal itself, its diff, the ``--accept`` command to copy, and whether its two
held-back runs can be compared. Nothing here runs a model or writes a file.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from agent_actions.config.sandbox import SANDBOX_DIR, SANDBOX_STORE_SUFFIX
from agent_actions.tune.evaluate import HOLDOUT_DIR, RUNS_DIR, TUNE_DIR
from agent_actions.tune.proposal import DIFF_FILE, PROPOSAL_FILE, SCHEMA_VERSION
from agent_actions.utils.file_handler import find_project_dirs

logger = logging.getLogger(__name__)


def _tune_folders(project_root: Path) -> list[tuple[Path, bool]]:
    """Each ``tune/`` folder of the project, with whether it holds sandbox tunings."""
    found = []
    for io_dir in sorted(find_project_dirs(project_root, lambda n: n.startswith("agent_io"))):
        if not io_dir.is_dir():
            continue
        found.append((io_dir / TUNE_DIR, False))
        found.append((io_dir / SANDBOX_DIR / TUNE_DIR, True))
    return [(folder, in_sandbox) for folder, in_sandbox in found if folder.is_dir()]


def holdout_store(folder: Path, workflow: str, in_sandbox: bool) -> Path:
    """The copy of the store that holds the two held-back runs of the tuning in *folder*."""
    suffix = SANDBOX_STORE_SUFFIX if in_sandbox else ".db"
    return folder / RUNS_DIR / HOLDOUT_DIR / "store" / f"{workflow}{suffix}"


def tuning_folder(project_root: Path, workflow: str, action: str, in_sandbox: bool) -> Path | None:
    """The folder of the last tuning of *action* in *workflow*, or None when there is none."""
    for folder, sandboxed in _tune_folders(project_root):
        candidate = folder / action
        if sandboxed != in_sandbox or not (candidate / PROPOSAL_FILE).is_file():
            continue
        if _read(candidate / PROPOSAL_FILE).get("workflow") == workflow:
            return candidate
    return None


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning("The tuning proposal %s cannot be read and is left out: %s", path, error)
        return {}
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        logger.warning("The tuning proposal %s is from another agac version and is left out", path)
        return {}
    return data


def list_tunings(project_root: Path) -> list[dict[str, Any]]:
    """Every tuning proposal of the project, the newest first."""
    tunings = []
    for folder, in_sandbox in _tune_folders(project_root):
        for path in sorted(folder.glob(f"*/{PROPOSAL_FILE}")):
            proposal = _read(path)
            if not proposal:
                continue
            workflow = str(proposal.get("workflow"))
            action = str(proposal.get("action"))
            diff = path.parent / DIFF_FILE
            command = f"agac tune -w {workflow} -A {action} --accept"
            tunings.append(
                {
                    **proposal,
                    "sandbox": in_sandbox,
                    "folder": str(path.parent.relative_to(project_root)),
                    "diff": diff.read_text(encoding="utf-8") if diff.is_file() else "",
                    # --accept refuses a sandbox proposal, so none is offered.
                    "accept_command": None if in_sandbox else command,
                    "comparable": bool(proposal.get("holdout_check"))
                    and holdout_store(path.parent, workflow, in_sandbox).is_file(),
                }
            )
    tunings.sort(key=lambda t: str(t.get("created_at") or ""), reverse=True)
    return tunings
