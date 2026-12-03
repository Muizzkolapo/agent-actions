"""The SQLite adapter behind the ``TraceStore`` port."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from agent_actions.traces.query import ALL_RUNS, TraceQuery
from agent_actions.traces.store import UnknownRunError

if TYPE_CHECKING:
    from agent_actions.storage.backends.sqlite.prompt_traces import SQLitePromptTraceMixin

_BATCH = 256
_RUNS_LISTED = 10


def _as_written(identifier: str) -> str:
    """An action name or record id as ``write_prompt_trace`` stores it."""
    return identifier.strip().replace("\\", "/")


class SQLiteTraceStore:
    """Reads ``prompt_trace`` for the trace engine; it never writes.

    The text is stored zlib-compressed, so SQL cannot search it: this adapter has no
    ``TEXT_SEARCH``, and the port applies ``--grep`` and the answer filters after
    decompression.
    """

    capabilities: frozenset[str] = frozenset()

    def __init__(self, backend: SQLitePromptTraceMixin) -> None:
        self._backend = backend

    def runs(self, action: str | None) -> list[str]:
        where, params = ("WHERE action_name = ?", [_as_written(action)]) if action else ("", [])
        sql = (
            f"SELECT run_id FROM prompt_trace {where} "  # nosec B608  # only a fixed clause
            "GROUP BY run_id ORDER BY MAX(id) DESC"
        )
        with self._backend._lock:
            rows = self._backend.connection.execute(sql, params).fetchall()
        return [row[0] for row in rows if row[0] is not None]

    def traces(self, query: TraceQuery) -> Iterator[dict[str, Any]]:
        clauses, params = self._filters(query)
        if query.run != ALL_RUNS:
            clauses.append("run_id = ?")
            params.append(self._resolve_run(query.run.strip()))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT {self._backend._TRACE_SELECT_LIST} FROM prompt_trace "  # nosec B608
            f"{where} ORDER BY id"
        )
        return self._stream(sql, params)

    def _filters(self, query: TraceQuery) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if query.action is not None:
            clauses.append("action_name = ?")
            params.append(_as_written(query.action))
        if query.record is not None:
            # source_guid is stored as given; record_id as the writer normalized it.
            clauses.append("(record_id = ? OR source_guid = ?)")
            params += [_as_written(query.record), query.record.strip()]
        if query.vendor is not None:
            clauses.append("LOWER(model_vendor) = LOWER(?)")
            params.append(query.vendor.strip())
        if query.model is not None:
            clauses.append("LOWER(model_name) = LOWER(?)")
            params.append(query.model.strip())
        if query.run_mode is not None:
            clauses.append("run_mode = ?")
            params.append(query.run_mode)
        for column, low, high in (
            ("response_length", query.min_length, query.max_length),
            ("prompt_length", query.min_prompt_length, query.max_prompt_length),
        ):
            if low is not None:
                clauses.append(f"COALESCE({column}, 0) >= ?")
                params.append(low)
            if high is not None:
                clauses.append(f"COALESCE({column}, 0) <= ?")
                params.append(high)
        return clauses, params

    def _resolve_run(self, run: str) -> str:
        """A run id, or the one run whose id ends with ``run``.

        Runs belong to the whole workflow, so an action filter never makes a run unknown.
        """
        runs = self.runs(None)
        if run in runs:
            return run
        matches = [known for known in runs if known.endswith(run)]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise UnknownRunError(run, matches[:_RUNS_LISTED], ambiguous=True)
        raise UnknownRunError(run, runs[:_RUNS_LISTED])

    def _stream(self, sql: str, params: list[Any]) -> Iterator[dict[str, Any]]:
        backend = self._backend
        with backend._lock:
            cursor = backend.connection.cursor()
            cursor.execute(sql, params)
            batch = cursor.fetchmany(_BATCH)
        while batch:
            yield from (backend._decompress_trace_row(row) for row in batch)
            with backend._lock:
                batch = cursor.fetchmany(_BATCH)
