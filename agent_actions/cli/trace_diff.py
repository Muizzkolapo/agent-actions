"""`agac traces --diff`: read the two sides, pair them, and print what changed."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click

from agent_actions.traces.diff import CHANGED, ONLY_A, ONLY_B, UNCHANGED, Pair, compare, summarize
from agent_actions.traces.query import CURRENT_RUN, PREVIOUS_RUN, TraceQuery
from agent_actions.traces.saved_run import SavedRunError, load_run
from agent_actions.traces.store import RunInfo, TraceStore, read_traces, resolve_run

if TYPE_CHECKING:
    from agent_actions.traces.report import ComparisonReport, Metric


@dataclass(frozen=True)
class Side:
    name: str
    label: str | None
    traces: list[dict[str, Any]]

    def title(self) -> str:
        return f"{self.name} ({self.label})" if self.label else self.name


def read_side(store: TraceStore, action: str, spec: str, *, files: bool = True) -> Side:
    """A side of the diff: a saved file, ``current``, ``previous``, or a run in the store.

    With ``files=False`` a side is only ever a run, so a name never reads a file on disk.
    """
    if files and spec not in (CURRENT_RUN, PREVIOUS_RUN) and Path(spec).is_file():
        try:
            saved = load_run(Path(spec))
        except SavedRunError as e:
            raise click.UsageError(str(e)) from None
        if saved.action and saved.action != action:
            raise click.UsageError(
                f"{spec} holds a run of action '{saved.action}', not '{action}'. "
                "A diff compares one action with itself"
            )
        return Side(spec, saved.label, saved.traces)
    query = TraceQuery(action=action)
    if spec == CURRENT_RUN:
        return Side(CURRENT_RUN, None, list(read_traces(store, query)))
    runs = store.runs(action)
    if spec == PREVIOUS_RUN:
        group = _previous_runs(runs)
        if not group:
            prepared = sum(1 for run in runs if run.prepared != 0)
            raise click.UsageError(
                f"'previous' is the run before the newest run of '{action}', and the store "
                f"holds {prepared} run(s) of it. Name the runs, or give a saved run file"
            )
        traces = [
            trace
            for run in reversed(group)
            for trace in read_traces(store, replace(query, run=run.run_id))
        ]
        return Side(group[-1].run_id, group[-1].label, traces)
    else:
        resolved = resolve_run(store, spec)
        if resolved.note:
            click.echo(resolved.note, err=True)
        if len(resolved.run_ids) > 1:
            # A label of several runs (the passes of one --wait run): read them together.
            return Side(spec, spec, list(read_traces(store, replace(query, run=spec))))
        info = next(run for run in store.runs(None) if run.run_id == resolved.run_id)
    return Side(info.run_id, info.label, list(read_traces(store, replace(query, run=info.run_id))))


def _previous_runs(runs: list[RunInfo]) -> list[RunInfo]:
    """The runs of the run before the newest, newest first; empty when there is none.

    A run that prepared no record of the action (no attempt 0, as a --wait collect pass
    that wrote only repair rounds) finished the run before it, so it joins that run.
    """
    starts = [index for index, run in enumerate(runs) if run.prepared != 0]
    if len(starts) < 2:
        return []
    return runs[starts[0] + 1 : starts[1] + 1]


def narrow(pairs: list[Pair], query: TraceQuery) -> list[Pair]:
    """The pairs whose record matches the filters on either side."""
    if not query.has_filter():
        return pairs
    return [
        pair
        for pair in pairs
        if any(side is not None and query.matches(side) for side in (pair.a, pair.b))
    ]


def diff(a: Side, b: Side, action: str, query: TraceQuery, *, context: bool) -> list[Pair]:
    for side in (a, b):
        if not side.traces:
            raise click.ClickException(
                f"{side.title()} holds no traces of '{action}': the run did not answer it. "
                f"To compare, answer it again with agac run --rerun {action}"
            )
    return narrow(compare(a.traces, b.traces, context=context), query)


def print_text(a: Side, b: Side, pairs: list[Pair], *, stat: bool, show_all: bool) -> None:
    summary = summarize(pairs)
    click.echo(f"--- A: {a.title()}")
    click.echo(f"+++ B: {b.title()}")
    click.echo(
        f"  {summary.pairs} pairs: {summary.prompt_changed} prompt changed, "
        f"{summary.answer_changed} answer changed, {summary.model_changed} model changed, "
        f"{summary.unchanged} unchanged, "
        f"{summary.only_a} only in A, {summary.only_b} only in B"
    )
    if summary.models_a == summary.models_b:
        click.echo(f"  model: {', '.join(summary.models_a) or '-'} in both runs")
    else:
        click.echo(
            f"  model: A {', '.join(summary.models_a) or '-'}; "
            f"B {', '.join(summary.models_b) or '-'}"
        )
    if stat:
        return
    for pair in pairs:
        if pair.status == UNCHANGED and not show_all:
            continue
        click.echo()
        click.echo(f"=== {_heading(pair)} ===")
        if pair.model_changed:
            click.echo(f"--- model\n  {_model(pair.a)} -> {_model(pair.b)}")
        for title, lines in (("prompt", pair.prompt), ("context", pair.context)):
            if lines:
                click.echo(f"--- {title}")
                for line in lines[2:]:
                    click.echo(line)
        if pair.fields:
            click.echo("--- answer")
            for change in pair.fields:
                click.echo(_field_line(change))
                for line in change.lines:
                    click.echo(f"    {line}")
        elif pair.answer:
            click.echo("--- answer")
            for line in pair.answer[2:]:
                click.echo(line)


def as_json(a: Side, b: Side, pairs: list[Pair], *, stat: bool, show_all: bool) -> str:
    """The diff as one JSON object: the pairs that changed (all with ``show_all``), or
    only the summary with ``stat``."""

    def side(trace: dict[str, Any] | None) -> dict[str, Any] | None:
        if trace is None:
            return None
        return {
            "record_id": trace.get("record_id"),
            "run_id": trace.get("run_id"),
            "model": _model(trace),
        }

    document: dict[str, Any] = {
        "a": {"name": a.name, "label": a.label},
        "b": {"name": b.name, "label": b.label},
        "summary": asdict(summarize(pairs)),
    }
    if stat:
        return json.dumps(document, indent=2, ensure_ascii=False, default=str)
    document["pairs"] = [
        {
            "source": pair.source,
            "status": pair.status,
            "by_position": pair.by_position,
            "a": side(pair.a),
            "b": side(pair.b),
            "prompt_changed": pair.prompt_changed,
            "answer_changed": pair.answer_changed,
            "prompt_diff": list(pair.prompt),
            "context_diff": list(pair.context),
            "answer_diff": list(pair.answer),
            "answer_fields": [asdict(change) for change in pair.fields],
        }
        for pair in pairs
        if show_all or pair.status != UNCHANGED
    ]
    return json.dumps(document, indent=2, ensure_ascii=False, default=str)


def print_stats(report: ComparisonReport) -> None:
    """Print the metric table; the change column names a change unlikely to be chance."""
    from agent_actions.traces.report import INCONCLUSIVE

    click.echo(f"--- A: {_name(report.a)}")
    click.echo(f"+++ B: {_name(report.b)}")
    click.echo(
        f"  {report.pairs} pairs; p-values corrected ({report.correction}); a change is "
        f"named when its corrected p-value is below {report.alpha}"
    )
    if report.margin is not None:
        click.echo(f"  margin {report.margin:g}: a rate may move this far the bad way")
    if report.note:
        click.echo(f"  {report.note}")
    if report.metrics:
        header = ("metric", "kind", "pairs", "changed", "A", "B", "effect", "95% interval")
        rows: list[tuple[str, ...]] = [(*header, "p", "corrected", "change")]
        rows += [_stats_row(metric) for metric in report.metrics]
        if report.margin is not None:
            verdicts = [metric.verdict or "" for metric in report.metrics]
            rows = [
                (*row, verdict) for row, verdict in zip(rows, ["verdict", *verdicts], strict=True)
            ]
        widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
        right = {2, 3, 4, 5, 6, 8, 9}
        click.echo()
        for row in rows:
            cells = [
                cell.rjust(width) if i in right else cell.ljust(width)
                for i, (cell, width) in enumerate(zip(row, widths, strict=True))
            ]
            click.echo(("  " + "  ".join(cells)).rstrip())
    for metric in report.metrics:
        if metric.note:
            click.echo(f"  not tested: {metric.name} ({metric.note})")
        if metric.detail.get("direction_ignored"):
            click.echo(
                f"  direction ignored: {metric.name}; a label's shares have no better or "
                "worse way to move"
            )
        if metric.detail.get("definition_changed"):
            click.echo(
                f"  changed rule: {metric.name}; its definition differs between the runs, so "
                "the two pass rates check different things"
            )
        if metric.verdict == INCONCLUSIVE and metric.pairs_to_decide:
            click.echo(
                f"  inconclusive: {metric.name}; about {metric.pairs_to_decide} pairs would "
                "decide it at the spread seen"
            )
    for item in report.skipped:
        click.echo(f"  not measured: {item['name']} ({item['reason']})")


def changed(pairs: list[Pair]) -> bool:
    return any(pair.status in (CHANGED, ONLY_A, ONLY_B) for pair in pairs)


def _model(trace: dict[str, Any] | None) -> str:
    if trace is None:
        return "-"
    return f"{trace.get('model_vendor') or '-'} {trace.get('model_name') or '-'}"


def _heading(pair: Pair) -> str:
    record = (pair.b or pair.a or {}).get("record_id")
    if pair.status == ONLY_A:
        what = "only in A"
    elif pair.status == ONLY_B:
        what = "only in B"
    elif pair.status == UNCHANGED:
        what = "unchanged"
    else:
        what = ", ".join(
            name
            for name, flag in (
                ("model changed", pair.model_changed),
                ("prompt changed", pair.prompt_changed),
                ("context changed", pair.context_changed),
                ("answer changed", pair.answer_changed),
            )
            if flag
        )
    position = ", paired by position" if pair.by_position else ""
    return f"record {record} (source {pair.source}) {what}{position}"


def _value(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _field_line(change: Any) -> str:
    if change.kind == "added":
        return f"+ {change.path}: {_value(change.new)}"
    if change.kind == "removed":
        return f"- {change.path}: {_value(change.old)}"
    if change.lines:
        return f"  {change.path}: changed"
    return f"  {change.path}: {_value(change.old)} -> {_value(change.new)}"


def _name(side: dict[str, str | None]) -> str:
    name = side.get("name") or "-"
    return f"{name} ({side['label']})" if side.get("label") else name


def _stats_row(metric: Metric) -> tuple[str, ...]:
    from agent_actions.traces.report import BOOLEAN, LABEL

    def value(number: Any) -> str:
        if metric.kind == LABEL:
            text = str(number)
            return text if len(text) <= 16 else text[:15] + "..."
        if metric.kind == BOOLEAN:
            return f"{number * 100:.1f}%"
        return f"{number:.4g}"

    def change(number: float) -> str:
        if metric.kind == BOOLEAN:
            return f"{number * 100:+.1f} pts"
        if metric.kind == LABEL:
            return f"{number:.2f}"
        return f"{number:+.4g}"

    interval = "-"
    if metric.interval is not None:
        interval = f"[{change(metric.interval[0])}, {change(metric.interval[1])}]"
    return (
        metric.name,
        metric.kind,
        str(metric.pairs),
        f"{metric.changed * 100:.0f}%",
        value(metric.a),
        value(metric.b),
        change(metric.effect),
        interval,
        "-" if metric.p is None else f"{metric.p:.3g}",
        "-" if metric.p_corrected is None else f"{metric.p_corrected:.3g}",
        metric.change or "",
    )
