"""The SQLite adapter behind the ``TraceStore`` port."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from agent_actions.errors.processing import SerializationError
from agent_actions.storage.backend import (
    DISPOSITION_DEFERRED,
    DISPOSITION_EXHAUSTED,
    DISPOSITION_FAILED,
    DISPOSITION_UNPROCESSED,
)
from agent_actions.traces.query import (
    ALL_RUNS,
    CURRENT_RUN,
    GREP_FIELDS,
    UNANSWERED,
    TraceQuery,
    as_written,
)
from agent_actions.traces.store import COUNT, RunInfo

if TYPE_CHECKING:
    from agent_actions.storage.backends.sqlite.prompt_traces import SQLitePromptTraceMixin

logger = logging.getLogger(__name__)

_BATCH = 256
# Records the store still tracks as not answered, keyed by source_guid.
_OPEN = (DISPOSITION_FAILED, DISPOSITION_EXHAUSTED, DISPOSITION_DEFERRED, DISPOSITION_UNPROCESSED)


class SQLiteTraceStore:
    """Reads ``prompt_trace`` for the trace engine; it never writes.

    The text is stored zlib-compressed, so SQL cannot search it: this adapter has no
    ``TEXT_SEARCH``, and the port applies ``--grep`` and the answer filters after
    decompression. ``count`` applies them itself, to the columns they read.
    """

    capabilities: frozenset[str] = frozenset({COUNT})

    def __init__(self, backend: SQLitePromptTraceMixin) -> None:
        self._backend = backend
        # Each action's current ids, worked out once for the life of this store.
        self._current: dict[str, set[int]] = {}

    def runs(self, action: str | None) -> list[RunInfo]:
        where = "WHERE run_id IS NOT NULL"
        params: list[Any] = []
        if action is not None:
            where += " AND action_name = ?"
            params.append(as_written(action))
        sql = (
            "SELECT run_id, COUNT(*), MIN(created_at), MAX(created_at), "  # nosec B608
            f"SUM(attempt = 0) FROM prompt_trace {where} GROUP BY run_id ORDER BY MAX(id) DESC"
        )
        with self._backend._lock:
            rows = self._backend.connection.execute(sql, params).fetchall()
        labels = self._backend.run_labels()
        return [
            RunInfo(row[0], row[1], row[2], row[3], labels.get(row[0]), row[4]) for row in rows
        ]

    def traces(self, query: TraceQuery) -> Iterator[dict[str, Any]]:
        where, params, current = self._where(query)
        sql = (
            f"SELECT id, {self._backend._TRACE_SELECT_LIST} FROM prompt_trace "  # nosec B608
            f"{where} ORDER BY id"
        )
        return self._stream(sql, params, current)

    def count(self, query: TraceQuery) -> int:
        """Count with SQL, decompressing only the text that ``grep`` or ``answer`` reads."""
        if query.answer == UNANSWERED and query.grep is None:
            # No response recorded is a NULL column: SQL can see it without the text.
            query = replace(query, answer=None)
            where, params, current = self._where(query, ["response_text IS NULL"])
        else:
            where, params, current = self._where(query)
        columns = [
            column
            for name, column in GREP_FIELDS.items()
            if (query.grep is not None and name in query.grep_in)
            or (query.answer is not None and column == "response_text")
        ]
        backend = self._backend
        if not columns:
            if current is None:
                sql = f"SELECT COUNT(*) FROM prompt_trace {where}"  # nosec B608
                with backend._lock:
                    return int(backend.connection.execute(sql, params).fetchone()[0])
            sql = f"SELECT id FROM prompt_trace {where}"  # nosec B608
            with backend._lock:
                rows = backend.connection.execute(sql, params).fetchall()
            return sum(1 for row in rows if row[0] in current)
        sql = f"SELECT id, {', '.join(columns)} FROM prompt_trace {where} ORDER BY id"  # nosec B608
        return sum(
            1 for trace in self._stream(sql, params, current) if query.matches_content(trace)
        )

    def _where(
        self, query: TraceQuery, extra: list[str] | None = None
    ) -> tuple[str, list[Any], set[int] | None]:
        """The WHERE clause and its parameters, and the ids to keep for ``current``."""
        clauses, params = self._filters(query)
        clauses += extra or []
        run = query.run.strip()
        current = None
        if run == CURRENT_RUN:
            # Only the actions with a row the other filters keep: the work is per action.
            current = set()
            for name in self._actions(clauses, params):
                current |= self._current_ids_of(name)
        elif run != ALL_RUNS:
            clauses.append("run_id = ?")
            params.append(run)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, params, current

    def actions(self) -> list[str]:
        return sorted(self._actions([], []))

    def current_ids(self, action: str | None) -> set[int]:
        """The ids of the current traces, for one action or for all.

        A trace is current when it drew an answer that stands: its ``record_id`` is the
        ``target_id`` (or ``parent_target_id``) of a record stored now, every attempt
        included. A record with no stored row keeps the traces of its newest preparation
        when the store still tracks it as open (failed, exhausted, deferred or
        unprocessed) or when they are in the action's newest run, so a failed call or a
        batch still out shows, and a record a later run replaced does not.
        """
        names = [as_written(action)] if action is not None else self._actions([], [])
        found: set[int] = set()
        for name in names:
            found |= self._current_ids_of(name)
        return found

    def _actions(self, clauses: list[str], params: list[Any]) -> list[str]:
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT DISTINCT action_name FROM prompt_trace {where}"  # nosec B608
        with self._backend._lock:
            rows = self._backend.connection.execute(sql, params).fetchall()
        return [row[0] for row in rows]

    def _current_ids_of(self, action: str) -> set[int]:
        if action not in self._current:
            self._current[action] = self._work_out_current_ids(action)
        return self._current[action]

    def _work_out_current_ids(self, action: str) -> set[int]:
        backend = self._backend
        stored: set[str] = set()
        # A delta row keeps the whole envelope, so the raw rows hold every identity.
        for path in backend.list_target_files(action):
            try:
                target_rows = backend._read_target_raw(action, path)
            except SerializationError as e:
                logger.warning(
                    "Cannot read %s/%s, so its records count as not stored in the current "
                    "traces: %s",
                    action,
                    path,
                    e,
                )
                continue
            for row in target_rows:
                stored.update(
                    value
                    for value in (row.get("target_id"), row.get("parent_target_id"))
                    if isinstance(value, str) and value
                )
        open_guids = {
            row["record_id"]
            for row in backend.get_disposition(action, snapshots=False)
            if row.get("disposition") in _OPEN
        }
        with backend._lock:
            rows = backend.connection.execute(
                "SELECT id, record_id, source_guid, run_id FROM prompt_trace "
                "WHERE action_name = ? ORDER BY id",
                [action],
            ).fetchall()
        if not rows:
            return set()
        newest_run = rows[-1][3]
        current: set[int] = set()
        answered: set[str] = set()
        newest_preparation: dict[str, str] = {}
        for trace_id, record_id, guid, _run in rows:
            key = guid or record_id
            if record_id in stored:
                current.add(trace_id)
                answered.add(key)
            else:
                newest_preparation[key] = record_id
        for trace_id, record_id, guid, run_id in rows:
            key = guid or record_id
            if (
                key not in answered
                and newest_preparation.get(key) == record_id
                and (key in open_guids or run_id == newest_run)
            ):
                current.add(trace_id)
        return current

    def _filters(self, query: TraceQuery) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if query.action is not None:
            clauses.append("action_name = ?")
            params.append(as_written(query.action))
        if query.record is not None:
            # source_guid is stored as given; record_id as the writer normalized it.
            clauses.append("(record_id = ? OR source_guid = ?)")
            params += [as_written(query.record), query.record.strip()]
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

    def _stream(
        self, sql: str, params: list[Any], keep: set[int] | None
    ) -> Iterator[dict[str, Any]]:
        backend = self._backend
        with backend._lock:
            cursor = backend.connection.cursor()
            cursor.execute(sql, params)
            batch = cursor.fetchmany(_BATCH)
        while batch:
            for row in batch:
                trace = dict(row)
                if keep is None or trace.pop("id") in keep:
                    trace.pop("id", None)
                    yield backend._decompress_trace_row(trace)
            with backend._lock:
                batch = cursor.fetchmany(_BATCH)
