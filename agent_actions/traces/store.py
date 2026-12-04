"""The port every reader of prompt traces goes through, whatever stores them."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import chain
from typing import Any, Protocol, cast

from agent_actions.traces.query import ALL_RUNS, CURRENT_RUN, TraceQuery

# An optional capability: the adapter applies ``--grep`` and the answer filters itself.
TEXT_SEARCH = "text_search"
# An optional capability: the adapter counts a query's traces itself (``CountingStore``).
COUNT = "count"
_RUNS_LISTED = 10


@dataclass(frozen=True)
class RunInfo:
    """One run that wrote traces: how many, when, and the label people gave it."""

    run_id: str
    traces: int
    first_at: str | None = None
    last_at: str | None = None
    label: str | None = None
    # Traces at attempt 0: a run with none only finished another run's work (a collect pass).
    prepared: int | None = None

    def name(self) -> str:
        """The run id, with its label when it has one."""
        return f"{self.run_id} ({self.label})" if self.label else self.run_id


@dataclass(frozen=True)
class ResolvedRun:
    """The runs a typed run names, newest first: one, or every run of a label."""

    run_ids: tuple[str, ...]
    note: str | None = None

    @property
    def run_id(self) -> str:
        return self.run_ids[0]


class UnknownRunError(ValueError):
    """A run the store holds no trace for; ``runs`` lists the candidates."""

    def __init__(self, run: str, runs: list[str], *, ambiguous: bool = False) -> None:
        self.run = run
        self.runs = runs
        if ambiguous:
            message = f"--run {run} names more than one run: {', '.join(runs)}"
        else:
            listed = ", ".join(runs) if runs else "none"
            message = f"--run {run} matches no run with traces. Runs with traces, newest first: "
            message += listed
        super().__init__(message)


class TraceStore(Protocol):
    """Where traces live. Text comes back plain; how it is stored is the adapter's own."""

    capabilities: frozenset[str]

    def traces(self, query: TraceQuery) -> Iterator[dict[str, Any]]:
        """The traces the query selects, oldest first. ``query.run`` is ``current``,
        ``all`` or an exact run id. Without ``TEXT_SEARCH`` the store may ignore ``grep``
        and ``answer``: ``read_traces`` applies them."""
        ...

    def runs(self, action: str | None) -> list[RunInfo]:
        """The runs with traces, for one action or for all, newest first, with labels."""
        ...

    def actions(self) -> list[str]:
        """The actions with traces, sorted, as the writer stores their names."""
        ...


class CountingStore(TraceStore, Protocol):
    def count(self, query: TraceQuery) -> int:
        """How many traces ``traces(query)`` would give after every filter, ``grep`` and
        ``answer`` included, reading no text that those filters do not need."""
        ...


def resolve_run(store: TraceStore, run: str) -> ResolvedRun:
    """The runs a person named: an id, a label, or the last characters of an id.

    Runs belong to the whole workflow, so an action never makes a run unknown. A label
    names every run that carries it: each pass of `agac run --label x --wait` is a run,
    and the submit pass and the collect passes hold one batch's traces between them.
    """
    run = run.strip()
    runs = store.runs(None)
    ids = [info.run_id for info in runs]
    if run in ids:
        return ResolvedRun((run,))
    labelled = tuple(info.run_id for info in runs if info.label == run)
    if labelled:
        note = None
        if len(labelled) > 1:
            note = f"--run {run} names {len(labelled)} runs; reading all of them: " + ", ".join(
                labelled
            )
        return ResolvedRun(labelled, note)
    matches = [known for known in ids if known.endswith(run)]
    if len(matches) == 1:
        return ResolvedRun((matches[0],))
    if matches:
        raise UnknownRunError(run, matches[:_RUNS_LISTED], ambiguous=True)
    raise UnknownRunError(run, [info.name() for info in runs[:_RUNS_LISTED]])


def read_traces(store: TraceStore, query: TraceQuery) -> Iterator[dict[str, Any]]:
    """The traces a query selects, applying the text filters in Python when the store cannot."""
    found: Iterator[dict[str, Any]]
    if query.run.strip() in (CURRENT_RUN, ALL_RUNS):
        found = store.traces(query)
    else:
        # Oldest run first, so the traces come in the order they were written.
        run_ids = reversed(resolve_run(store, query.run).run_ids)
        found = chain.from_iterable(store.traces(replace(query, run=r)) for r in run_ids)
    if (query.grep is None and query.answer is None) or TEXT_SEARCH in store.capabilities:
        return found
    return (trace for trace in found if query.matches_content(trace))


def count_traces(store: TraceStore, query: TraceQuery) -> int:
    """How many traces a query selects: what ``read_traces`` would give, counted."""
    if COUNT not in store.capabilities:
        return sum(1 for _ in read_traces(store, query))
    counter = cast(CountingStore, store)
    if query.run.strip() in (CURRENT_RUN, ALL_RUNS):
        return counter.count(query)
    run_ids = resolve_run(store, query.run).run_ids
    return sum(counter.count(replace(query, run=r)) for r in run_ids)
