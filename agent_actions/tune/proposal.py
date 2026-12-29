"""The files a tuning leaves, and ``--accept``, which writes the tuned prompt into its block.

A tuning writes ``proposal.json`` (scores per round and on the held-back records, calls,
the verdict), ``prompt.txt`` (the tuned template) and ``diff.txt`` beside its runs. It
never edits ``prompt_store/``; ``--accept`` does, and only when the held-back check
found the tuned prompt better and the block still holds the prompt the tuning started from.
"""

from __future__ import annotations

import difflib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_actions.prompt.handler import PromptLoader
from agent_actions.tune.errors import TuneError
from agent_actions.utils.atomic_write import atomic_text_write

SCHEMA_VERSION = 1
PROPOSAL_FILE = "proposal.json"
PROMPT_FILE = "prompt.txt"
DIFF_FILE = "diff.txt"
PROPOSAL_FILES = (PROPOSAL_FILE, PROMPT_FILE, DIFF_FILE)
BETTER = "better"
NOT_BETTER = "not_better"
UNCHANGED = "unchanged"
_END_TOKEN = "{end_prompt}"


@dataclass(frozen=True)
class PromptSource:
    """The prompt_store block an action's prompt comes from, relative to the project."""

    file: str
    block: str


def find_prompt_source(project_root: Path, template: str) -> PromptSource | None:
    """The one block whose text is *template*; None when no block, or several, hold it.

    A prompt built from includes is not one block's text, so ``--accept`` cannot write it.
    """
    matches = []
    for path in PromptLoader.discover_prompt_files(project_root):
        content = path.read_text(encoding="utf-8")
        for name in dict.fromkeys(PromptLoader.get_all_prompt_names(content)):
            try:
                body = PromptLoader.extract_prompt(content, name)
            except ValueError:
                continue
            if body == template.strip():
                matches.append(PromptSource(str(path.relative_to(project_root)), name))
    return matches[0] if len(matches) == 1 else None


def prompt_diff(current: str, tuned: str) -> str:
    return "".join(
        difflib.unified_diff(
            [line + "\n" for line in current.splitlines()],
            [line + "\n" for line in tuned.splitlines()],
            "current",
            "tuned",
        )
    )


def write_proposal(folder: Path, proposal: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    stamped = {"schema_version": SCHEMA_VERSION, **proposal}
    stamped.setdefault("created_at", datetime.now(UTC).isoformat(timespec="seconds"))
    atomic_text_write(folder / PROMPT_FILE, proposal["tuned_prompt"].rstrip("\n") + "\n")
    atomic_text_write(
        folder / DIFF_FILE, prompt_diff(proposal["current_prompt"], proposal["tuned_prompt"])
    )
    # Last: it is what the other commands read, and it names the files beside it.
    _write_json(folder / PROPOSAL_FILE, stamped)


def _write_json(path: Path, proposal: dict[str, Any]) -> None:
    atomic_text_write(path, json.dumps(proposal, indent=2, ensure_ascii=False) + "\n")


def read_proposal(folder: Path) -> dict[str, Any]:
    path = folder / PROPOSAL_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise TuneError(f"No tuning proposal at {path}: run agac tune first.") from None
    except ValueError as error:
        raise TuneError(f"The tuning proposal {path} cannot be read: {error}") from error
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise TuneError(f"The tuning proposal {path} is from another agac version: tune again.")
    return data


def replace_block(content: str, block: str, template: str) -> str:
    """*content* with the body of ``{prompt block}`` replaced by *template*."""
    start_token = f"{{prompt {block}}}"
    start = content.find(start_token)
    end = content.find(_END_TOKEN, start + len(start_token)) if start != -1 else -1
    if start == -1 or end == -1:
        raise TuneError(f"The block {{prompt {block}}} is gone, or not closed.")
    body_start = start + len(start_token)
    return f"{content[:body_start]}\n{template.strip(chr(10))}\n{content[end:]}"


def accept(project_root: Path, folder: Path) -> PromptSource:
    """Write the tuned prompt of the proposal in *folder* into its prompt_store block."""
    proposal = read_proposal(folder)
    if proposal.get("sandbox"):
        raise TuneError(
            "Nothing written: this proposal comes from a sandbox tuning, whose mock answers "
            "do not depend on the prompt. Tune without --sandbox for a proposal to accept."
        )
    verdict = proposal.get("verdict")
    if verdict != BETTER:
        reason = (
            "no round beat the current prompt"
            if verdict == UNCHANGED
            else "the tuned prompt was not better on the held-back records"
        )
        raise TuneError(
            f"Nothing written: {reason}. The proposal is in {folder / PROMPT_FILE} "
            "if you want to read it or copy it by hand."
        )
    source = proposal.get("prompt_source")
    if not isinstance(source, dict):
        raise TuneError(
            "Nothing written: the action's prompt is not the text of one prompt_store "
            f"block (an include builds it, or two blocks hold it). Copy {folder / PROMPT_FILE} "
            "into the prompt by hand."
        )
    found = PromptSource(str(source["file"]), str(source["block"]))
    path = project_root / found.file
    try:
        content = path.read_text(encoding="utf-8")
        body = PromptLoader.extract_prompt(content, found.block)
    except (OSError, ValueError) as error:
        raise TuneError(
            f"Nothing written: cannot read {{prompt {found.block}}} in {path}: {error}"
        ) from error
    # An accept that died after it wrote the prompt, and before it noted so.
    written = not proposal.get("accepted_at") and body == str(proposal["tuned_prompt"]).strip()
    if body != str(proposal["current_prompt"]).strip() and not written:
        raise TuneError(
            f"Nothing written: {{prompt {found.block}}} in {found.file} changed since the "
            "tuning. Run agac tune again."
        )
    atomic_text_write(path, replace_block(content, found.block, proposal["tuned_prompt"]))
    proposal["accepted_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _write_json(folder / PROPOSAL_FILE, proposal)
    return found
