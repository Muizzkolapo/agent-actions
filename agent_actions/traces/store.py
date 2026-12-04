"""The port every reader of prompt traces goes through, whatever stores them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

from agent_actions.traces.query import TraceQuery

# An optional capability: the adapter applies ``--grep`` and the answer filters itself.
TEXT_SEARCH = "text_search"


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
        """The traces the query selects, oldest first. Without ``TEXT_SEARCH`` the store
        may ignore ``grep`` and ``answer``: ``read_traces`` applies them."""
        ...

    def runs(self, action: str | None) -> list[str]:
        """The run ids with traces, for one action or for all, newest first."""
        ...


def read_traces(store: TraceStore, query: TraceQuery) -> Iterator[dict[str, Any]]:
    """The traces a query selects, applying the text filters in Python when the store cannot."""
    found = store.traces(query)
    if (query.grep is None and query.answer is None) or TEXT_SEARCH in store.capabilities:
        return found
    return (trace for trace in found if query.matches_content(trace))
