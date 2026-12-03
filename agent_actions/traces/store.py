"""The port every reader of prompt traces goes through, whatever stores them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

from agent_actions.traces.query import TraceQuery

# An optional capability: the adapter applies ``--grep`` itself, with an index.
TEXT_SEARCH = "text_search"


class UnknownRunError(ValueError):
    """A run the store holds no trace for; ``runs`` lists what it does hold."""

    def __init__(self, run: str, runs: list[str], *, ambiguous: bool = False) -> None:
        self.run = run
        self.runs = runs
        reason = "names more than one run" if ambiguous else "matches no run with traces"
        listed = ", ".join(runs) if runs else "none"
        super().__init__(f"--run {run} {reason}. Runs with traces, newest first: {listed}")


class TraceStore(Protocol):
    """Where traces live. Text comes back plain; how it is stored is the adapter's own."""

    capabilities: frozenset[str]

    def traces(self, query: TraceQuery) -> Iterator[dict[str, Any]]:
        """The traces the query selects, oldest first; ``--grep`` only with ``TEXT_SEARCH``."""
        ...

    def runs(self, action: str | None) -> list[str]:
        """The run ids with traces, for one action or for all, newest first."""
        ...


def read_traces(store: TraceStore, query: TraceQuery) -> Iterator[dict[str, Any]]:
    """The traces a query selects, applying ``--grep`` in Python when the store cannot."""
    found = store.traces(query)
    if query.grep is None or TEXT_SEARCH in store.capabilities:
        return found
    return (trace for trace in found if query.matches_text(trace))
