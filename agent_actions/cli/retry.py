"""Retry command for the Agent Actions CLI.

Retries failed/exhausted records from a specific action forward.
Uses the disposition table to identify what failed and delegates to
the existing workflow execution engine for re-processing.
"""

import datetime
import json
import logging
import traceback
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from rich.text import Text

from agent_actions.cli.args import RetryCommandArgs
from agent_actions.cli.cli_decorators import (
    handles_user_errors,
    label_option,
    requires_project,
    sandbox_option,
    scenario_option,
    workflow_option,
)
from agent_actions.cli.exit_codes import (
    EXIT_CODES,
    EXIT_RECORD_FAILURES,
    EXIT_SUCCESS,
    TRACKER_STATUSES,
    RunOutcome,
    actions_with_record_failures,
    classify_outcome,
    failure_limit_breach_of,
    failure_limit_message,
    report_quota_stop,
)
from agent_actions.cli.rerun_selection import RecordFilter, Selection, select_records
from agent_actions.cli.run import (
    actions_answered_from_a_sample,
    batches_still_open,
    check_declared_outputs,
    report_scenario,
    start_tracked_run,
    write_declared_outputs,
)
from agent_actions.cli.workflow_loader import load_workflow
from agent_actions.config import sandbox
from agent_actions.config.path_config import resolve_project_root
from agent_actions.config.project_paths import ProjectPaths, ProjectPathsFactory
from agent_actions.errors import ProviderQuotaStop
from agent_actions.llm.providers.tools.builtin import knowledge_run
from agent_actions.logging.factory import LoggerFactory
from agent_actions.processing.disposition_gate import (
    answered_by_repair,
    found_by_repair,
    note_cleared_by_repair,
)
from agent_actions.processing.repair_lineage import (
    actions_below,
    keep_notes_at,
    notes_kept_at,
    resume_notes,
)
from agent_actions.record.reasons import BATCH_ABANDONED, HALTED_ON_EXHAUSTED
from agent_actions.storage import get_storage_backend
from agent_actions.storage.backend import (
    DISPOSITION_DEFERRED,
    DISPOSITION_FAILED,
    DISPOSITION_FILTERED,
    DISPOSITION_PASSTHROUGH,
    DISPOSITION_SKIPPED,
    DISPOSITION_SUCCESS,
    DISPOSITION_UNPROCESSED,
    FAILURE_DISPOSITIONS,
    NODE_LEVEL_RECORD_ID,
)
from agent_actions.storage.run_lock import hold_run_lock
from agent_actions.utils.atomic_write import atomic_json_write
from agent_actions.utils.limits import under_the_limits
from agent_actions.utils.terminal_text import printable
from agent_actions.workflow.failure_limit import failure_limit_breach

logger = logging.getLogger(__name__)


def refuse_without_a_store(paths: ProjectPaths, workflow_name: str) -> None:
    """Refuse a workflow whose store does not exist, before anything opens it.

    Opening the store creates the file, and a workflow that has not run holds nothing
    to retry or filter.
    """
    db_path = sandbox.store_file(paths.io_dir, workflow_name)
    if not db_path.exists():
        raise click.ClickException(
            f"No store for workflow '{workflow_name}' at {db_path}. Has it been run?"
        )


_RETRY_MANIFEST_NAME = "_retry_manifest.json"
# What the retry the manifest names noted below each split it re-ran (repair_lineage).
_REPAIR_NOTES_NAME = "_retry_repair_notes.json"


def _manifest_path(store_dir: Path) -> Path:
    """Return the retry manifest file path within the workflow store directory."""
    return store_dir / _RETRY_MANIFEST_NAME


def _notes_path(manifest_file: Path) -> Path:
    return manifest_file.with_name(_REPAIR_NOTES_NAME)


def _write_manifest(
    path: Path,
    from_action: str,
    record_ids: list[str],
    downstream_actions: list[str],
    dispositions: list[dict],
    *,
    put_back_from: str | None = None,
    passed_on: Iterable[str] = (),
) -> str:
    """Write a retry manifest before clearing dispositions, returning its ``created_at``.

    ``put_back_from`` is the ``created_at`` of the manifest a finished re-run narrows to
    what it puts back. It is kept, since the actions that retry left are stamped with it.
    ``passed_on`` are the records the retry gives the readers beside those it names.
    """
    created_at = put_back_from or datetime.datetime.now(datetime.UTC).isoformat()
    manifest: dict[str, Any] = {
        "from_action": from_action,
        "record_ids": sorted(record_ids),
        "downstream_actions": downstream_actions,
        "dispositions": dispositions,
        "passed_on": sorted(passed_on),
        "created_at": created_at,
    }
    if put_back_from:
        manifest["put_back"] = True
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json_write(path, manifest, indent=2)
    return created_at


def _read_manifest(path: Path) -> dict[str, Any] | None:
    """Read and return the retry manifest, or None if absent/corrupt."""
    if not path.exists():
        return None
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data
    except (json.JSONDecodeError, OSError) as e:
        logger.warning("Corrupt retry manifest at %s: %s — ignoring", path, e)
        return None


def _over_failure_limit(workflow: Any, backend: Any, action: str) -> bool:
    """Whether *action* holds more bad records than its ``failure_limit`` allows."""
    setting = (workflow.action_configs.get(action) or {}).get("failure_limit")
    return isinstance(setting, dict) and failure_limit_breach(backend, action, setting) is not None


def _halted_among(failures: dict[str, list[dict]], actions: list[str]) -> list[str]:
    """The *actions* halted by ``on_exhausted: raise``, in order.

    Read from the failures the retry plans over, not from the store, so a dry run sees
    the halt an interrupted retry's snapshot would put back.
    """
    return [
        action
        for action in actions
        if any(
            row.get("record_id") == NODE_LEVEL_RECORD_ID
            and row.get("detail") == HALTED_ON_EXHAUSTED
            for row in failures.get(action, [])
        )
    ]


def _refuse_a_loop(action: str, configs: Mapping[str, Any]) -> None:
    """Stop a filtered rerun that names a loop: its records are stored per iteration."""
    from agent_actions.config.loops import loop_starts

    starts = loop_starts(action, configs)
    if not starts:
        return
    names = ", ".join(f"--rerun {name}" for name in starts)
    raise click.ClickException(
        f"'{action}' is a loop: --where and --records choose the records of one action, and "
        f"a loop stores its records per iteration. Give the action that starts the loop: "
        f"{names}. It answers every iteration and the loop again for those records."
    )


def _stored_rows(backend, action: str):
    """Every row *action* stored, file by file."""
    for relative_path in backend.list_target_files(action):
        yield from backend.read_target(action, relative_path)


def _delete_manifest(path: Path) -> None:
    """Delete the retry manifest and its repair notes once the re-run has reached the end,
    failed or not."""
    for kept in (path, _notes_path(path)):
        try:
            kept.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Could not delete retry manifest %s: %s", kept, e)


class RetryCommand:
    """Retry failed/exhausted records from a given action forward."""

    # Set by `agac run --rerun ACTION --where/--records`: answer the records it matches
    # again from `args.from_action`, whether or not they failed. None for a retry.
    _record_filter: RecordFilter | None = None
    _selection: Selection | None = None
    # The File tools a filtered rerun reaches that something in its range reads.
    _file_tools: Sequence[str] = ()

    def __init__(self, args: RetryCommandArgs, record_filter: RecordFilter | None = None):
        self.args = args
        self._record_filter = record_filter
        self.agent_name = Path(args.agent).stem
        self.console = Console()
        self._abandoned: set[tuple[str, str, str]] = set()
        # What the last pass planned over: the workflow's actions, and its open failures.
        self._execution_order: list[str] = []
        self._open_before: frozenset[tuple[str, str]] = frozenset()
        # Whether a pass ran the workflow to its end.
        self._reran = False
        # Whether the last pass only collected open batches, retrying nothing.
        self._collected = False
        # The workflow whose outputs to write once the last pass ends, if it ended so.
        self._outputs_to_write: tuple[Any, Path | None, list[str]] | None = None

    @property
    def _noun(self) -> str:
        return "Rerun" if self._record_filter is not None else "Retry"

    @property
    def _word(self) -> str:
        """What this command calls itself in a sentence: a retry, or a filtered rerun."""
        return self._noun.lower()

    def _continue_with(self, workflow: Any) -> str:
        """The command that collects a batch this command paused for: the same command, but
        with other failures open a retry starts at those, and is refused over the batch."""
        if self._record_filter is not None:
            return "run"
        if workflow is None:
            return "retry"
        backend = workflow.services.core.action_runner.storage_backend
        return "run" if self._find_failures(backend, workflow.execution_order) else "retry"

    @property
    def _again(self) -> str:
        """How to ask for this command again, as the end of a remedy."""
        return "run the rerun again" if self._record_filter is not None else "retry"

    def execute(self, project_root: Path | None = None) -> None:
        paths = ProjectPathsFactory.create_project_paths(
            self.agent_name, self.args.agent, auto_create=False, project_root=project_root
        )
        refuse_without_a_store(paths, self.agent_name)
        passes = self._retry_while_it_helps if self.args.all else self._retry_once
        if self.args.dry_run:
            code = passes(paths, project_root)
        else:
            try:
                # Before the store is opened: a retry rewrites dispositions and runs the
                # workflow. Held from the first pass of --all to the last.
                with (
                    hold_run_lock(paths.io_dir, self.agent_name),
                    knowledge_run(resolve_project_root(project_root), sandbox.is_active()),
                ):
                    code = passes(paths, project_root)
                    # Once, after the last pass: --all writing after each pass
                    # showed a pass's partial tables and paid for each load.
                    if self._outputs_to_write is not None:
                        workflow, root, ran = self._outputs_to_write
                        sampled = actions_answered_from_a_sample(workflow)
                        if sampled:
                            # A trial run's answers: a replace output would hold only them.
                            click.echo(
                                f"Outputs not written: {', '.join(sampled)} answered a sample "
                                "(a --record-limit or --file-limit run). Write them with "
                                f"agac export -w {self.args.agent} once every record is "
                                "answered."
                            )
                        else:
                            write_declared_outputs(workflow, root, self.args.agent)
                            if self._selection is not None:
                                self._note_appended_outputs(workflow, ran)
            except ProviderQuotaStop as stop:
                # Its manifest stays, as after an interrupt, so the next retry resumes it.
                report_quota_stop(stop)
                code = EXIT_CODES[RunOutcome.QUOTA_STOP]
            finally:
                # One line counts every pass. When no pass ended, it is printed only
                # after the mock answered a call.
                report_scenario(only_after_calls=not self._reran)
        if code != EXIT_SUCCESS:
            raise SystemExit(code)

    def _retry_once(self, paths: ProjectPaths, project_root: Path | None) -> int:
        outcome = self._retry(paths, project_root)
        return EXIT_SUCCESS if outcome is None else EXIT_CODES[outcome]

    def _retry_while_it_helps(self, paths: ProjectPaths, project_root: Path | None) -> int:
        """`--all`: retry from the earliest failure, again while a pass closes an open failure.

        A failure is an (action, record) pair, so a pass that repairs records at one action
        helps even when they fail at the next one. Stops when none is left, when a pass closes
        none, when a pass leaves failures an earlier pass left (so it cannot cycle), or at
        ``--max-passes``; a pass that paused ends it too, since nothing can be retried over
        a batch nobody has collected. Collecting the batch of an earlier command is no pass.
        """
        code = EXIT_SUCCESS
        done = 0
        seen: list[frozenset[tuple[str, str]]] = []
        while True:
            outcome = self._retry(paths, project_root)
            if self.args.dry_run:
                self.console.print(
                    f"[yellow]--all: {len(self._open_before)} open failure(s). Each pass "
                    f"retries from the earliest action that holds one, while a pass closes one."
                    f"[/yellow]"
                )
                return EXIT_SUCCESS
            if outcome is None:
                return code
            left = self._open_failures(paths)
            code = EXIT_CODES[outcome]
            if code == EXIT_SUCCESS and left:
                code = EXIT_RECORD_FAILURES
            stopped = (RunOutcome.PAUSED_FOR_BATCH, RunOutcome.PAUSED, RunOutcome.FAILURE_LIMIT)
            if self._collected:
                # Collecting what an earlier command sent closes no failure, and is no pass.
                if outcome not in (RunOutcome.SUCCESS, RunOutcome.RECORD_FAILURES) or not left:
                    return code
                continue
            done += 1
            before = self._open_before
            seen.append(before)
            self.console.print(f"\n[bold]Pass {done}: {len(left)} open failure(s) left[/bold]")
            if outcome in stopped or not left:
                return code
            if before <= left:
                self.console.print(
                    f"[yellow]Pass {done} closed none of the open failures "
                    f"({len(before)} before it, {len(left)} after). Stopping.[/yellow]"
                )
                return code
            if left in seen:
                self.console.print(
                    f"[yellow]Pass {done} left the same open failures as an earlier pass. "
                    f"Stopping.[/yellow]"
                )
                return code
            if self.args.max_passes is not None and done >= self.args.max_passes:
                self.console.print(
                    f"[yellow]Stopped at --max-passes {self.args.max_passes} with {len(left)} "
                    f"open failure(s) left.[/yellow]"
                )
                return code

    def _open_failures(self, paths: ProjectPaths) -> frozenset[tuple[str, str]]:
        """The failures `_find_failures` finds in the store now, over every action."""
        backend = get_storage_backend(
            workflow_path=str(paths.io_dir.parent),
            workflow_name=self.agent_name,
        )
        backend.initialize()
        return _open_pairs(self._find_failures(backend, self._execution_order))

    def _retry(self, paths: ProjectPaths, project_root: Path | None) -> RunOutcome | None:
        """One retry. The outcome of its re-run, or None when it re-ran nothing."""
        self._collected = False
        backend = get_storage_backend(
            workflow_path=str(paths.io_dir.parent),
            workflow_name=self.agent_name,
        )
        backend.initialize()

        store_dir = sandbox.store_file(paths.io_dir, self.agent_name).with_suffix("")
        manifest_file = _manifest_path(store_dir)
        prior_manifest = _read_manifest(manifest_file)

        # read_only in BOTH modes: _find_failures below reads the disposition
        # rows the startup reset would have cleared, and the non-dry-run path
        # makes its own status transitions once it knows what to retry.
        workflow = load_workflow(
            self.agent_name,
            paths,
            project_root,
            sends_requests=not self.args.dry_run,
            read_only=True,
        )
        execution_order = list(workflow.execution_order)
        self._execution_order = execution_order
        self._open_before = frozenset()
        state_mgr = workflow.services.core.state_manager

        resumed = self._left_by_an_interrupted_retry(prior_manifest, state_mgr)
        restoring = self._snapshot_to_restore(prior_manifest, resumed, state_mgr)
        # Read before the restore deletes them with the manifest.
        notes_to_resume = notes_kept_at(
            _notes_path(manifest_file), (prior_manifest or {}).get("created_at")
        )
        never_run_since = self._not_run_since_an_interrupted_retry(resumed, state_mgr)
        if self._refused_below_a_stopped_retry(
            prior_manifest, bool(restoring or never_run_since), execution_order
        ):
            return None
        self._name_live_rows_it_overwrites(backend, restoring, manifest_file)
        outputs_checked = False
        if prior_manifest and self.args.dry_run:
            self.console.print(
                "[yellow]Found incomplete retry manifest — prior retry was interrupted. "
                f"A {self._word} would restore {len(restoring)} disposition(s) first, and this "
                "plan counts them.[/yellow]"
            )
        elif prior_manifest:
            # Before the restore writes, so an output that cannot be written leaves the
            # store as it was.
            check_declared_outputs(workflow, project_root)
            outputs_checked = True
            self.console.print(
                "[yellow]Found incomplete retry manifest — "
                "prior retry was interrupted. Restoring dispositions...[/yellow]"
            )
            for row in restoring:
                backend.set_disposition(
                    row["action_name"],
                    row["record_id"],
                    row["disposition"],
                    reason=row.get("reason"),
                    relative_path=row.get("relative_path"),
                    detail=row.get("detail"),
                    input_snapshot=row.get("input_snapshot"),
                )
            # The manifest and its notes stay until this retry writes its own: one that
            # stops short of that leaves the stopped retry for the next to resume.
            self.console.print(
                f"[cyan]Restored {len(restoring)} disposition(s). "
                f"Proceeding with {self._word}.[/cyan]"
            )

        unwritten = restoring if self.args.dry_run else []
        unwritten = unwritten + self._settle_lost_dispositions(
            backend, state_mgr, execution_order, resumed
        )
        failures = self._find_failures(backend, execution_order, unwritten)
        if self._record_filter is not None:
            self._selection = self._select(self._record_filter, backend, workflow, execution_order)
            if not self._selection.named:
                return None
            # The plan is the selection alone: a record that failed elsewhere keeps its
            # failure for `agac retry`, as every record this rerun did not name keeps its row.
            first = self._selection.starts[0]
            self.args = self.args.model_copy(update={"from_action": first})
            failures = {first: self._selection.as_plan_rows()}

        if not failures:
            found = self._failures_when_none_is_recorded(
                backend, state_mgr, execution_order, unwritten
            )
            if found is None:
                return None
            if not found:
                return self._nothing_failed(paths, project_root, backend, execution_order)
            failures = found
        self._open_before = _open_pairs(failures)

        from_action = self.args.from_action
        if from_action:
            if from_action not in execution_order:
                raise click.ClickException(
                    f"Action '{from_action}' not found in execution order: {execution_order}"
                )
        else:
            for action in execution_order:
                if action in failures:
                    from_action = action
                    break

        if not from_action:
            self.console.print("[green]No actionable failures found.[/green]")
            return None

        target_records = failures.get(from_action, [])
        if not target_records:
            self.console.print(
                f"[yellow]No failed records at action '{from_action}'. Nothing to retry.[/yellow]"
            )
            return None
        if self.args.record:
            target_records = [r for r in target_records if r["record_id"] == self.args.record]
            if not target_records:
                raise click.ClickException(
                    f"Record '{self.args.record}' not found in failed records "
                    f"for action '{from_action}'"
                )

        from_idx = execution_order.index(from_action)
        downstream_actions = execution_order[from_idx:]
        made_below: set[str] = set()
        if self._selection is not None:
            # Only what reads the action: a branch beside it holds the same records
            # and would answer them again for nothing.
            starts = set(self._selection.starts)
            below = {a for start in starts for a in actions_below(backend, start)}
            downstream_actions = [a for a in downstream_actions if a in starts or a in below]
            self._file_tools = self._file_tools_something_reads(
                downstream_actions, workflow.services.core.action_runner.action_configs or {}
            )
            self._selection.add_splits_beside(
                row
                for action in execution_order
                if action not in downstream_actions
                and set(downstream_actions) & set(actions_below(backend, action))
                for row in _stored_rows(backend, action)
            )
            made_below = set(self._selection.made_from)
        self._display_retry_plan(
            from_action, target_records, execution_order, failures, downstream_actions
        )
        self._note_file_tools(
            downstream_actions,
            workflow.services.core.action_runner.action_configs or {},
            lambda action: actions_below(backend, action),
        )
        record_ids = {r["record_id"] for r in target_records} | made_below
        above_limit = [a for a in execution_order if _over_failure_limit(workflow, backend, a)]
        breached = next((a for a in above_limit if a in downstream_actions), None)
        # A failure limit stopped the run at one of them, so the actions after it may hold
        # no answer. A rerun answers its selection alone, and `--record` that record.
        over_limit = None if self.args.record or self._selection is not None else breached
        self._refuse_below_a_kept_failure_limit(
            [a for a in above_limit if a not in downstream_actions and state_mgr.is_completed(a)]
        )
        repairing = (
            set()
            if over_limit
            else self._records_this_repair_may_process(record_ids, downstream_actions, failures)
        )
        owed = self._batches_owed(backend, downstream_actions)
        passed_on: set[str] = set()

        # Above the dry-run return as well as the manifest: a refusal costs nothing
        # here, and a dry run that withheld it would describe a retry that is not
        # going to happen. Unfinished actions first, since abandoning a batch writes.
        # Every action, not only the range: the run executes whatever is not complete.
        if repairing:
            holding = {action for action, *_ in owed}
            readers = workflow.services.core.action_executor.readers_of
            self._refuse_to_narrow_the_unfinished(
                state_mgr,
                backend,
                [a for a in execution_order if a not in resumed],
                halted=_halted_among(failures, downstream_actions),
                holding_a_batch=holding,
                reading_a_batch={reader for action in holding for reader in readers(action)},
                above_limit=breached,
            )
            passed_on = self._passed_on_to_what_never_ran(
                state_mgr, backend, workflow.services.core.action_executor, repairing
            )
            if resumed:
                # The failed action may have completed since, and then says nothing of them.
                passed_on |= self._not_seen_by_all(
                    backend, never_run_since, set((prior_manifest or {}).get("passed_on", ()))
                )
            repairing |= passed_on
        elif over_limit:
            self.console.print(
                f"\n[cyan]{over_limit} is above its failure_limit, so this retry resumes "
                f"{'it' if over_limit == from_action else from_action} in full: it and the "
                f"actions after it run on every record they hold no stored answer for, not "
                f"only those listed.[/cyan]"
            )
        elif _halted_among(failures, [from_action]):
            self.console.print(
                f"\n[cyan]{from_action} is halted by on_exhausted: raise, so this retry "
                f"resumes it in full: it and the actions after it run on every record they "
                f"hold no stored answer for, not only those listed. What it answered in the "
                f"file it halted in was never stored, so it is asked again.[/cyan]"
            )
        # Once there is something to retry, and before a settled batch, the manifest and
        # the cleared dispositions, so an output that cannot be written leaves the store
        # as it was, and a dry run says so.
        if not outputs_checked:
            check_declared_outputs(workflow, project_root)
        self._settle_batches_in_flight(backend, owed)

        if self.args.dry_run:
            self.console.print("\n[yellow]Dry run — no changes made.[/yellow]")
            return None

        logger.info(
            "Clearing dispositions for retry: records=%s, actions=%s. "
            "If the re-run fails, run 'retry' again to resume.",
            sorted(record_ids),
            downstream_actions,
        )

        executor = workflow.services.core.action_executor
        repaired_above = self._repaired_above(executor, downstream_actions, repairing, failures)

        # Snapshot dispositions BEFORE clearing — this is the crash-recovery payload.
        snapshot_dispositions: list[dict] = []
        for action in downstream_actions:
            rows = backend.get_disposition(action)
            decided_again = record_ids | repaired_above.get(action, set())
            snapshot_dispositions.extend(r for r in rows if r.get("record_id") in decided_again)

        # Write manifest — if this fails, we abort (no dispositions cleared).
        created_at = _write_manifest(
            manifest_file,
            from_action,
            list(record_ids),
            downstream_actions,
            snapshot_dispositions,
            passed_on=passed_on,
        )

        workflow.set_retried_records(repairing)
        runner_backend = workflow.services.core.action_runner.storage_backend
        note_cleared_by_repair(runner_backend, record_ids - {NODE_LEVEL_RECORD_ID})
        resume_notes(runner_backend, notes_to_resume, never_run_since)
        keep_notes_at(runner_backend, _notes_path(manifest_file), created_at)

        answered_again = self._answers_again(from_action, downstream_actions, record_ids, failures)
        readers = {name for start in answered_again for name in executor.readers_of(start)}
        cleared = self._clear_for_the_rerun(
            backend,
            downstream_actions,
            record_ids,
            repairing,
            beside=set(downstream_actions) - answered_again - readers,
        )
        for action in downstream_actions:
            if below := repaired_above.get(action, set()) - record_ids:
                backend.clear_dispositions_batch(action, sorted(below))
        repaired = self._answers_again(from_action, downstream_actions, repairing, failures)
        self._forget_at_actions_taken_out(
            backend, executor, answered_again | repaired, record_ids | repairing
        )

        self.console.print(
            f"\n[cyan]Cleared {cleared} disposition(s) for "
            f"{len(record_ids - {NODE_LEVEL_RECORD_ID})} record(s) "
            f"across {len(downstream_actions)} action(s).[/cyan]"
        )

        self.console.print("\n[bold]Re-running workflow...[/bold]\n")

        # Reset action-level status for downstream actions to PENDING so the
        # coordinator doesn't skip them as "already completed." Stamped, so a retry
        # resuming this one after an interrupt knows which it left that way.
        # Deferred import: avoid circular import at module load time.
        from agent_actions.workflow.managers.state import REPAIRED_BY, ActionStatus

        for action in downstream_actions:
            state_mgr.update_status(action, ActionStatus.PENDING, **{REPAIRED_BY: created_at})

        outcome = self._run_tracked(
            workflow,
            project_root,
            after_run=lambda: self._put_back_what_the_repair_never_answered(
                backend,
                workflow,
                manifest_file,
                created_at,
                from_action,
                downstream_actions,
                record_ids,
                snapshot_dispositions,
                halted_above=_halted_among(failures, execution_order[:from_idx]),
            ),
        )

        # The repair ran to the end, so the dispositions on disk are the current
        # truth whatever the outcome; replaying the snapshot over them would
        # reinstate the failures this run just re-decided.
        _delete_manifest(manifest_file)

        self._report(outcome, state_mgr, execution_order, workflow)
        self._reran = True
        self._keep_outputs_to_write(outcome, workflow, project_root, downstream_actions)
        return outcome

    def _run_tracked(
        self,
        workflow: Any,
        project_root: Path | None,
        after_run: Callable[[], None] = lambda: None,
    ) -> RunOutcome:
        """Run *workflow* as one pass of this run in the run history; *after_run* ends the pass."""
        state_mgr = workflow.services.core.state_manager
        tracker, run_id = start_tracked_run(
            workflow, self.agent_name, project_root, self.args.label
        )

        outcome = RunOutcome.FAILED
        error_message = None
        try:
            workflow.run()
            after_run()
            outcome = classify_outcome(state_mgr, workflow.execution_order, workflow)
        except ProviderQuotaStop as stop:
            outcome = RunOutcome.QUOTA_STOP
            error_message = str(stop)
            raise
        except Exception:
            error_message = traceback.format_exc()
            raise
        finally:
            try:
                tracker.finalize_workflow_run(
                    run_id=run_id, status=TRACKER_STATUSES[outcome], error_message=error_message
                )
            except Exception as track_error:
                logger.warning(
                    "Could not finalize retry run tracking: %s",
                    track_error,
                    exc_info=True,
                )

            try:
                LoggerFactory.flush()
            except Exception as e:
                logger.debug("Failed to flush event handlers: %s", e, exc_info=True)
        return outcome

    def _keep_outputs_to_write(
        self, outcome: RunOutcome, workflow: Any, project_root: Path | None, ran: list[str]
    ) -> None:
        # An isolated run (agac tune) writes no output and says nothing about one.
        self._outputs_to_write = (
            (workflow, project_root, ran)
            if outcome in (RunOutcome.SUCCESS, RunOutcome.RECORD_FAILURES)
            and not sandbox.is_isolated()
            else None
        )

    def _nothing_failed(
        self,
        paths: ProjectPaths,
        project_root: Path | None,
        backend: Any,
        execution_order: list[str],
    ) -> RunOutcome | None:
        """With no failure to retry: collect what is still out, or say that nothing is."""
        still_open = batches_still_open(paths.io_dir, self.agent_name)
        open_actions = [name for name in still_open if name in execution_order]
        if left := [name for name in still_open if name not in execution_order]:
            self.console.print(
                f"[yellow]Batch job(s) are open for {', '.join(left)}, which this "
                "workflow does not run any more. Put the action back to collect them, or "
                "give them up with agac run --fresh --abandon-in-flight.[/yellow]"
            )
        if open_actions and (self.args.record or self.args.from_action):
            # Collecting goes on with the whole workflow, which these do not ask for.
            self.console.print(
                "[yellow]No failed or exhausted records found. Nothing to retry, but "
                f"batch job(s) are still open for: {', '.join(open_actions)}. Collect "
                f"them with: agac retry -w {self.agent_name}{sandbox.run_flags()}[/yellow]"
            )
            return None if self.args.dry_run else RunOutcome.PAUSED_FOR_BATCH
        if open_actions:
            from agent_actions.workflow.coordinator import options_of_the_last_run

            return self._collect_open_batches(
                paths, project_root, open_actions, options_of_the_last_run(backend)
            )
        self.console.print(
            "[green]No failed or exhausted records found. Nothing to retry.[/green]"
        )
        return None

    def _collect_open_batches(
        self,
        paths: ProjectPaths,
        project_root: Path | None,
        open_actions: list[str],
        options: dict[str, Any],
    ) -> RunOutcome | None:
        """Go on with a run paused for a batch, as `agac run` does: collect what came back.

        This is how a retry that exited 4 goes on when it is given again, as the exit code
        promises. Nothing is cleared and no record is retried; a batch still out pauses
        the pass again. *options* are the limits and models of the run that sent it: under
        others, its actions would be reset and the batch given up.
        """
        listing = ", ".join(open_actions)
        if self.args.dry_run:
            self.console.print(
                f"[cyan]No failed or exhausted records found. Batch job(s) are still open "
                f"for: {listing}. A {self._word} would collect them, as agac run does.[/cyan]"
            )
            return None
        self.console.print(
            f"[cyan]No failed or exhausted records found. Batch job(s) are still open for: "
            f"{listing}. Collecting them, as agac run does.[/cyan]"
        )
        given = {name: value for name, value in options.items() if name != "environment"}
        with under_the_limits(options.get("environment") or {}):
            workflow = load_workflow(
                self.agent_name, paths, project_root, sends_requests=True, **given
            )
            # A store of an earlier release does not hold the limits of the environment.
            workflow.keep_answers_under_any_limit()
            outcome = self._run_tracked(workflow, project_root)
        order = list(workflow.execution_order)
        self._report(outcome, workflow.services.core.state_manager, order, workflow)
        self._reran = True
        self._collected = True
        self._keep_outputs_to_write(outcome, workflow, project_root, order)
        return outcome

    @staticmethod
    def _file_tools_something_reads(
        downstream_actions: list[str], action_configs: dict[str, dict[str, Any]]
    ) -> list[str]:
        from agent_actions.processing.helpers import replaces_its_file_whole

        return [
            action
            for action in downstream_actions[:-1]
            if replaces_its_file_whole(action_configs.get(action) or {})
        ]

    def _note_appended_outputs(self, workflow, downstream_actions: list[str]) -> None:
        """Say which append tables still hold the answers this rerun replaced.

        An append skips a key the table holds, so a record answered again is not
        written to it.
        """
        declared = (workflow.config.manager.user_config or {}).get("outputs") or []
        stale = [
            str(output.get("table"))
            for output in declared
            if isinstance(output, dict)
            and output.get("mode") == "append"
            and output.get("action") in downstream_actions
        ]
        if stale:
            self.console.print(
                f"[yellow]Note: {', '.join(stale)} is written with mode: append, which "
                "skips a key the table holds, so it still holds the earlier answer of each "
                "record answered again. Use mode: merge to have the new answer replace it."
                "[/yellow]"
            )

    def _report(
        self, outcome: RunOutcome, state_mgr, execution_order: list[str], workflow: Any = None
    ) -> None:
        """Print the sentence for *outcome*; the exit code is read from the outcome alone."""
        breach = failure_limit_breach_of(workflow)
        if breach is not None:
            self.console.print(
                f"\n[red]{escape(failure_limit_message(breach, self.agent_name))}[/red]",
                soft_wrap=True,
            )
        elif outcome is RunOutcome.FAILED:
            self._report_failures(state_mgr, execution_order)
        elif outcome is RunOutcome.RECORD_FAILURES:
            partial = actions_with_record_failures(state_mgr, execution_order)
            self.console.print(
                f"\n[yellow]{self._noun} finished with failed or exhausted records in: "
                f"{', '.join(partial)}.[/yellow]"
            )
        elif outcome is RunOutcome.PAUSED_FOR_BATCH:
            waiting = state_mgr.get_batch_submitted_actions(execution_order)
            then = (
                "Waiting for them to be collected."
                if self.args.collected_after
                else f"Collect them with: agac {self._continue_with(workflow)} -w "
                f"{self.agent_name}{sandbox.run_flags()}"
            )
            self.console.print(
                f"\n[cyan]{self._noun} paused - batch job(s) submitted for: "
                f"{', '.join(waiting)}. {then}[/cyan]"
            )
        elif outcome is RunOutcome.PAUSED:
            self.console.print(
                f"\n[cyan]{self._noun} paused before every action finished. "
                f"Continue with: agac run -w {self.agent_name}{sandbox.run_flags()}[/cyan]"
            )
        else:
            if self._selection is not None:
                widened = (
                    f" A File tool in the range ({', '.join(self._file_tools)}) also had "
                    "what reads it answer again each record whose row it wrote differently."
                    if self._file_tools
                    else ""
                )
                self.console.print(
                    f"\n[green]Rerun complete: {len(self._selection.matched)} record(s) of "
                    f"'{self._selection.action}' answered again there and at what reads it; "
                    f"{self._selection.kept} kept their answers.{widened}[/green]"
                )
            else:
                self.console.print("\n[green]Retry complete.[/green]")

    def _answers_again(
        self,
        from_action: str,
        downstream_actions: list[str],
        record_ids: set[str],
        failures: dict[str, list[dict]],
    ) -> set[str]:
        """The actions whose answers the retry replaces: where it starts, and each later one
        that failed on a record it retries. What reads them answers again too."""
        records = record_ids - {NODE_LEVEL_RECORD_ID}
        return {
            from_action,
            *(self._selection.starts if self._selection is not None else ()),
            *(
                action
                for action in downstream_actions
                if any(row["record_id"] in records for row in failures.get(action, []))
            ),
        }

    @staticmethod
    def _repaired_above(
        executor: Any,
        downstream_actions: list[str],
        repairing: set[str],
        failures: dict[str, list[dict]],
    ) -> dict[str, set[str]]:
        """At each action, the records that the repair answers again at one of these above it."""
        above: dict[str, set[str]] = {}
        for action in downstream_actions:
            failed = {row["record_id"] for row in failures.get(action, [])} & repairing
            for reader in executor.readers_of(action) if failed else ():
                above.setdefault(reader, set()).update(failed)
        return above

    @staticmethod
    def _forget_at_actions_taken_out(
        backend: Any, executor: Any, answered_again: set[str], records: set[str]
    ) -> None:
        """An action that an edit took out holds answers to what this repair answers again."""
        records = records - {NODE_LEVEL_RECORD_ID}
        left = [executor.readers_left_out_of_the_workflow(action) for action in answered_again]
        for name in {name for names in left for name in names}:
            backend.clear_dispositions_batch(name, sorted(records))
            backend.clear_checkpoint_records(name, source_guids=records)

    @staticmethod
    def _clear_for_the_rerun(
        backend,
        downstream_actions: list[str],
        record_ids: set[str],
        repairing: set[str],
        beside: Container[str] = (),
    ) -> int:
        """Forget, at each action the retry runs, what it is asked to decide again.

        The checkpoint rows cleared are those of the records whose dispositions are: a
        record keeping its `success` keeps the row that says it was answered after its
        stored file, or that is its only answer where none was stored. Clearing it carried
        the stored row an edit had replaced, or asked the record again. An action *beside*
        the retry keeps its answers too: nothing that it reads changes.
        """
        cleared = 0
        for action in downstream_actions:
            kept: set[str] = set()
            if action in beside:
                answered = backend.get_disposition(
                    action, disposition=DISPOSITION_SUCCESS, snapshots=False
                )
                kept = {row["record_id"] for row in answered}
            forgetting = (record_ids | repairing) - {NODE_LEVEL_RECORD_ID} - kept
            for record_id in record_ids - kept:
                cleared += backend.clear_disposition(action, record_id=record_id)
            # Clear node-level disposition so the executor doesn't see a
            # stale action-level FAILED/SKIPPED signal.
            backend.clear_disposition(action, record_id=NODE_LEVEL_RECORD_ID)
            backend.clear_checkpoint_records(action, source_guids=forgetting)
            # A registry entry not yet collected hands this repair the prior batch id
            # instead of its own narrowed submission, and the collecting run replays
            # that batch whole.
            backend.clear_batch_state(action)
        return cleared

    def _put_back_what_the_repair_never_answered(
        self,
        backend,
        workflow,
        manifest_file: Path,
        created_at: str,
        from_action: str,
        downstream_actions: list[str],
        cleared_ids: set[str],
        cleared_rows: list[dict],
        halted_above: list[str] = (),  # type: ignore[assignment]
    ) -> None:
        """Put back what was cleared for a record the re-run never answered at *from_action*.

        A repair selects records by the source_guid they arrive with, so a failure under
        an id no input carries — an earlier release's batch target_id, one set by hand, a
        record whose input is gone — is cleared and never re-decided, as is one in a file
        that failed or at an action that did not finish. Left cleared, it is forgotten and
        the action reads complete over the row it still holds. Each action gets its rows
        for such a record back unless it answered or decided the record itself: a file
        that fails after writing its records' dispositions has decided them.
        """
        runner_backend = workflow.services.core.action_runner.storage_backend

        def settled(action: str) -> set[str]:
            decided = {
                row["record_id"] for row in backend.get_disposition(action, snapshots=False)
            }
            return decided | answered_by_repair(runner_backend, action)

        never_answered = cleared_ids - settled(from_action) - {NODE_LEVEL_RECORD_ID}
        if self._selection is not None:
            never_answered = self._selection.with_rows_of(never_answered)
        if not never_answered:
            return
        put_back: list[dict] = []
        for action in downstream_actions:
            unsettled = never_answered - settled(action)
            put_back.extend(
                row
                for row in cleared_rows
                if row["action_name"] == action and row["record_id"] in unsettled
            )
        # From here an interruption restores these rows, and nothing the re-run decided.
        _write_manifest(
            manifest_file,
            from_action,
            list(never_answered),
            downstream_actions,
            put_back,
            put_back_from=created_at,
        )
        backend.set_dispositions_batch(
            [
                (
                    row["action_name"],
                    row["record_id"],
                    row["disposition"],
                    row.get("reason"),
                    row.get("relative_path"),
                    row.get("input_snapshot"),
                    row.get("detail"),
                )
                for row in put_back
            ]
        )

        # Deferred import: avoid circular import at module load time.
        from agent_actions.workflow.managers.state import ActionStatus

        state_mgr = workflow.services.core.state_manager
        ran_to_the_end = state_mgr.get_status(from_action) in {
            ActionStatus.COMPLETED,
            ActionStatus.COMPLETED_WITH_FAILURES,
            ActionStatus.SKIPPED,
            ActionStatus.BATCH_SUBMITTED,
        }
        for action in dict.fromkeys(row["action_name"] for row in put_back):
            # The run read the action complete without these; read it again as the
            # executor does, so it does not stay complete over the failures it holds.
            if state_mgr.get_status(action) == ActionStatus.COMPLETED and backend.get_failed_items(
                action
            ):
                state_mgr.update_status(
                    action,
                    ActionStatus.COMPLETED_WITH_FAILURES
                    if backend.has_successful_items(action)
                    else ActionStatus.FAILED,
                )

        if not ran_to_the_end:
            self._say_unrepaired(
                from_action,
                never_answered,
                f"were not repaired, because '{from_action}' did not finish, and their "
                f"failures stand",
                "Fix what stopped it and run retry again.",
            )
            return
        readers = workflow.services.core.action_executor.readers_of
        halted = [h for h in halted_above if from_action in readers(h)]
        if state_mgr.get_status(from_action) == ActionStatus.SKIPPED and halted:
            named = ", ".join(f"'{h}'" for h in halted)
            self._say_unrepaired(
                from_action,
                never_answered,
                f"were not repaired, because '{from_action}' was skipped: {named} is halted "
                f"by on_exhausted: raise, and a halted action is not re-run, so their "
                f"failures stand",
                f"Resume the halt with `agac retry --from {halted[0]}`, which runs "
                f"'{from_action}' again on every record it holds no stored answer for.",
            )
            return
        if self._selection is not None:
            never_answered -= self._selection.made_from.keys()
        found = found_by_repair(runner_backend, from_action)
        self._say_unrepaired(
            from_action,
            never_answered & found,
            f"were in a file '{from_action}' failed to process, so nothing repaired them "
            f"and their failures stand",
            "The run log names the error: fix it and run retry again.",
        )
        self._say_unrepaired(
            from_action,
            never_answered - found,
            "were not in its input, so nothing repaired them and their failures stand",
            "Retry selects a record by the source_guid it arrives with. Where a record's "
            "input is gone, restore it as it was; an id no input carries, such as a target "
            "id an earlier release recorded or one set by hand, is cleared only by starting "
            "over with `agac run --fresh`.",
        )

    def _say_unrepaired(self, action: str, record_ids: set[str], what: str, remedy: str) -> None:
        if not record_ids:
            return
        named = sorted(record_ids)
        listing = ", ".join(named[:10]) + (
            f" and {len(named) - 10} more" if len(named) > 10 else ""
        )
        self.console.print(
            f"\n[yellow]{len(named)} record(s) named at '{action}' {what}: {listing}. "
            f"{remedy}[/yellow]"
        )

    def _report_failures(self, state_mgr, execution_order: list[str]) -> None:
        failed = state_mgr.get_failed_actions(execution_order)
        skipped = state_mgr.get_skipped_actions(execution_order)
        self.console.print(
            f"\n[red]{self._noun} finished with failures for: {self.agent_name}[/red]"
        )
        self.console.print(f"  Failed actions: {', '.join(failed)}")
        if skipped:
            self.console.print(f"  Skipped actions: {', '.join(skipped)}")

    def _settle_lost_dispositions(
        self, backend, state_mgr, execution_order: list[str], resumed: set[str]
    ) -> list[dict]:
        """Write the dispositions a collect pass stored rows for but could not record.

        Those records kept ``deferred``, which no retry starts from, so a failure among
        them would never be found (``lost_dispositions``). Only completed actions hold
        them; nothing is submitted again. A dry run writes nothing and returns them, to be
        planned over as written.
        """
        from agent_actions.workflow.managers.batch import (
            lost_dispositions,
            settle_lost_dispositions,
        )
        from agent_actions.workflow.managers.state import COMPLETED_STATUSES, ActionStatus

        unwritten: list[dict] = []
        for action in execution_order:
            if action in resumed or state_mgr.get_status(action) not in COMPLETED_STATUSES:
                continue
            settled = lost_dispositions(backend, action)
            outcomes = [row for row in settled if row[2] != DISPOSITION_DEFERRED]
            if not settled:
                continue
            if self.args.dry_run:
                unwritten.extend(
                    {
                        "action_name": row[0],
                        "record_id": row[1],
                        "disposition": row[2],
                        "reason": row[3],
                        "detail": row[6],
                    }
                    for row in outcomes
                )
                self.console.print(
                    f"[yellow]{action} holds {len(settled)} record(s) still deferred after "
                    f"its batch was collected. A retry writes the disposition their stored "
                    f"rows stand for first, and this plan counts them.[/yellow]"
                )
                continue
            settle_lost_dispositions(backend, settled)
            self.console.print(
                f"[cyan]{action}: wrote the disposition of {len(settled)} record(s) left "
                f"deferred after its batch was collected, from their stored rows.[/cyan]"
            )
            if any(row[2] in FAILURE_DISPOSITIONS for row in outcomes) and (
                state_mgr.get_status(action) == ActionStatus.COMPLETED
            ):
                state_mgr.update_status(action, ActionStatus.COMPLETED_WITH_FAILURES)
        return unwritten

    def _refused_below_a_stopped_retry(
        self, manifest: dict[str, Any] | None, unfinished: bool, execution_order: list[str]
    ) -> bool:
        """Refuse a ``--from`` below where a stopped retry, still to be resumed, started.

        The retry resuming it starts where it did, from the failures it puts back, and a
        retry starting below never reaches them, so it would leave the stopped one's
        records unanswered below what it re-ran. Refused before anything is put back.
        True when a dry run has reported the refusal instead.
        """
        from_action = self.args.from_action
        started = (manifest or {}).get("from_action")
        if not (from_action and started and unfinished):
            return False
        if from_action not in execution_order or started not in execution_order:
            return False
        if execution_order.index(from_action) <= execution_order.index(started):
            return False
        reason = (
            f"A retry from {started} was stopped before it finished, and a {self._word} from "
            f"{from_action} starts below it, so it would not answer what that one named. "
            f"Resume it first — agac retry -w {self.agent_name} — then {self._again} from "
            f"{from_action} if anything is still failed there."
        )
        if self.args.dry_run:
            self.console.print(f"\n[yellow]This {self._word} would be refused: {reason}[/yellow]")
            return True
        raise click.ClickException(reason)

    @staticmethod
    def _left_by_an_interrupted_retry(manifest: dict[str, Any] | None, state_mgr) -> set[str]:
        """What an interrupted retry put back to pending and nothing has reset since.

        Read from the stamp that retry left beside each status, not from its manifest
        alone: only a retry reads or deletes the manifest, so it outlives any number of
        plain runs, and a reset by one of them leaves the action as unfinished as any.
        """
        from agent_actions.workflow.managers.state import REPAIRED_BY

        if not manifest or not manifest.get("created_at"):
            return set()
        return {
            action
            for action in manifest.get("downstream_actions", [])
            if state_mgr.get_status_details(action).get(REPAIRED_BY) == manifest["created_at"]
        }

    @staticmethod
    def _not_run_since_an_interrupted_retry(resumed: set[str], state_mgr) -> set[str]:
        """The actions an interrupted retry put back to pending and never completed.

        What that retry noted for them below a split it re-ran is still to be taken out
        of them: a retry resuming it re-runs the split over the rows that one wrote, and
        sees only those taken away.
        """
        from agent_actions.workflow.managers.state import COMPLETED_STATUSES

        return {
            action for action in resumed if state_mgr.get_status(action) not in COMPLETED_STATUSES
        }

    def _name_live_rows_it_overwrites(
        self, backend, restoring: list[dict], manifest_file: Path
    ) -> None:
        """Print each row the restore replaces with a different value.

        Every snapshot row was cleared before its re-run, so a differing live row was
        written since: by that re-run, or by hand.
        """
        lines = []
        for row in restoring:
            live = backend.get_disposition(row["action_name"], record_id=row["record_id"])
            if not live:
                continue
            now = live[-1]
            if (now.get("disposition"), now.get("reason")) == (
                row["disposition"],
                row.get("reason"),
            ):
                continue
            lines.append(
                f"  {row['action_name']} / {row['record_id']}: "
                f"{now.get('disposition')} ({now.get('reason')}) -> "
                f"{row['disposition']} ({row.get('reason')})"
            )
        if not lines:
            return
        self.console.print(
            f"[yellow]The interrupted retry's snapshot replaces {len(lines)} row(s) "
            "changed since it was taken, each shown as live then restored:[/yellow]"
        )
        for line in lines:
            self.console.print(line, markup=False)
        self.console.print(
            f"[yellow]To keep a live value, edit its entry in {manifest_file} "
            "before you retry.[/yellow]"
        )

    @staticmethod
    def _snapshot_to_restore(
        manifest: dict[str, Any] | None, resumed: set[str], state_mgr
    ) -> list[dict]:
        """The rows of an interrupted retry's snapshot that go back before this one plans.

        None once every action that retry put back to pending has completed: what they
        hold is newer. Otherwise those actions' rows, the completed ones' included, since
        the next retry starts where that one did, from its starting action's failures;
        the readers hold what they had not answered as ``unprocessed``, which no retry
        starts from. An action a reset has touched since holds newer rows and gets none.
        Nor does a completed action get a node-level failure back, which a plain run
        would take as a reason to run it again over what its readers hold. A manifest the
        finished re-run narrowed to what it puts back (``put_back``) goes back even where
        every action completed: it holds only records that re-run did not decide again.
        """
        from agent_actions.workflow.managers.state import COMPLETED_STATUSES

        completed = {
            action for action in resumed if state_mgr.get_status(action) in COMPLETED_STATUSES
        }
        if not manifest or (completed == resumed and not manifest.get("put_back")):
            return []
        return [
            row
            for row in manifest.get("dispositions", [])
            if row["action_name"] in resumed
            and not (row["record_id"] == NODE_LEVEL_RECORD_ID and row["action_name"] in completed)
        ]

    def _refuse_below_a_kept_failure_limit(self, kept: list[str]) -> None:
        """Refuse when a completed action this run keeps is over its ``failure_limit``.

        The run stops at it before anything below it answers again.
        """
        if not kept:
            return
        action = kept[0]
        reason = (
            f"{action} is above its failure_limit and this {self._word} keeps it as it is, "
            f"so the run would stop there before it answered anything again. Repair it "
            f"first — agac retry -w {self.agent_name} --from {action}{sandbox.run_flags()} — "
            f"or change failure_limit of '{action}', then {self._again}."
        )
        if self.args.dry_run:
            self.console.print(f"\n[yellow]This {self._word} would be refused: {reason}[/yellow]")
            return
        raise click.ClickException(reason)

    def _refuse_to_narrow_the_unfinished(
        self,
        state_mgr,
        backend,
        actions: list[str],
        *,
        halted: Sequence[str] = (),
        holding_a_batch: Container[str] = (),
        reading_a_batch: Container[str] = (),
        above_limit: str | None = None,
    ) -> None:
        """Refuse a repair that would narrow an action holding no answer for some record.

        A repair carries what each action holds for the records it does not name. An
        action never run since it was put back to pending, stopped partway through its
        records, or whose output is gone has answered none of the ones it had not
        reached, so narrowing it completes it without them and nothing runs it again.
        A plain run finishes it. Nor has one *halted* by ``on_exhausted: raise``, which
        the repair would clear, answered the records past the halt. A plain run will not
        resume it; a retry from it, which names no record, runs it in full.

        Callers leave out what an interrupted retry put back to pending: it had
        finished before that retry, and retrying again resumes it. Not refused either:
        a failure that reached all of the action's input, which the repair is for, and
        a halt the repair does not clear, which stays halted. An action holding a batch
        nobody has collected, or reading one that does, is left to that batch's own
        refusal, which ``--abandon-in-flight`` is the way past.
        """
        from agent_actions.workflow.managers.state import COMPLETED_STATUSES, ActionStatus

        # What a collect pass leaves: stopped, failed, or, in an earlier version, completed
        # past a file it skipped.
        # A run stopped while submitting cannot be told from one stopped collecting.
        left_by_collecting = {
            ActionStatus.CHECKING_BATCH,
            ActionStatus.FAILED,
            *COMPLETED_STATUSES,
        }
        unfinished = [f"{action} (halted)" for action in halted]
        for action in actions:
            if action in halted:
                continue
            status = state_mgr.get_status(action)
            if action in reading_a_batch or (
                action in holding_a_batch and status in left_by_collecting
            ):
                continue
            label = self._unfinished_as(backend, action, status)
            if label:
                unfinished.append(f"{action} ({label})")
        if not unfinished:
            return

        flag = sandbox.run_flags()
        remedy = (
            f"Run the workflow first — agac run -w {self.agent_name}{flag} — then {self._again}."
        )
        if above_limit and not halted:
            # A plain run would stop at the limit again.
            remedy = (
                f"First repair {above_limit}, which is above its failure_limit, with a retry "
                f"from it that names no record — agac retry -w {self.agent_name} --from "
                f"{above_limit}{flag} — then {self._again}."
            )
        elif halted:
            resume = (
                f"resume {halted[0]} with a retry from it, which names no record and runs it "
                f"in full — agac retry -w {self.agent_name} --from {halted[0]}{flag} — "
                f"then {self._again}."
            )
            remedy = (
                f"Run the workflow first — agac run -w {self.agent_name}{flag} — then {resume}"
                if len(unfinished) > len(halted)
                else f"First {resume}"
            )
        reason = (
            f"{len(unfinished)} action(s) hold no current answer for some of their records "
            f"({', '.join(unfinished)}). A {self._word} answers only the records it names and "
            f"carries what each action holds for the rest, so it would complete them "
            f"without those answers. {remedy}"
        )
        if self.args.dry_run:
            self.console.print(f"\n[yellow]This {self._word} would be refused: {reason}[/yellow]")
            return
        raise click.ClickException(reason)

    def _passed_on_to_what_never_ran(
        self, state_mgr, backend, executor, repairing: set[str]
    ) -> set[str]:
        """The records a failed action let through its guard's skip, that a reader has not seen.

        An action whose every call failed keeps what reads it from running at all, so the
        readers hold nothing for these either. Narrowed to the failures, the repair would
        complete the readers without them, and nothing would run them again.
        """
        from agent_actions.workflow.managers.state import ActionStatus

        found: set[str] = set()
        for action in self._execution_order:
            if state_mgr.get_status(action) != ActionStatus.FAILED:
                continue
            passed_on = {
                row["record_id"]
                for row in backend.get_disposition(action, snapshots=False)
                if row["disposition"] in (DISPOSITION_UNPROCESSED, DISPOSITION_PASSTHROUGH)
            } - (repairing | {NODE_LEVEL_RECORD_ID})
            for reader in executor.readers_of(action) if passed_on - found else ():
                seen = {
                    row["record_id"] for row in backend.get_disposition(reader, snapshots=False)
                }
                found |= passed_on - seen
        if found:
            self.console.print(
                f"\n[cyan]The actions below never ran, so this {self._word} also gives them "
                f"{len(found)} record(s) that the failed action passed on without a call (its "
                f"guard skipped them).[/cyan]"
            )
        return found

    @staticmethod
    def _not_seen_by_all(backend, actions: Iterable[str], records: set[str]) -> set[str]:
        """Those of *records* that one of *actions* holds no row of."""
        found: set[str] = set()
        for action in actions if records else ():
            rows = backend.get_disposition(action, snapshots=False)
            found |= records - {row["record_id"] for row in rows}
        return found

    @classmethod
    def _unfinished_as(cls, backend, action: str, status) -> str | None:
        """How *action* is left without an answer for some record, or None if it is not."""
        from agent_actions.workflow.executor import (
            action_failed_every_input,
            action_is_halted,
            completed_output_stands,
        )
        from agent_actions.workflow.managers.state import (
            COMPLETED_STATUSES,
            MID_PROCESSING_STATUSES,
            ActionStatus,
        )

        if status in COMPLETED_STATUSES:
            return None if completed_output_stands(backend, action) else "its output is gone"
        if status in MID_PROCESSING_STATUSES or status == ActionStatus.PENDING:
            return ActionStatus(status).value
        # A halt is refused only where the repair clears it, which the caller decides.
        if status != ActionStatus.FAILED or action_is_halted(backend, action):
            return None
        reached_all = action_failed_every_input(backend, action) or cls._batches_answer_all_sent(
            backend, action
        )
        if reached_all and not cls._holds_rows_its_failure_did_not_reach(backend, action):
            return None
        return ActionStatus.FAILED.value

    @classmethod
    def _batches_answer_all_sent(cls, backend, action: str) -> bool:
        """Whether a batch action holds an answer or a failure for every record it sent.

        Its batches were sent all of its input, which the submission walks before any
        is collected; a collect pass that failed on a file marks that file's records
        failed and writes no node-level marker.
        """
        from agent_actions.errors import ProcessingError
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        jobs = BatchRegistryManager(backend, action).get_all_jobs()
        if not jobs:
            return False
        held = {
            row["record_id"]: row["disposition"]
            for row in backend.get_disposition(action, snapshots=False)
        }
        for file_name, entry in jobs.items():
            try:
                sent = cls._records_sent(backend, action, entry.parent_file_name or file_name)
            except ProcessingError:
                return False
            if any(held.get(record_id) in (None, DISPOSITION_DEFERRED) for record_id in sent):
                return False
        return True

    @staticmethod
    def _holds_rows_its_failure_did_not_reach(backend, action: str) -> bool:
        """Whether a failed action holds a row of a record its failing run did not reach.

        A run that fails every record of a file writes it with those failures after a
        reset, keeping none of its older rows, but writes nothing for a file it failed
        before processing it, so every row there is older. The row of a record holding
        a disposition was answered since the action was last reset, or failed and is
        reached by a later retry. Any other row predates that reset — its record left
        the input, or is filtered or scoped out, keeping no row — and narrowing would
        carry it.
        """
        reached = {
            row["record_id"]
            for row in backend.get_disposition(action, snapshots=False)
            if row.get("disposition") not in (DISPOSITION_FILTERED, DISPOSITION_SKIPPED)
        }
        return any(
            guid not in reached and parent not in reached
            for guid, parent in backend.target_row_identities(action)
        )

    def _failures_when_none_is_recorded(
        self, backend, state_mgr, execution_order: list[str], unwritten: list[dict]
    ) -> dict[str, list[dict]] | None:
        """What a retry finds when no failed record is recorded: a refusal, or nothing.

        A collect pass that stopped on an error leaves its action failed and the
        batch it could not read still owed, which is not nothing to retry. Stores
        written before the executor recorded that failure hold it with no row. An
        action that is not failed has nothing to retry, whatever batch it waits on.
        Abandoning the batch strands its waiting records as failed, and those are
        then the failures. None when a dry run has already reported the refusal.

        A failed action owing no batch failed as a whole where the store could not
        record it, as when the store errs before the action's work begins: its
        failure is the action's own, and the retry re-runs it in full.
        """
        failed = state_mgr.get_failed_actions(execution_order)
        if not failed:
            return {}
        owed = self._batches_owed(backend, failed)
        if not owed:
            return self._record_failures_of_the_actions(backend, state_mgr, failed)
        self._settle_batches_in_flight(backend, owed)
        if self.args.dry_run:
            return None
        return self._find_failures(backend, execution_order, unwritten)

    def _record_failures_of_the_actions(
        self, backend, state_mgr, failed: list[str]
    ) -> dict[str, list[dict]]:
        """Give each failed action the node-level failure its run could not store.

        That row is what an action failing in its own handler stores, so the retry
        plans, snapshots and clears it as it does that one. Its reason is the error
        in the action's status. A dry run writes nothing and plans over the rows.
        """
        failures: dict[str, list[dict]] = {}
        for action in failed:
            reason = state_mgr.get_status_details(action).get("error_message") or (
                "the action failed before any of its records held a failure"
            )
            if not self.args.dry_run:
                backend.set_disposition(
                    action, NODE_LEVEL_RECORD_ID, DISPOSITION_FAILED, reason=reason
                )
            failures[action] = [
                {
                    "action_name": action,
                    "record_id": NODE_LEVEL_RECORD_ID,
                    "disposition": DISPOSITION_FAILED,
                    "reason": reason,
                }
            ]
        if self.args.dry_run:
            return failures
        return self._find_failures(backend, failed)

    def _batches_owed(self, backend, actions: list[str]) -> list[tuple[str, str, str, str]]:
        """Every batch nobody has collected that this repair would lose, as
        (action, batch_id, file_name, state).

        It owns the records it was submitted for. That holds for a batch that has
        finished and not been collected as much as for one still out: the repair
        clears the registry entry, which is all that names it. Whether such a batch
        is still owed is asked of its records, not of the entry or the action: an
        entry written before ``collected_at`` existed has no stamp either, and an
        earlier version could complete an action past a file it skipped.
        """
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        owed: list[tuple[str, str, str, str]] = []
        for action in actions:
            for file_name, entry in BatchRegistryManager(backend, action).get_all_jobs().items():
                if entry.is_in_flight:
                    owed.append((action, entry.batch_id, file_name, "in flight"))
                elif entry.awaits_collection and self._records_waiting_on(
                    backend, [(action, entry.batch_id, file_name, "")]
                ):
                    owed.append((action, entry.batch_id, file_name, "finished, not collected"))
        return owed

    def _settle_batches_in_flight(self, backend, owed: list[tuple[str, str, str, str]]) -> None:
        """Decide what the batches this repair would lose (``_batches_owed``) mean for it.

        A repair starting on top of one submits a second batch over the same file, and
        whichever is collected last wins while the other is paid for and discarded —
        so by default this refuses, before anything is cleared.

        Two exceptions. A dry run reports the refusal instead of raising: it is
        the documented way to see what a retry would do, and it changes nothing
        either way. And ``--abandon-in-flight`` proceeds, because every remedy the
        refusal names needs the provider to answer about the batch, which it
        cannot when it has forgotten the id.
        """
        # Finding the failures may already have abandoned these, and an abandoned
        # batch stays in the registry until the retry clears it.
        owed = [o for o in owed if o[:3] not in self._abandoned]
        if not owed:
            return

        listing = ", ".join(
            f"{batch_id} ({action}, {state})" for action, batch_id, _, state in sorted(owed)
        )
        remedy = (
            f"Collect them first — run the workflow again — then {self._again}. "
            "If the provider no longer has them, pass --abandon-in-flight."
        )

        # Dry run first, and before anything is written: abandoning strands records,
        # and a dry run that did that would be writing to the store under the one
        # flag documented to change nothing.
        if self.args.dry_run:
            if self.args.abandon_in_flight:
                waiting = self._records_waiting_on(backend, owed)
                self.console.print(
                    f"\n[yellow]This {self._word} would abandon {len(owed)} batch job(s) "
                    f"not collected yet ({listing}), giving up whatever they return, and "
                    f"would mark {len(waiting)} record(s) waiting on them failed so a "
                    f"later retry can still reach them.[/yellow]"
                )
            else:
                self.console.print(
                    f"\n[yellow]This {self._word} would be refused: {len(owed)} batch job(s) "
                    f"not collected yet ({listing}). {remedy}[/yellow]"
                )
            return

        if self.args.abandon_in_flight:
            waiting = self._records_waiting_on(backend, owed)
            stranded = self._strand_deferred_records(backend, waiting)
            self._abandoned.update(o[:3] for o in owed)
            self.console.print(
                f"\n[yellow]Abandoning {len(owed)} batch job(s) not collected yet: "
                f"{listing}. Whatever they return will not be collected. "
                f"{stranded} record(s) waiting on them are marked failed so a later "
                f"retry can still reach them.[/yellow]"
            )
            return

        mine = "rerun" if self._record_filter is not None else "repair"
        raise click.ClickException(
            f"{len(owed)} batch job(s) not collected yet ({listing}). Their results would "
            f"be lost to this {mine}'s own submission. {remedy}"
        )

    @classmethod
    def _records_waiting_on(
        cls, backend, owed: list[tuple[str, str, str, str]]
    ) -> list[tuple[str, str]]:
        """Every record these batches hold that nothing has answered, as (action, record_id).

        Read from each batch's own context map, which lists what it was sent. A record
        is waiting while its disposition says ``deferred``, and also when it has none:
        a run's reset clears ``deferred``, and finding the batch again does not put it
        back. A stored row says nothing either way, since a batch sent to repair a
        record finds that record's old row still there.

        Read-only, so the dry run can report what abandoning would cost without
        paying it.
        """
        from agent_actions.errors import ProcessingError
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        waiting: set[tuple[str, str]] = set()
        for action in sorted({action for action, *_ in owed}):
            dispositions = {
                row["record_id"]: row["disposition"]
                for row in backend.get_disposition(action, snapshots=False)
            }
            jobs = BatchRegistryManager(backend, action).get_all_jobs()
            for owed_action, batch_id, file_name, _state in owed:
                if owed_action != action:
                    continue
                # A recovery round is registered under its own name and sent from the
                # map of the file it recovers.
                entry = jobs.get(file_name)
                sent_as = (entry.parent_file_name if entry else None) or file_name
                try:
                    sent = cls._records_sent(backend, action, sent_as)
                except ProcessingError as e:
                    logger.warning(
                        "Batch %s (%s) has no readable record of what it was sent, so every "
                        "deferred record of the action is taken as waiting on it: %s",
                        batch_id,
                        action,
                        e,
                    )
                    waiting.update(cls._deferred_record_ids(backend, {action}))
                    continue
                for record_id in sent:
                    held = dispositions.get(record_id)
                    if held is None or held == DISPOSITION_DEFERRED:
                        waiting.add((action, record_id))
        return sorted(waiting)

    @staticmethod
    def _records_sent(backend, action: str, sent_as: str) -> list[str]:
        """The records a batch of *action* was sent, read from the context map of *sent_as*.

        A record sent without a ``source_guid`` is left out: collection refuses it and
        records nothing for it, and marked under its custom_id it would be a failure a
        later retry clears and cannot select.

        Raises ``ProcessingError`` when that map cannot be read.
        """
        from agent_actions.llm.batch.core.batch_constants import FilterStatus
        from agent_actions.llm.batch.core.batch_context_metadata import BatchContextMetadata
        from agent_actions.llm.batch.infrastructure.context import BatchContextManager

        context_map = BatchContextManager.load_batch_context_map(backend, action, sent_as)
        return [
            sent["source_guid"]
            for sent in context_map.values()
            if BatchContextMetadata.get_filter_status(sent) == FilterStatus.INCLUDED
            and sent.get("source_guid")
        ]

    @staticmethod
    def _deferred_record_ids(backend, actions: set[str]) -> list[tuple[str, str]]:
        """Every record with a ``deferred`` disposition at *actions*, as (action, record_id)."""
        return [
            (action, row["record_id"])
            for action in sorted(actions)
            for row in backend.get_disposition(
                action, disposition=DISPOSITION_DEFERRED, snapshots=False
            )
            if row.get("record_id") and row.get("record_id") != NODE_LEVEL_RECORD_ID
        ]

    @staticmethod
    def _strand_deferred_records(backend, waiting: list[tuple[str, str]]) -> int:
        """Move records waiting on an abandoned batch to a disposition retry can see.

        ``deferred`` is left out of ``FAILURE_DISPOSITIONS`` because it means a
        batch is in flight that will resolve the record. Abandoning that batch
        ends the flight without ending the wait, so the record becomes invisible
        to ``agac retry`` and a no-op for ``agac run`` — reachable only by
        ``--fresh``, which is the loss this flag exists to avoid.
        """
        for action, record_id in waiting:
            backend.set_disposition(
                action,
                record_id,
                DISPOSITION_FAILED,
                reason=BATCH_ABANDONED,
                detail="the batch holding this record was abandoned by agac retry",
            )
        return len(waiting)

    def _select(
        self, record_filter: RecordFilter, backend, workflow, execution_order: list[str]
    ) -> Selection:
        """The records `--where` / `--records` match at the action the rerun starts from."""
        from agent_actions.prompt.context.scope_inference import expand_version_base_names

        action = self.args.from_action or ""
        configs = workflow.services.core.action_runner.action_configs or {}
        _refuse_a_loop(action, configs)
        # A versioned action is stored under each version's name, as `--rerun` reads it.
        starts = [name for name in expand_version_base_names([action], execution_order)]
        starts = [name for name in execution_order if name in starts]
        if not starts:
            raise click.ClickException(
                f"Action '{action}' not found in execution order: {execution_order}"
            )
        upstream = expand_version_base_names(
            list((configs.get(starts[0]) or {}).get("dependencies") or []), execution_order
        )

        def held_by_input(record_ids: Sequence[str]) -> set[str]:
            if not upstream:
                return set(backend.source_guids_among(record_ids))
            wanted = set(record_ids)
            return {
                row["source_guid"]
                for dependency in upstream
                for row in _stored_rows(backend, dependency)
                if row.get("source_guid") in wanted
            }

        stored = (row for start in starts for row in _stored_rows(backend, start))
        selection = select_records(stored, action, record_filter, held_by_input)
        selection.starts = starts
        if not selection.considered:
            raise click.ClickException(
                f"'{action}' holds no stored record to choose from. Run the workflow first."
            )
        self.console.print(
            f"\n[bold]{len(selection.matched)} of {selection.considered} record(s) of "
            f"'{action}' match[/bold]; the other {selection.kept} keep their answers."
        )
        if selection.unevaluated:
            self.console.print(
                f"  [dim]{selection.unevaluated} record(s) could not be evaluated and are "
                f"not matched: {selection.first_error}[/dim]"
            )
        if not selection.matched:
            self.console.print("[yellow]No record matches. Nothing is changed.[/yellow]")
        elif len(selection.named) != len(selection.matched):
            self.console.print(
                f"  [dim]'{action}' makes its records from the ones it reads, so it runs "
                f"again on the {len(selection.named) - len(selection.matched)} record(s) the "
                "matches were made from.[/dim]"
            )
        if self.args.dry_run:
            for record_id in selection.matched:
                self.console.print(record_id, highlight=False)
        return selection

    def _records_this_repair_may_process(
        self,
        cleared_ids: set[str],
        downstream_actions: list[str],
        failures: dict[str, list[dict]],
    ) -> set[str]:
        """Every record this repair is entitled to re-run, at any action it re-runs.

        Wider than the set whose dispositions are cleared: clearing answers "what
        should this action forget", and only the starting action has to forget
        anything. This answers "what is this repair for", and a record that failed
        below the starting point is as much a part of it as one that failed at it.

        Naming a record with ``--record`` answers it outright — that record and no
        other, however many else failed.

        Empty when the only failures are node-level: that sentinel is a signal about
        an action, not a record, and a selection holding nothing else would narrow
        every real record out of the run it is supposed to repair. Empty too when the
        repair starts at an action halted by ``on_exhausted: raise`` and ``--record``
        names nothing: the halt owes every record past it, so the repair resumes it in
        full.
        """
        if self.args.record:
            repairing = set(cleared_ids)
        elif _halted_among(failures, downstream_actions[:1]):
            return set()
        else:
            repairing = set(cleared_ids)
            for action in downstream_actions:
                repairing.update(row["record_id"] for row in failures.get(action, []))
        repairing.discard(NODE_LEVEL_RECORD_ID)
        return repairing

    @staticmethod
    def _find_failures(
        backend,
        execution_order: list[str],
        unwritten: list[dict] | None = None,
    ) -> dict[str, list[dict]]:
        """Query disposition table for failed/exhausted records per action.

        *unwritten* rows are read as written, each replacing what its action holds for
        its record: a dry run plans over the snapshot it does not restore.
        """
        failures: dict[str, list[dict]] = {}
        for action in execution_order:
            replacing = {r["record_id"]: r for r in unwritten or [] if r["action_name"] == action}
            rows = [
                r for r in backend.get_disposition(action) if r.get("record_id") not in replacing
            ]
            rows.extend(replacing.values())
            action_failures = [r for r in rows if r.get("disposition") in FAILURE_DISPOSITIONS]
            if action_failures:
                failures[action] = action_failures
        return failures

    def _display_retry_plan(
        self,
        from_action: str,
        target_records: list[dict],
        execution_order: list[str],
        all_failures: dict[str, list[dict]],
        downstream: list[str] | None = None,
    ) -> None:
        """Display what will be retried."""
        if downstream is None:
            downstream = execution_order[execution_order.index(from_action) :]

        # The __node__ row is the action's own status, not a record.
        records = [r for r in target_records if r.get("record_id") != NODE_LEVEL_RECORD_ID]
        action_rows = [r for r in target_records if r.get("record_id") == NODE_LEVEL_RECORD_ID]

        title = "Rerun Plan" if self._selection is not None else "Retry Plan"
        self.console.print(f"\n[bold]{title}[/bold]")
        self.console.print(f"  From action: [cyan]{from_action}[/cyan]")
        self.console.print(f"  Actions to re-run: {' → '.join(downstream)}")
        for row in action_rows:
            reason = printable((row.get("reason") or "")[:120])
            self.console.print(
                Text(f"  Action status: {row.get('disposition', '?')}")
                + Text(f" — {reason}" if reason else "", style="dim")
            )
        doing = "answer again" if self._selection is not None else "retry"
        self.console.print(f"  Records to {doing}: {len(records)}")
        if not records:
            self.console.print(
                f"  [dim]The failure is {from_action}'s own, so the retry re-runs it "
                "without narrowing it to particular records.[/dim]"
            )
            self._note_other_failures(from_action, all_failures)
            return

        if self._selection is not None:
            # The ids are printed by --dry-run; a table of them says nothing more.
            self._note_other_failures(from_action, all_failures)
            return

        table = Table(title="Failed Records")
        table.add_column("Record ID", style="red")
        table.add_column("Disposition", style="yellow")
        table.add_column("Reason", style="dim", max_width=60)

        for record in records:
            table.add_row(
                Text(printable(record.get("record_id", "?"))),
                record.get("disposition", "?"),
                Text(printable((record.get("reason") or "")[:60])),
            )

        self.console.print(table)
        self._note_other_failures(from_action, all_failures)

    def _note_file_tools(
        self,
        downstream: list[str],
        action_configs: dict[str, dict[str, Any]],
        actions_below: Callable[[str], list[str]],
    ) -> None:
        """Say what each FILE tool the retry reaches costs: the whole file, and below it
        every record whose row the tool writes differently.

        *actions_below* reads the stored dependency graph, which is what the run clears by.
        """
        from agent_actions.processing.helpers import replaces_its_file_whole

        for action in downstream:
            if not replaces_its_file_whole(action_configs.get(action) or {}):
                continue
            readers = [a for a in downstream if a in set(actions_below(action))]
            below = (
                f"what reads it ({', '.join(readers)}) answers again every record whose "
                f"row it writes differently"
                if readers
                else "nothing reads it"
            )
            # Soft-wrapped: one line in a log, where it is read back after the fact.
            self.console.print(
                f"  [dim]Note: '{action}' is a File tool, so the {self._word} hands it every "
                f"record "
                f"of each file holding a record listed above, and {below}.[/dim]",
                soft_wrap=True,
                highlight=False,
            )

    def _note_other_failures(self, from_action: str, all_failures: dict[str, list[dict]]) -> None:
        other_actions = [a for a in all_failures if a != from_action]
        if other_actions:
            then = (
                "A later pass of --all retries them if this pass closes an open failure."
                if self.args.all
                else "Run 'retry' again after this completes to address them, or use --all."
            )
            self.console.print(
                f"\n[dim]Note: failures also exist at: {', '.join(other_actions)}. {then}[/dim]"
            )


def _open_pairs(failures: dict[str, list[dict]]) -> frozenset[tuple[str, str]]:
    """Each open failure as its (action, record) pair."""
    return frozenset(
        (action, str(row.get("record_id"))) for action, rows in failures.items() for row in rows
    )


@click.command()
@workflow_option()
@sandbox_option(
    help="Retry the records of sandbox runs (agac run --sandbox), with the offline mock",
    note="the offline mock answers every LLM action; only sandbox output is read and written",
)
@scenario_option()
@click.option(
    "--from",
    "from_action",
    default=None,
    help="Action to retry from. If omitted, retries from earliest failure.",
)
@click.option(
    "--record",
    default=None,
    help="Restrict retry to a single record (by source_guid) at the --from action.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be retried without executing.",
)
@click.option(
    "--abandon-in-flight",
    is_flag=True,
    default=False,
    help="Retry even though a batch has not been collected, giving up its results.",
)
@click.option(
    "--filter",
    "filters",
    multiple=True,
    metavar="ACTION:RECORD_ID",
    callback=lambda _ctx, _param, values: [_parse_filter_target(v) for v in values],
    help="Mark a failed record filtered at ACTION, so no retry selects it again and the "
    "actions below treat it as absent. Repeatable; needs --reason. Only records the "
    "exclusion and exits: nothing is re-run and no LLM is called.",
)
@click.option(
    "--reason",
    default=None,
    help="Why the --filter records are filtered; stored as their disposition reason.",
)
@click.option(
    "--all",
    "retry_all",
    is_flag=True,
    default=False,
    help="Retry from the earliest failure, then again while a pass closes an open failure. "
    "Stops when none is left, or when a pass closes none or leaves the failures an earlier "
    "pass left.",
)
@click.option(
    "--max-passes",
    type=click.IntRange(min=1),
    default=None,
    metavar="N",
    help="With --all: stop after N passes (default: no limit).",
)
@label_option()
@handles_user_errors("retry")
@requires_project
def retry(
    agent: str,
    from_action: str | None,
    record: str | None,
    dry_run: bool,
    abandon_in_flight: bool,
    filters: list[tuple[str, str]],
    reason: str | None,
    retry_all: bool = False,
    max_passes: int | None = None,
    label: str | None = None,
    project_root: Path | None = None,
) -> None:
    """Retry failed/exhausted records from a specific action forward.

    \b
    Exit codes: 0 no failed or exhausted record is left, 1 an action failed,
    3 a failed or exhausted record remains, 4 paused: a batch is open, or the
    retry stopped before every action ended, 5 stopped by a provider's quota
    or billing.
    """
    if retry_all:
        for refused, flag, why in (
            (bool(from_action), "--from", "--all starts each pass at the earliest failure itself"),
            (bool(record), "--record", "--all retries every failed record, not one"),
            (bool(filters), "--filter", "--filter records an exclusion and retries nothing"),
        ):
            if refused:
                raise click.UsageError(f"--all takes no {flag}: {why}.")
    elif max_passes is not None:
        raise click.UsageError("--max-passes bounds the passes of --all, which was not given.")
    if filters:
        for given, flag in (
            (from_action, "--from"),
            (record, "--record"),
            (abandon_in_flight, "--abandon-in-flight"),
        ):
            if given:
                raise click.UsageError(
                    f"--filter records an exclusion and retries nothing, so it takes no "
                    f"{flag}. Filter first, then run the retry."
                )
        if not (reason or "").strip():
            raise click.UsageError("--filter needs --reason, stored with each record it filters.")
    elif reason is not None:
        raise click.UsageError("--reason is the reason for --filter, which was not given.")
    args = RetryCommandArgs(
        agent=agent,
        from_action=from_action,
        record=record,
        dry_run=dry_run,
        abandon_in_flight=abandon_in_flight,
        filters=filters,
        reason=reason.strip() if reason else None,
        all=retry_all,
        max_passes=max_passes,
        label=label,
    )
    if filters:
        # Deferred import: retry_filter imports this module.
        from agent_actions.cli.retry_filter import RetryFilterCommand

        RetryFilterCommand(args).execute(project_root=project_root)
        return
    command = RetryCommand(args)
    command.execute(project_root=project_root)


def _parse_filter_target(value: str) -> tuple[str, str]:
    """Split ``<action>:<record_id>`` at its first colon."""
    action, _, record_id = value.partition(":")
    if not action.strip() or not record_id.strip():
        raise click.BadParameter(
            f"'{value}' is not <action>:<record_id>, e.g. extract:3f9a1c2e-..."
        )
    return action.strip(), record_id.strip()
