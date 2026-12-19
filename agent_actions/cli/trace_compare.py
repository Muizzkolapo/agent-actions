"""`agac traces --stats`: an action's ``compare:`` block and schema, as the engine's settings."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

import click

from agent_actions.cli import trace_diff
from agent_actions.config import sandbox
from agent_actions.config.project_paths import ProjectPathsFactory
from agent_actions.errors import AgentActionsError
from agent_actions.services.workflow_inspector import WorkflowInspector
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.diff import Pair
from agent_actions.traces.metric_names import metric_name
from agent_actions.traces.query import TraceQuery
from agent_actions.traces.report import (
    ALPHA,
    BOOLEAN,
    CORRECTION,
    LABEL,
    MIN_PAIRS,
    NUMBER,
    ChangedRecords,
    CompareSettings,
    ComparisonReport,
    MetricSettings,
    UnknownMetricError,
    build_report,
    changed_records,
)
from agent_actions.traces.store import UnknownRunError
from agent_actions.traces.user_metrics import PREFIX, UserMetric, defined_under, tool_folders

logger = logging.getLogger(__name__)

# A schema type and the kind of metric it gives; a plain string is left to its values.
_SCHEMA_KINDS = {"boolean": BOOLEAN, "integer": NUMBER, "number": NUMBER}


def compare_settings(
    workflow: str,
    action: str,
    project_root: Path | None,
    *,
    notes: list[str] | None = None,
) -> tuple[CompareSettings, str | None]:
    """The settings of ``action`` and the ``fail_on`` its block sets.

    An action that is no longer in the workflow, or a workflow config that cannot be
    loaded, is compared with the defaults, and stderr says so. With *notes*, each such
    message is added to it instead, and the loader's logging is left as it is: a server
    thread must not change the process-wide logging level.
    """
    say = _teller(notes)
    try:
        with _quiet_logging() if notes is None else nullcontext():
            configs = WorkflowInspector(workflow, project_root=project_root).load()
    except Exception as e:
        logger.debug("Workflow %s did not load for --stats", workflow, exc_info=True)
        say(
            f"The workflow config cannot be loaded ({e}), so the compare: block of "
            f"'{action}' is not read: the defaults apply"
        )
        return CompareSettings(), None
    config = configs.get(action)
    if config is None:
        say(f"'{action}' is not in workflow '{workflow}' now: it is compared with the defaults")
        return CompareSettings(), None
    block: dict[str, Any] = config.get("compare") or {}
    settings = CompareSettings(
        exclude=frozenset(metric_name(name) for name in block.get("exclude") or []),
        metrics={
            metric_name(entry["name"]): MetricSettings(
                direction=entry.get("direction"),
                margin=entry.get("margin"),
                kind=entry.get("kind"),
            )
            for entry in block.get("metrics") or []
        },
        margin=block.get("margin"),
        alpha=block.get("alpha") or ALPHA,
        min_pairs=block.get("min_pairs") or MIN_PAIRS,
        correction=block.get("correction") or CORRECTION,
        kinds=schema_kinds(config.get("schema")),
        user_metrics=_user_metrics(
            action, block, tool_folders(config.get("tool_path"), project_root), say
        ),
    )
    return settings, block.get("fail_on")


def _teller(notes: list[str] | None) -> Callable[[str], None]:
    """Where a message about the settings goes: stderr, or *notes* when given."""
    return notes.append if notes is not None else lambda message: click.echo(message, err=True)


def _user_metrics(
    action: str, block: dict[str, Any], folders: list[Path], say: Callable[[str], None]
) -> dict[str, UserMetric]:
    """The @compare_metric metrics the block names, from the action's own tools only.

    Loading the workflow imported them; a metric of another workflow's tools is not this
    action's, though the process holds it.
    """
    defined = defined_under(folders)
    named = [metric_name(str(entry.get("name", ""))) for entry in block.get("metrics") or []]
    wanted = [name for name in named if name.startswith(PREFIX)]
    for name in wanted:
        if name not in defined:
            say(
                f"compare: of '{action}' names {name}, and no @compare_metric in its tools "
                "defines it: it is left out"
            )
    edited = sorted({metric.file for metric in defined.values() if metric.edited()})
    if edited:
        say(
            f"{', '.join(edited)} changed after agac loaded it, so its metrics are the old "
            "code: restart agac docs to use the new one"
        )
    return {name: defined[name] for name in wanted if name in defined}


@contextmanager
def _quiet_logging() -> Iterator[None]:
    """Keep the loader's own warnings, such as UDF discovery, out of the --stats output."""
    before = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        yield
    finally:
        logging.disable(before)


def schema_kinds(schema: Any) -> dict[str, str]:
    """The kind each schema field declares: boolean, number, or label for an enum."""
    fields = schema.get("fields") if isinstance(schema, dict) else None
    kinds: dict[str, str] = {}
    for entry in fields or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("id") or entry.get("name")
        declared = entry.get("type")
        if isinstance(declared, list):
            declared = next((t for t in declared if t != "null"), None)
        if "enum" in entry:
            kinds[str(name)] = LABEL
        elif isinstance(declared, str) and declared in _SCHEMA_KINDS:
            kinds[str(name)] = _SCHEMA_KINDS[declared]
    return kinds


def compare_runs(
    workflow: str, action: str, a: str, b: str, project_root: Path, store: Path | None = None
) -> ComparisonReport:
    """The ``--diff a b --stats`` report of an action, as the dashboard's Compare runs shows it.

    The report's ``note`` also says why the action's ``compare:`` block was not applied.
    Raises ``click.ClickException`` with the reason a person can act on: no store, an
    unknown run, a side with no traces. *store* reads another store than the workflow's
    (the copy that holds the held-back runs of an ``agac tune``).
    """
    side_a, side_b, pairs = _paired_runs(workflow, action, a, b, project_root, store)
    notes: list[str] = []
    settings, _gate = compare_settings(workflow, action, project_root, notes=notes)
    report = build_report(
        action, (side_a.name, side_a.label), (side_b.name, side_b.label), pairs, settings=settings
    )
    if not notes:
        return report
    return replace(report, note=". ".join(filter(None, [report.note, *notes])))


def changed_records_of(
    workflow: str,
    action: str,
    a: str,
    b: str,
    metric: str,
    project_root: Path,
    store: Path | None = None,
) -> ChangedRecords:
    """The records whose value of one metric of ``compare_runs`` moved, for its click-through.

    Raises ``click.ClickException`` as ``compare_runs`` does, and for an unknown metric.
    """
    _side_a, _side_b, pairs = _paired_runs(workflow, action, a, b, project_root, store)
    settings, _gate = compare_settings(workflow, action, project_root, notes=[])
    try:
        return changed_records(pairs, metric_name(metric), settings)
    except UnknownMetricError as e:
        raise click.ClickException(str(e)) from None


def _paired_runs(
    workflow: str, action: str, a: str, b: str, project_root: Path, store: Path | None = None
) -> tuple[trace_diff.Side, trace_diff.Side, list[Pair]]:
    """The two runs of an action, read from the store only (never a file), and their pairs."""
    if store is not None:
        db_path = store
    else:
        try:
            paths = ProjectPathsFactory.create_project_paths(
                workflow, workflow, auto_create=False, project_root=project_root
            )
        except AgentActionsError as e:
            raise click.ClickException(str(e)) from None
        db_path = sandbox.store_file(paths.io_dir, workflow)
    if not db_path.exists():
        raise click.ClickException(f"No store for workflow '{workflow}' at {db_path}")
    backend = SQLiteBackend.create_readonly(db_path.resolve())
    with closing(backend):
        traces = backend.trace_store()
        try:
            side_a = trace_diff.read_side(traces, action, a, files=False)
            side_b = trace_diff.read_side(traces, action, b, files=False)
        except UnknownRunError as e:
            raise click.ClickException(str(e)) from None
        if side_a.name == side_b.name:
            raise click.ClickException(f"Compare two different runs; both name {side_a.name}")
        pairs = trace_diff.diff(side_a, side_b, action, TraceQuery(action=action), context=False)
    return side_a, side_b, pairs
