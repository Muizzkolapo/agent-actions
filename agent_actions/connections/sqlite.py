"""A connection to a SQLite database file."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from agent_actions.connections.base import ColumnType
from agent_actions.connections.dbapi import _WHOLE, DbApiConnector, Dialect, _Holds
from agent_actions.connections.settings import read_settings

# The bits of a whole number that a REAL keeps.
_DOUBLE = 53
# The longest text of a whole number that an INTEGER keeps: a longer one becomes a REAL.
_INTEGERS = range(-(2**63), 2**63)
_WHOLE_TEXT = r"\s*[+-]?[0-9]{1,4000}\s*"


class SqliteSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str


class SqliteConnector(DbApiConnector):
    """Reads and writes one SQLite file; on the standard library, so the one every test runs on."""

    kind = "sqlite"
    keeps_fractions = True

    dialect = Dialect(
        param_style="qmark",
        types={
            ColumnType.TEXT: "TEXT",
            ColumnType.INTEGER: "INTEGER",
            ColumnType.REAL: "REAL",
            ColumnType.BOOLEAN: "BOOLEAN",
        },
        # A column with no type holds a value as written; TEXT would turn 1 into '1'.
        untyped=None,
        # The limit of a SQLite built before 3.32.
        max_params=999,
    )

    def __init__(self, path: Path) -> None:
        super().__init__()
        self._path = path

    @classmethod
    def from_settings(
        cls, name: str, settings: dict[str, Any], project_root: Path
    ) -> SqliteConnector:
        """``path`` is relative to the project."""
        return cls(project_root / read_settings(name, settings, SqliteSettings).path)

    def _connect(self) -> sqlite3.Connection:
        # Autocommit, so a write opens its own transaction and the CREATE TABLE
        # is rolled back with the rows.
        if self.read_only:
            uri = f"{self._path.resolve().as_uri()}?mode=ro"
            return sqlite3.connect(uri, uri=True, isolation_level=None)
        return sqlite3.connect(self._path, isolation_level=None)

    def _begin(self, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")

    def _kinds(self) -> list[_Holds]:
        return [_WHOLE, _DOUBLE]

    def _changes(self, value: Any, holds: _Holds, *, is_key: bool) -> bool:
        if holds == _WHOLE and isinstance(value, str) and re.fullmatch(_WHOLE_TEXT, value):
            if int(value) not in _INTEGERS:
                return True
        return super()._changes(value, holds, is_key=is_key)

    def _narrow_columns(
        self, connection: sqlite3.Connection, table: str
    ) -> Iterator[tuple[str, _Holds]]:
        """A column that turns a text into the number it reads as is one of numbers here:
        the driver tells no types."""
        *schema, name = table.split(".")
        cursor = connection.execute(
            "SELECT name, type FROM pragma_table_info(?, ?)",
            (name, schema[0] if schema else "main"),
        )
        for column, declared in cursor.fetchall():
            kind = declared.upper()
            if "INT" in kind:
                yield column, _WHOLE
            elif kind and not re.search("CHAR|CLOB|TEXT|BLOB", kind):
                yield column, _DOUBLE if re.search("REAL|FLOA|DOUB", kind) else _WHOLE
