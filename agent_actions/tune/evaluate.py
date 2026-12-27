"""Answer a few records with a prompt under test, in a copy of the store, and score them.

Each evaluation copies the workflow's store into its own folder and runs the normal
filtered rerun there (``--rerun ACTION --records FILE``), loading only the tuned action
and what it reads. So the real store, status file and outputs never change, nothing
that reads the action runs, and the answers carry the action's own ``expect:`` verdicts.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import click
import yaml

from agent_actions.config import sandbox
from agent_actions.llm.providers.usage_tracker import stored_usage
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import UNANSWERED, TraceQuery, answer_state
from agent_actions.traces.store import read_traces
from agent_actions.tune.errors import TuneError
from agent_actions.tune.override import TuneOverride, tuning_run
from agent_actions.tune.scoring import Score, score_records, stored_rows

logger = logging.getLogger(__name__)

TUNE_DIR = "tune"
RUNS_DIR = "runs"
# The rounds share one copy of the store, and the two held-back runs another, so Compare
# runs can pair them: a tuning copies the store twice, whatever the number of rounds.
SAMPLE_DIR = "sample"
HOLDOUT_DIR = "holdout"
# A rerun ends 0, or 3 when some records failed: both leave answers to score.
_SCORED_EXIT_CODES = (0, 3)
# Ctrl-C ends the run with this code; the tuning stops with it too.
_EXIT_INTERRUPTED = 130
SANDBOX_SCENARIO = "happy"


@dataclass(frozen=True)
class Workspace:
    """Where one tuning reads from and writes to, and what it loads."""

    project_root: Path
    workflow: str
    action: str
    source_store: Path
    source_status: Path
    folder: Path
    keep: frozenset[str]
    rule_count: int
    gold: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    key_field: str = "id"
    # The tools folder, for a project that names it with -u instead of tool_path.
    user_code: Path | None = None
    # The rules the action is checked against, wherever they are declared.
    rules: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Evaluation:
    label: str
    template: str
    folder: Path
    score: Score
    calls: Mapping[str, int]
    contexts: Mapping[str, str]
    exit_code: int

    @property
    def total_calls(self) -> int:
        return sum(self.calls.values())


def scoped_scenario(project_root: Path, workflow: str, keep: frozenset[str], folder: Path) -> str:
    """The project's sandbox scenario cut to the loaded actions, or the happy preset.

    A tuning run loads only some actions, and a scenario that names another one is
    refused; cutting it keeps its faults and pins for the actions that do run.
    """
    from agent_actions.llm.providers.agac.scenario import project_file

    path = project_file(project_root, workflow)
    if path is None:
        return SANDBOX_SCENARIO
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return str(path)
    if isinstance(data.get("actions"), dict):
        data["actions"] = {k: v for k, v in data["actions"].items() if k in keep}
    if isinstance(data.get("batch"), dict):
        batch = data["batch"]
        if isinstance(batch.get("fail"), list):
            batch["fail"] = [name for name in batch["fail"] if name in keep]
        if isinstance(batch.get("expire"), dict):
            batch["expire"] = {k: v for k, v in batch["expire"].items() if k in keep}
    if isinstance(data.get("records"), list):
        kept = []
        for entry in data["records"]:
            if isinstance(entry, dict) and isinstance(entry.get("actions"), dict):
                entry = {
                    **entry,
                    "actions": {k: v for k, v in entry["actions"].items() if k in keep},
                }
                if not entry["actions"]:
                    continue
            kept.append(entry)
        data["records"] = kept
    folder.mkdir(parents=True, exist_ok=True)
    scoped = folder / "scenario.yml"
    scoped.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(scoped)


def snapshot_store(source: Path, target: Path) -> None:
    """A consistent copy of the store, also while another process writes to it.

    The source opens read-only: closing a writable connection checkpoints its WAL into
    the main file, which changes the project's store while the tuning only reads it.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(
        sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    ) as src:
        with contextlib.closing(sqlite3.connect(target)) as dst:
            src.backup(dst)


def _forget_mock_attempts(store: Path, workspace: Workspace, record_ids: Sequence[str]) -> None:
    """Let the mock see a first attempt: the copy holds the counts of the run it came from.

    A scenario fault that heals on a later attempt would otherwise be healed already.
    """
    backend = SQLiteBackend.create(db_path=str(store), workflow_name=workspace.workflow)
    backend.initialize()
    try:
        sandbox.forget_attempts(backend, workspace.action, record_ids)
    finally:
        backend.close()


@contextlib.contextmanager
def _output_to(log_path: Path) -> Iterator[None]:
    """Send what the run prints to *log_path*; ``agac tune`` prints its own lines."""
    with open(log_path, "w", encoding="utf-8") as log:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            yield


def evaluate(
    workspace: Workspace,
    template: str,
    record_ids: Sequence[str],
    label: str,
    *,
    repair: bool = False,
    judge_votes: int | None = None,
    folder_name: str | None = None,
    fresh: bool = True,
) -> Evaluation:
    """Score *template* on *record_ids* in ``runs/<folder_name or label>/``.

    ``fresh`` False runs in the copy an earlier evaluation made in that folder, so both
    runs are in one store, each under its label.
    """
    # Deferred: the run command imports the whole workflow stack.
    from agent_actions.cli.args import RunCommandArgs
    from agent_actions.cli.run import rerun_selected_records

    folder = workspace.folder / RUNS_DIR / (folder_name or label)
    store = folder / "store" / workspace.source_store.name
    if fresh or not store.exists():
        shutil.rmtree(folder, ignore_errors=True)
        snapshot_store(workspace.source_store, store)
        if workspace.source_status.exists():
            shutil.copy2(workspace.source_status, folder / workspace.source_status.name)
    if sandbox.is_active():
        _forget_mock_attempts(store, workspace, record_ids)
    records_file = folder / "records.txt"
    records_file.write_text("\n".join(record_ids) + "\n", encoding="utf-8")

    override = TuneOverride(
        action=workspace.action,
        prompt=template,
        keep=workspace.keep,
        repair=repair,
        judge_votes=judge_votes,
        rules=workspace.rules,
    )
    args = RunCommandArgs(
        agent=workspace.workflow,
        user_code=workspace.user_code,
        use_tools=False,
        execution_mode="auto",
        concurrency_limit=5,
        record_limit=None,
        file_limit=None,
        fresh=False,
        abandon_in_flight=False,
        refresh_input=False,
        rerun=(workspace.action,),
        model_overrides=(),
        where=None,
        records=str(records_file),
        dry_run=False,
        verify_keys=False,
        wait=False,
        poll=None,
        wait_timeout=None,
        label=label,
    )
    log_path = folder / f"{label}.log"
    exit_code = 0
    scenario = (
        sandbox.scenario_choice(
            scoped_scenario(workspace.project_root, workspace.workflow, workspace.keep, folder)
        )
        if sandbox.is_active()
        else contextlib.nullcontext()
    )
    try:
        with sandbox.isolated_output(folder), tuning_run(override), scenario:
            with _output_to(log_path):
                rerun_selected_records(args, workspace.project_root)
    except SystemExit as stopped:
        if stopped.code == _EXIT_INTERRUPTED:
            raise
        if stopped.code is None:
            exit_code = 0
        else:
            exit_code = stopped.code if isinstance(stopped.code, int) else 1
    except click.ClickException as error:
        raise TuneError(
            f"run {label} stopped: {error.format_message()} (log: {log_path})"
        ) from error
    except Exception as error:
        logger.debug("Tuning run %s raised", label, exc_info=True)
        raise TuneError(f"run {label} stopped: {error} (log: {log_path})") from error
    if exit_code not in _SCORED_EXIT_CODES:
        raise TuneError(f"run {label} ended with exit code {exit_code} (log: {log_path})")
    return _read_back(workspace, template, record_ids, label, folder, store, exit_code)


def _read_back(
    workspace: Workspace,
    template: str,
    record_ids: Sequence[str],
    label: str,
    folder: Path,
    store: Path,
    exit_code: int,
) -> Evaluation:
    backend = SQLiteBackend.create_readonly(store.resolve())
    try:
        traces = backend.trace_store()
        run_id = next(
            (run.run_id for run in traces.runs(workspace.action) if run.label == label), None
        )
        contexts: dict[str, str] = {}
        answered_here: set[str] = set()
        if run_id is not None:
            for trace in read_traces(traces, TraceQuery(action=workspace.action, run=run_id)):
                guid = str(trace.get("source_guid") or "")
                if not guid:
                    continue
                # A failed call leaves a trace and the row an earlier run stored.
                if answer_state(trace) != UNANSWERED:
                    answered_here.add(guid)
                if int(trace.get("attempt") or 0) == 0:
                    contexts[guid] = str(trace.get("llm_context") or "")
        calls: dict[str, int] = {}
        for entry in stored_usage(backend):
            if entry.get("run_id") != run_id or entry.get("action") != workspace.action:
                continue
            for row in entry["rows"]:
                kind = str(row.get("kind"))
                calls[kind] = calls.get(kind, 0) + int(row.get("calls") or 0)
        # A record this run got no answer for still holds the row an earlier run stored.
        rows = (
            row
            for row in stored_rows(backend, workspace.action)
            if str(row.get("source_guid")) in answered_here
        )
        score = score_records(
            rows,
            workspace.action,
            record_ids,
            workspace.rule_count,
            gold=workspace.gold,
            key_field=workspace.key_field,
        )
    finally:
        backend.close()
    return Evaluation(label, template, folder, score, calls, contexts, exit_code)
