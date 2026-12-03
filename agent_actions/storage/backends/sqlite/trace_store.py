"""The SQLite adapter behind the ``TraceStore`` port."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from agent_actions.traces.query import ALL_RUNS, CURRENT_RUN, TraceQuery
from agent_actions.traces.store import UnknownRunError

if TYPE_CHECKING:
    from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

_BATCH = 256
_RUNS_LISTED = 10

# For each record (its source_guid, or its record_id when it has none), the run of its
# newest trace. A trace is current when it belongs to that run.
_CURRENT_IDS = """
    SELECT id FROM (
        SELECT id, run_id,
               FIRST_VALUE(run_id) OVER (
                   PARTITION BY action_name, COALESCE(source_guid, record_id)
                   ORDER BY id DESC
               ) AS newest_run
        FROM prompt_trace {where}
    ) WHERE run_id IS newest_run
"""


class SQLiteTraceStore:
    """Reads ``prompt_trace`` for the trace engines; it never writes.

    The text is stored zlib-compressed, so SQL cannot search it: this adapter has no
    ``TEXT_SEARCH`` and the port applies ``--grep`` after decompression.
    """

    capabilities: frozenset[str] = frozenset()

    def __init__(self, backend: SQLiteBackend) -> None:
        self._backend = backend

    def runs(self, action: str | None) -> list[str]:
        where, params = ("WHERE action_name = ?", [action]) if action else ("", [])
        sql = (
            f"SELECT run_id FROM prompt_trace {where} "  # nosec B608  # only a fixed clause
            "GROUP BY run_id ORDER BY MAX(id) DESC"
        )
        with self._backend._lock:
            rows = self._backend.connection.execute(sql, params).fetchall()
        return [row[0] for row in rows if row[0] is not None]

    def traces(self, query: TraceQuery) -> Iterator[dict[str, Any]]:
        clauses, params = self._filters(query)
        clauses.extend(self._run_clause(query, params))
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
            params.append(query.action)
        if query.record is not None:
            clauses.append("(record_id = ? OR source_guid = ?)")
            params += [query.record, query.record]
        if query.vendor is not None:
            clauses.append("LOWER(model_vendor) = LOWER(?)")
            params.append(query.vendor)
        if query.model is not None:
            clauses.append("LOWER(model_name) = LOWER(?)")
            params.append(query.model)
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

    def _run_clause(self, query: TraceQuery, params: list[Any]) -> list[str]:
        if query.run == ALL_RUNS:
            return []
        if query.run == CURRENT_RUN:
            scope, scope_params = (
                ("WHERE action_name = ?", [query.action]) if query.action else ("", [])
            )
            params.extend(scope_params)
            return [f"id IN ({_CURRENT_IDS.format(where=scope)})"]
        params.append(self._resolve_run(query.run, query.action))
        return ["run_id = ?"]

    def _resolve_run(self, run: str, action: str | None) -> str:
        """A run id, or the one run whose id ends with ``run`` (its 8-character suffix)."""
        runs = self.runs(action)
        if run in runs:
            return run
        matches = [known for known in runs if known.endswith(run)]
        if len(matches) == 1:
            return matches[0]
        raise UnknownRunError(run, runs[:_RUNS_LISTED], ambiguous=len(matches) > 1)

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
