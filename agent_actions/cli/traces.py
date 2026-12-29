"""Print prompt traces as plain text, one line each, or JSON."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click

from agent_actions.cli import trace_diff
from agent_actions.cli.cli_decorators import (
    enter_project,
    handles_user_errors,
    sandbox_option,
    workflow_option,
)
from agent_actions.config import sandbox
from agent_actions.config.project_paths import ProjectPathsFactory
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import (
    ALL_RUNS,
    CURRENT_RUN,
    EMPTY,
    GREP_FIELDS,
    UNANSWERED,
    TraceQuery,
    answer_state,
    as_written,
)
from agent_actions.traces.saved_run import SavedRun, save_run
from agent_actions.traces.store import (
    RunInfo,
    TraceStore,
    UnknownRunError,
    count_traces,
    read_traces,
    resolve_run,
)
from agent_actions.utils.terminal_text import printable, printable_json

if TYPE_CHECKING:
    from agent_actions.traces.report import ComparisonReport

_SECTIONS = (
    ("PROMPT", "compiled_prompt"),
    ("CONTEXT", "llm_context"),
    ("RESPONSE", "response_text"),
)
# SQLite binds an INTEGER of at most 2**63 - 1.
_LENGTH = click.IntRange(min=0, max=2**63 - 1)


def _say(text: str = "") -> None:
    click.echo(printable(text))


def _print_trace(trace: dict) -> None:
    _say(
        f"=== {trace['action_name']} record {trace['record_id']}"
        f" attempt {trace['attempt']} ({trace.get('model_vendor') or '-'}"
        f" {trace.get('model_name') or '-'}) ==="
    )
    for title, field in _SECTIONS:
        _say(f"--- {title} ---")
        text = trace.get(field)
        _say("(none)" if text is None else text)
    _say()


def _print_runs(runs: list[RunInfo]) -> None:
    rows = [
        (info.run_id, info.label or "-", f"{info.traces} traces", info.first_at or "-")
        for info in runs
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    for row in rows:
        _say("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip())


def _print_list(found: Iterable[dict[str, Any]], labels: dict[str, str]) -> int:
    """Print one line for each trace and the count line; return the count, printing
    nothing for none. Only the short cells are kept, not the text of each trace."""
    states: list[str] = []
    rows: list[tuple[str, ...]] = []
    for trace in found:
        states.append(answer_state(trace))
        rows.append(
            (
                trace["action_name"],
                trace["record_id"],
                f"attempt {trace['attempt']}",
                f"{trace.get('model_vendor') or '-'} {trace.get('model_name') or '-'}",
                trace.get("run_mode") or "-",
                f"{trace.get('response_length') or 0} chars",
                _run_name(trace.get("run_id"), labels),
            )
        )
    if not rows:
        return 0
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for row in rows:
        cells = [
            cell.rjust(width) if i == 5 else cell.ljust(width)
            for i, (cell, width) in enumerate(zip(row, widths, strict=True))
        ]
        _say("  ".join(cells).rstrip())
    noun = "trace" if len(rows) == 1 else "traces"
    _say(
        f"{len(rows)} {noun} ({states.count(EMPTY)} empty, {states.count(UNANSWERED)} unanswered)"
    )
    return len(rows)


def _run_name(run_id: str | None, labels: dict[str, str]) -> str:
    if not run_id:
        return "-"
    return f"{run_id} ({labels[run_id]})" if run_id in labels else run_id


def _check_diff_options(
    sides: tuple[str, str] | None,
    action: str | None,
    run: str,
    stat: bool,
    show_all: bool,
    diff_context: bool,
    exit_code: bool,
    save_path: str | None,
    listing: bool,
) -> None:
    if sides is None:
        for given, flag in (
            (stat, "--stat"),
            (show_all, "--all"),
            (diff_context, "--diff-context"),
            (exit_code, "--exit-code"),
        ):
            if given:
                raise click.UsageError(
                    f"{flag} changes what --diff prints, and --diff was not given"
                )
        return
    if action is None:
        raise click.UsageError("--diff compares one action with itself: give -A")
    if sides[0].strip() == sides[1].strip():
        raise click.UsageError(f"--diff needs two different runs; both are '{sides[0]}'")
    if listing or save_path is not None:
        raise click.UsageError(
            "--diff prints a diff; it takes no --list, --count, --runs or --save-run"
        )
    if run.strip() != CURRENT_RUN:
        raise click.UsageError("--diff names its runs itself; give no --run")


def _check_stats_options(
    stats: bool,
    sides: tuple[str, str] | None,
    stat: bool,
    show_all: bool,
    diff_context: bool,
    exit_code: bool,
    margin: float | None,
    fail_on: str | None,
) -> None:
    if not stats:
        for given, flag in ((margin is not None, "--margin"), (fail_on, "--fail-on")):
            if given:
                raise click.UsageError(f"{flag} judges the metric table: give --stats")
        return
    if sides is None:
        raise click.UsageError("--stats tests the change between two runs: give --diff A B")
    if stat or show_all or diff_context or exit_code:
        raise click.UsageError(
            "--stats prints the metric table; it takes no --stat, --all, --diff-context "
            "or --exit-code"
        )


def _diff(
    store: Any, action: str, sides: tuple[str, str], query: TraceQuery, context: bool
) -> tuple[list[Any], trace_diff.Side, trace_diff.Side]:
    side_a = trace_diff.read_side(store, action, sides[0].strip())
    side_b = trace_diff.read_side(store, action, sides[1].strip())
    if side_a.name == side_b.name:
        raise click.UsageError(f"--diff needs two different runs; both name {side_a.name}")
    return trace_diff.diff(side_a, side_b, action, query, context=context), side_a, side_b


_INFERIOR_GATE = "inferior"
_WORSE_GATE = "worse"


def _print_diff(
    action: str,
    side_a: trace_diff.Side,
    side_b: trace_diff.Side,
    pairs: list[Any],
    *,
    stats: bool,
    stat: bool,
    show_all: bool,
    as_json: bool,
    margin: float | None,
    fail_on: str | None,
    workflow: str,
    project_root: Path | None,
) -> None:
    if stats:
        # The --stats stack (workflow loader, preflight, numpy) is loaded only for --stats.
        from agent_actions.cli.trace_compare import compare_settings
        from agent_actions.traces.report import build_report

        settings, configured_gate = compare_settings(workflow, action, project_root)
        # A flag wins over the action's compare: block.
        if margin is not None:
            settings = replace(settings, margin=margin)
        fail_on = fail_on or configured_gate
        margins = [own.margin for own in settings.metrics.values() if own.margin is not None]
        if fail_on == _INFERIOR_GATE and settings.margin is None and not margins:
            raise click.UsageError(
                "--fail-on inferior needs a margin: --margin, or margin: in the action's "
                "compare: block"
            )
        report = build_report(
            action,
            (side_a.name, side_a.label),
            (side_b.name, side_b.label),
            pairs,
            settings=settings,
        )
        if as_json:
            click.echo(printable_json(json.dumps(report.as_dict(), indent=2, ensure_ascii=False)))
        else:
            trace_diff.print_stats(report)
        if fail_on:
            _gate(report, fail_on)
    elif as_json:
        document = trace_diff.as_json(side_a, side_b, pairs, stat=stat, show_all=show_all)
        click.echo(printable_json(document))
    else:
        trace_diff.print_text(side_a, side_b, pairs, stat=stat, show_all=show_all)


def _gate(report: ComparisonReport, fail_on: str) -> None:
    from agent_actions.traces.report import INFERIOR

    """Exit 1 when a metric fails the gate, and 2 when too few pairs let none be judged."""
    if report.pairs < report.min_pairs:
        raise _CompareFailed(
            f"--fail-on cannot judge {report.pairs} pairs: a test needs at least "
            f"{report.min_pairs}"
        )
    if fail_on == _INFERIOR_GATE and not any(metric.verdict for metric in report.metrics):
        raise _CompareFailed(
            "--fail-on inferior judged no metric: give a margin to a metric with a direction "
            "that has an interval (a label has none)"
        )
    failing = [
        metric.name
        for metric in report.metrics
        if (metric.verdict == INFERIOR if fail_on == _INFERIOR_GATE else metric.change == "worse")
    ]
    if failing:
        click.echo(f"--fail-on {fail_on}: {', '.join(failing)}", err=True)
        raise SystemExit(1)


def _check_save_run_options(
    save_path: str | None, action: str | None, run: str, printing: bool
) -> None:
    if save_path is None:
        return
    if action is None:
        raise click.UsageError("--save-run saves one action's traces: give -A")
    if printing:
        raise click.UsageError(
            "--save-run writes a file; it takes no --json, --list, --count or --runs"
        )
    if run.strip() == ALL_RUNS:
        # A saved file is one side of a later diff, which keeps one answer per record.
        raise click.UsageError(
            "--save-run saves one run: give --run <run or label>, or leave the current "
            "traces, not --run all"
        )


class _CompareFailed(click.ClickException):
    """With --exit-code, 1 means a pair changed, so a diff that could not run exits 2."""

    exit_code = 2


@contextmanager
def _read_errors(exit_code: bool) -> Iterator[None]:
    """An unknown run is a usage error. With --exit-code, any other failure exits 2."""
    try:
        yield
    except UnknownRunError as e:
        raise click.UsageError(str(e)) from None
    except click.UsageError:
        raise
    except Exception as e:
        if not exit_code:
            raise
        message = e.format_message() if isinstance(e, click.ClickException) else str(e)
        raise _CompareFailed(f"The diff could not run: {message}") from None


def _check_action(store: TraceStore, action: str, db_path: Path) -> None:
    """A misspelled -A is a usage error, so a `--count` gate cannot pass on it."""
    known = store.actions()
    if as_written(action) not in known:
        listed = ", ".join(known) if known else "none"
        raise click.UsageError(
            f"-A {action} names no action with traces in {db_path}. Actions with traces: {listed}"
        )


def _no_match(query: TraceQuery, db_path: Path) -> str:
    scope = f" for action '{query.action}'" if query.action is not None else ""
    filters = query.describe()
    return f"No prompt traces{scope}{f' with {filters}' if filters else ''} in {db_path}"


@click.command()
@workflow_option("workflow", help="Workflow name")
@sandbox_option()
@click.option(
    "-A",
    "--action",
    default=None,
    help="Action whose traces to print. Optional when another filter is given",
)
@click.option(
    "--record", "record_id", default=None, help="Only this record: its id or source_guid"
)
@click.option("--vendor", default=None, help="Only traces of this vendor (any case)")
@click.option("--model", default=None, help="Only traces of this model (any case)")
@click.option(
    "--run-mode", type=click.Choice(["online", "batch"]), default=None, help="Only this run mode"
)
@click.option(
    "--run",
    default=CURRENT_RUN,
    show_default=True,
    help="'current': the traces of the answers that stand, and of the records still open. "
    "'all': every run the store keeps. Or one run: its id, its label, or its last characters",
)
@click.option("--min-length", type=_LENGTH, default=None, help="Answer at least this long")
@click.option(
    "--max-length",
    type=_LENGTH,
    default=None,
    help="Answer at most this long, in stored characters. For empty answers use --empty",
)
@click.option("--min-prompt-length", type=_LENGTH, default=None, help="Prompt at least this long")
@click.option("--max-prompt-length", type=_LENGTH, default=None, help="Prompt at most this long")
@click.option("--grep", default=None, help="Only traces whose text holds this (any case)")
@click.option(
    "--grep-in",
    type=click.Choice(list(GREP_FIELDS)),
    multiple=True,
    help="Where --grep looks (repeatable). Default: prompt, context and response",
)
@click.option(
    "--empty",
    is_flag=True,
    help='Only answers with no words in them, such as "", [] or [{}]',
)
@click.option(
    "--unanswered",
    is_flag=True,
    help="Only calls with no response recorded: a batch still out, or a call that failed",
)
@click.option("--list", "as_list", is_flag=True, help="One line per trace instead of the text")
@click.option("--count", "as_count", is_flag=True, help="Print only the number of traces")
@click.option(
    "--runs",
    "as_runs",
    is_flag=True,
    help="List the runs that wrote traces, newest first, with their labels; -A narrows them",
)
@click.option(
    "--diff",
    "diff_sides",
    nargs=2,
    default=None,
    metavar="A B",
    help="Compare two runs of one action: each a run id, label, 'current', 'previous', "
    "or a file that --save-run wrote. Needs -A",
)
@click.option("--stat", is_flag=True, help="With --diff: print only the summary")
@click.option(
    "--stats",
    is_flag=True,
    help="With --diff: test whether each metric moved by more than chance, and print the table",
)
@click.option(
    "--margin",
    type=click.FloatRange(min=0, min_open=True),
    default=None,
    help="With --stats: how far a rate with a direction may move the bad way, in points "
    "(0.03 = 3 points); gives each such rate a non-inferiority verdict",
)
@click.option(
    "--fail-on",
    type=click.Choice([_INFERIOR_GATE, _WORSE_GATE]),
    default=None,
    help="With --stats: exit 1 when a metric is inferior (needs --margin) or significantly "
    "worse; exit 2 when there are too few pairs to judge",
)
@click.option("--all", "show_all", is_flag=True, help="With --diff: print the unchanged pairs too")
@click.option(
    "--diff-context", is_flag=True, help="With --diff: compare the context of each prompt too"
)
@click.option(
    "--exit-code", is_flag=True, help="With --diff: exit 1 when a pair changed, as git diff does"
)
@click.option(
    "--save-run",
    "save_path",
    type=click.Path(dir_okay=False, writable=True),
    default=None,
    help="Save the traces --run selects for -A to this file (.gz compresses it), for a "
    "later --diff",
)
@click.option("--json", "as_json", is_flag=True, help="Print the traces as a JSON list")
@handles_user_errors("traces")
def traces(
    workflow: str,
    action: str | None,
    record_id: str | None,
    vendor: str | None,
    model: str | None,
    run_mode: str | None,
    run: str,
    min_length: int | None,
    max_length: int | None,
    min_prompt_length: int | None,
    max_prompt_length: int | None,
    grep: str | None,
    grep_in: tuple[str, ...],
    empty: bool,
    unanswered: bool,
    as_list: bool,
    as_count: bool,
    as_runs: bool,
    diff_sides: tuple[str, str] | None,
    stat: bool,
    stats: bool,
    margin: float | None,
    fail_on: str | None,
    show_all: bool,
    diff_context: bool,
    exit_code: bool,
    save_path: str | None,
    as_json: bool,
) -> None:
    """Print the prompt, context and response an action's records were run with.

    Filters combine with AND. The store keeps this text compressed, so read it here
    rather than with sqlite3. No match is a result, not an error: it exits 0.
    """
    if grep_in and grep is None:
        raise click.UsageError("--grep-in needs --grep")
    if empty and unanswered:
        raise click.UsageError("--empty and --unanswered cannot be used together")
    if sum((as_list, as_json, as_count)) > 1:
        raise click.UsageError("Give one of --list, --json and --count")
    if as_runs and (as_list or as_count):
        raise click.UsageError("--runs lists runs; it takes --json and -A, not --list or --count")
    _check_diff_options(
        diff_sides,
        action,
        run,
        stat,
        show_all,
        diff_context,
        exit_code,
        save_path,
        as_list or as_count or as_runs,
    )
    _check_stats_options(
        stats, diff_sides, stat, show_all, diff_context, exit_code, margin, fail_on
    )
    _check_save_run_options(save_path, action, run, as_json or as_list or as_count or as_runs)
    query = TraceQuery(
        action=action,
        record=record_id,
        vendor=vendor,
        model=model,
        run_mode=run_mode,
        run=run,
        min_length=min_length,
        max_length=max_length,
        min_prompt_length=min_prompt_length,
        max_prompt_length=max_prompt_length,
        grep=grep,
        grep_in=grep_in or tuple(GREP_FIELDS),
        answer=EMPTY if empty else UNANSWERED if unanswered else None,
    )
    problems = query.problems()
    if problems:
        raise click.UsageError("; ".join(problems))
    if as_runs and query.has_filter():
        raise click.UsageError("--runs lists runs; it takes -A and no other filter")
    if action is None and not query.has_filter() and not as_runs:
        raise click.UsageError("Give -A/--action, or a filter such as --vendor or --empty")

    # A usage error is reported before the project is looked for, as Click reports its own.
    project_root = enter_project()
    workflow_name = Path(workflow).stem
    paths = ProjectPathsFactory.create_project_paths(
        workflow_name, workflow, auto_create=False, project_root=project_root
    )
    db_path = sandbox.store_file(paths.io_dir, workflow_name)
    failure = _CompareFailed if exit_code else click.ClickException
    if not db_path.exists():
        raise failure(f"No store for workflow '{workflow_name}' at {db_path}")

    backend = SQLiteBackend.create_readonly(db_path)
    with closing(backend), _read_errors(exit_code):
        store = backend.trace_store()
        if diff_sides is not None:
            assert action is not None
            pairs, side_a, side_b = _diff(store, action, diff_sides, query, diff_context)
        if as_runs:
            runs = store.runs(action)
            if as_json:
                click.echo(printable_json(json.dumps([asdict(info) for info in runs], indent=2)))
            elif runs:
                _print_runs(runs)
            else:
                scope = f" for action '{action}'" if action is not None else ""
                click.echo(f"No runs with traces{scope} in {db_path}", err=True)
            return
        if query.run.strip() not in (CURRENT_RUN, ALL_RUNS):
            resolved = resolve_run(store, query.run)
            if resolved.note:
                click.echo(resolved.note, err=True)
            if len(resolved.run_ids) == 1:
                query = replace(query, run=resolved.run_id)
        if diff_sides is None:
            if action is not None:
                _check_action(store, action, db_path)
            if as_count:
                click.echo(count_traces(store, query))
                return
            stream = read_traces(store, query)
            if as_list:
                if not _print_list(stream, backend.run_labels()):
                    click.echo(_no_match(query, db_path), err=True)
                return
            found = list(stream)
            run_labels = backend.run_labels()
            saved_label = (
                run_labels.get(query.run, query.run if query.run in run_labels.values() else None)
                if save_path
                else None
            )

    if diff_sides is not None:
        assert action is not None
        _print_diff(
            action,
            side_a,
            side_b,
            pairs,
            stats=stats,
            stat=stat,
            show_all=show_all,
            as_json=as_json,
            margin=margin,
            fail_on=fail_on,
            workflow=workflow_name,
            project_root=project_root,
        )
        if exit_code and trace_diff.changed(pairs):
            raise SystemExit(1)
        return
    if save_path is not None:
        if not found:
            click.echo(_no_match(query, db_path) + "; nothing saved", err=True)
            return
        assert action is not None
        count = save_run(Path(save_path), SavedRun(action, query.run, saved_label, found))
        click.echo(f"Saved {count} traces of {action} ({query.run}) to {save_path}", err=True)
        return

    if not found and not as_json:
        click.echo(_no_match(query, db_path), err=True)
        return

    if as_json:
        click.echo(printable_json(json.dumps(found, indent=2, ensure_ascii=False)))
    else:
        for trace in found:
            _print_trace(trace)
