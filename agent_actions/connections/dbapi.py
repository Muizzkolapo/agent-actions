"""One connector over any PEP 249 driver; a database adds how to connect and its dialect."""

from __future__ import annotations

import decimal
import importlib
import json
import logging
import re
from abc import abstractmethod
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from agent_actions.connections.base import (
    ColumnType,
    Connector,
    Row,
    WriteMode,
    json_safe,
    quoted_identifier,
)
from agent_actions.errors import ConfigurationError

logger = logging.getLogger(__name__)

_READ_BATCH = 1000

# How each driver says a table does not exist, in lower case.
_MISSING_TABLE = (
    "no such table",  # sqlite
    "does not exist",  # postgres, redshift, duckdb, snowflake
    "doesn't exist",  # mysql
    "not found: table",  # bigquery
    "table_or_view_not_found",  # databricks
)
# A probe error naming a schema or database (Snowflake's), or a right the role lacks, also
# says "does not exist" or "not found": the table is not absent, it cannot be reached.
# Postgres, MySQL and DuckDB name the table instead, and CREATE TABLE then fails.
_NOT_A_MISSING_TABLE = (
    'schema "',
    "schema '",
    'database "',
    "database '",
    "permission denied",
    "access denied",
    "insufficient privileges",
)
# Snowflake says this both for a table that is absent and for one the role may not read.
_ABSENT_OR_NOT_AUTHORIZED = "does not exist or not authorized"
_WRITE_BATCH = 500

# What a column keeps of a number: whole ones, true or false, those of a decimal type, or the
# ones that fit a binary fraction of so many bits.
_WHOLE, _TRUTH, _DECIMAL = "whole", "truth", "decimal"
_Holds = str | int

_STANDARD_TYPES: Mapping[ColumnType, str] = {
    ColumnType.TEXT: "TEXT",
    ColumnType.INTEGER: "BIGINT",
    ColumnType.REAL: "DOUBLE PRECISION",
    ColumnType.BOOLEAN: "BOOLEAN",
}


@dataclass(frozen=True)
class Dialect:
    """How one database spells what every database is asked for."""

    param_style: Literal["qmark", "format", "named"] = "format"
    quote: str = '"'
    # Quote each name upper-cased: the name a database that folds unquoted names
    # stores, still quoted, so a reserved word is a name and not a keyword.
    fold_upper: bool = False
    # The most values one statement binds; a batch is split to stay under it.
    max_params: int = 2000
    types: Mapping[ColumnType, str] = field(default_factory=lambda: _STANDARD_TYPES)
    # The type of a column given none; None declares the column with no type.
    untyped: str | None = "TEXT"
    # The type a key is cast to so it compares as text, whatever its column holds.
    text_cast: str = "TEXT"
    # Whether two column names that differ only in case are different columns.
    case_sensitive_names: bool = False
    add_column: str = "ALTER TABLE {table} ADD COLUMN {column}"

    def identifier(self, name: str) -> str:
        return quoted_identifier(name.upper() if self.fold_upper else name, self.quote)

    def markers(self, count: int) -> list[str]:
        """The *count* value markers of one statement, in order."""
        if self.param_style == "named":
            return [f":p{position}" for position in range(count)]
        return ["?" if self.param_style == "qmark" else "%s"] * count

    def bound(self, values: Sequence[Any]) -> Any:
        """*values* as the driver takes them for :meth:`markers`."""
        if self.param_style == "named":
            return {f"p{position}": value for position, value in enumerate(values)}
        return tuple(values)

    def column(self, name: str, kind: ColumnType | None) -> str:
        declared = self.untyped if kind is None else self.types[kind]
        return f"{self.identifier(name)} {declared}" if declared else self.identifier(name)

    def as_text(self, name: str) -> str:
        return f"CAST({self.identifier(name)} AS {self.text_cast})"

    def same_name(self, name: str) -> str:
        """*name* as the database tells it from another."""
        return name if self.case_sensitive_names else name.lower()


class DbApiConnector(Connector):
    """Reads and writes through a PEP 249 connection.

    A write is one transaction where the database has them. Where it has none
    (see a connector's own notes), a write that stops partway is put right by
    writing again: a replace or a merge written twice leaves what one leaves.
    """

    dialect = Dialect()
    # The connection type a project names, which is also the name of the driver's extra.
    kind = "database"
    # Rows given to one `_insert`; None gives it every row of the write at once.
    write_batch: int | None = _WRITE_BATCH
    # The module `_connect` imports; None for one the standard library holds.
    driver: str | None = None

    # The driver's types, as text in lower case, of a column that holds whole numbers only.
    # Such a database rounds a fraction and says nothing.
    whole_types: Collection[str] = frozenset()
    # Its types of a decimal number, whole when the scale the driver gives is 0.
    decimal_types: Collection[str] = frozenset()
    # Its types of a binary fraction, and the bits of a whole number that each keeps.
    float_types: Mapping[str, int] = {}
    # Its types of a boolean, where the database takes any number for one.
    boolean_types: Collection[str] = frozenset()
    # A column of whole numbers that keeps a fraction as it is.
    keeps_fractions = False

    def __init__(self) -> None:
        self._connection: Any = None

    @classmethod
    def check_driver(cls) -> None:
        """Refuse a connection whose driver is not installed, before it is opened."""
        if cls.driver is None:
            return
        try:
            importlib.import_module(cls.driver)
        except ImportError as error:
            raise ConfigurationError(
                f"A {cls.kind} connection needs a driver that is not installed "
                f"({cls.driver}). Install it with: pip install 'agent-actions[{cls.kind}]'",
                cause=error,
            ) from error

    @abstractmethod
    def _connect(self) -> Any:
        """Open the driver's connection; raise whatever the driver raises."""

    def _begin(self, connection: Any) -> None:
        """Start a transaction, for a driver that does not start one itself."""

    def _commit(self, connection: Any) -> None:
        connection.commit()

    def _cursor(self, connection: Any) -> Any:
        """A cursor whose statements run in the connection's own transaction."""
        return connection.cursor()

    def _read_cursor(self, connection: Any) -> Any:
        return self._cursor(connection)

    def _column_name(self, name: str) -> str:
        """The field a result column becomes."""
        return name

    def _insert(self, cursor: Any, table: str, columns: Sequence[str], rows: list[Any]) -> None:
        """Add *rows*, many to a statement; a database with a faster path overrides this.

        One INSERT a row is one round trip, and on a warehouse one job, a row.
        """
        dialect = self.dialect
        names = ", ".join(dialect.identifier(column) for column in columns)
        target = dialect.identifier(table)
        for chunk in _statement_chunks(rows, len(columns), dialect.max_params):
            markers = iter(dialect.markers(len(chunk) * len(columns)))
            values = ", ".join(
                "(" + ", ".join(next(markers) for _ in columns) + ")" for _ in chunk
            )
            # Names are validated identifiers and every value is bound.
            statement = f"INSERT INTO {target} ({names}) VALUES {values}"  # nosec B608
            cursor.execute(statement, dialect.bound([value for row in chunk for value in row]))

    def _open(self) -> Any:
        if self._connection is None:
            try:
                self._connection = self._connect()
            except ConfigurationError:
                raise
            except ImportError as error:
                raise ConfigurationError(
                    f"A {self.kind} connection needs a driver that is not installed "
                    f"({error.name}). Install it with: pip install 'agent-actions[{self.kind}]'",
                    cause=error,
                ) from error
            except Exception as error:
                raise ConfigurationError(
                    f"Cannot connect to the {self.kind} database: {error}", cause=error
                ) from error
        return self._connection

    def check(self) -> None:
        for _ in self.read("SELECT 1 AS answered"):
            return

    def read(self, query: str) -> Iterator[Row]:
        connection = self._open()
        cursor = None
        try:
            cursor = self._read_cursor(connection)
            cursor.execute(query)
            if cursor.description is None:
                raise ConfigurationError(
                    "The query returned no rows to read: end it in a SELECT",
                    context={"query": query},
                )
            names = [self._column_name(column[0]) for column in cursor.description]
            repeated = sorted({name for name in names if names.count(name) > 1})
            if repeated:
                raise ConfigurationError(
                    f"The query returns {', '.join(repeated)} more than once; give each "
                    "column its own name with AS",
                    context={"query": query, "repeated": repeated},
                )
            while batch := cursor.fetchmany(_READ_BATCH):
                for values in batch:
                    yield dict(zip(names, values, strict=True))
        except ConfigurationError:
            raise
        except Exception as error:
            raise ConfigurationError(
                f"The query failed: {error}", context={"query": query}, cause=error
            ) from error
        finally:
            # Closed on every path: an unbuffered result left open blocks the next query.
            _close_quietly(cursor)
            self._rollback(connection)

    def write(
        self,
        table: str,
        columns: Sequence[str],
        rows: Iterable[Sequence[Any]],
        *,
        mode: WriteMode,
        key: Sequence[str] = (),
        types: Mapping[str, ColumnType] | None = None,
    ) -> int:
        if self.read_only:
            raise ConfigurationError(f"Cannot write {table}: the connection was opened to read")
        if mode is WriteMode.MERGE and not key:
            raise ConfigurationError(
                "A merge needs the key columns that identify a row", context={"table": table}
            )
        missing = [column for column in key if column not in columns]
        if missing:
            raise ConfigurationError(
                f"The key of {table} names {', '.join(missing)}, which the rows do not hold "
                f"(they hold {', '.join(columns)})",
                context={"table": table, "key": list(key)},
            )
        rows = list(rows)
        positions = [columns.index(column) for column in key]
        if key and mode is not WriteMode.REPLACE:
            refuse_unmatchable_keys(table, key, positions, rows)
        if mode is WriteMode.APPEND and key:
            rows = self._not_held(table, rows, positions, key)
        dialect = self.dialect
        target = dialect.identifier(table)
        connection = self._open()
        held = self._held_columns(connection, table)
        if not rows and (held is None or mode is not WriteMode.REPLACE):
            return 0
        if held is not None:
            self._refuse_a_changed_value(connection, table, columns, rows, key)
        written = 0
        try:
            self._begin(connection)
            cursor = self._cursor(connection)
            if held is None:
                kinds = types or {}
                declared = ", ".join(dialect.column(name, kinds.get(name)) for name in columns)
                cursor.execute(f"CREATE TABLE IF NOT EXISTS {target} ({declared})")
            else:
                self._add_missing_columns(cursor, table, columns, held, types or {})
            if mode is WriteMode.REPLACE:
                cursor.execute(f"DELETE FROM {target} WHERE 1 = 1")  # nosec B608
            for batch in _batches(rows, self.write_batch or len(rows) or 1):
                if mode is WriteMode.MERGE:
                    self._delete_keyed(cursor, table, key, positions, batch)
                self._insert(cursor, table, columns, batch)
                written += len(batch)
            # In a new table only a key that its schema declares a fraction changes its text.
            new = held is None and ColumnType.REAL not in map((types or {}).get, key)
            if key and mode is not WriteMode.REPLACE and not new:
                self._refuse_a_lost_key(cursor, table, key, positions, rows)
            self._commit(connection)
        except ConfigurationError:
            self._rollback(connection)
            raise
        except Exception as error:
            self._rollback(connection)
            raise ConfigurationError(
                f"Writing to {table} failed: {error}",
                context={"table": table, "mode": mode.value},
                cause=error,
            ) from error
        return written

    def _refuse_a_changed_value(
        self,
        connection: Any,
        table: str,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
        key: Sequence[str],
    ) -> None:
        """Refuse a value that the type of its column changes: 10.5 or "007" for a column of
        whole numbers, which would keep 10 and 7, 3 for one of booleans, or 2**53 + 1 for
        one of fractions."""
        found: dict[tuple[_Holds, str], tuple[Any, Any]] = {}
        names = [self.dialect.same_name(column) for column in columns]
        kinds = self._kinds()
        for row in rows:
            for position, value in enumerate(row):
                if not _may_be_a_number(value):
                    continue
                for holds in kinds:
                    if (holds, names[position]) not in found and self._changes(
                        value, holds, is_key=columns[position] in key
                    ):
                        found[holds, names[position]] = (row[0], value)
        if not found:
            return
        for name, column_holds in self._narrow_columns(connection, table):
            changed = found.get((column_holds, self.dialect.same_name(name)))
            if not changed:
                continue
            what = "numbers with places after the point"
            why = "would keep as another value"
            if isinstance(changed[1], str):
                cure = "Give the column a text type"
                if column_holds == _WHOLE:
                    what = "whole numbers"
                    cure += ", or write the field in the form of its key"
            elif column_holds == _TRUTH:
                what, why = "true or false", "would keep as true"
                cure = "Give the column a number type"
            elif column_holds == _WHOLE:
                what = "whole numbers"
                cure, why = "Give the column a type with places after the point", "would round"
            else:
                cure = "Give the column a type of whole numbers, or a text type"
            raise ConfigurationError(
                f"Column {name} of {table} holds {what}, and the row {columns[0]}={changed[0]} "
                f"gives {changed[1]!r}, which the database {why}. {cure}",
                context={"table": table, "column": name},
            )

    def _kinds(self) -> list[_Holds]:
        """What the narrow columns of this database can hold."""
        whole = [_WHOLE] if self.whole_types or self.decimal_types else []
        truth = [_TRUTH] if self.boolean_types else []
        decimals = [_DECIMAL] if self.decimal_types else []
        return [*whole, *truth, *decimals, *dict.fromkeys(self.float_types.values())]

    def _changes(self, value: Any, holds: _Holds, *, is_key: bool) -> bool:
        if holds == _TRUTH:
            return isinstance(value, int | float) and value not in (0, 1)
        if holds == _WHOLE:
            return _changed_as_whole(value, is_key=is_key, fractions=self.keeps_fractions)
        if _changed_as_whole(value, is_key=False, fractions=True):
            return True
        return isinstance(holds, int) and _more_bits(value, holds)

    def _narrow_columns(self, connection: Any, table: str) -> Iterator[tuple[str, _Holds]]:
        """Each column of *table* that takes no other value than a number, and what it holds."""
        cursor = self._cursor(connection)
        try:
            probe = f"SELECT * FROM {self.dialect.identifier(table)} WHERE 1 = 0"  # nosec B608
            cursor.execute(probe)
            held = list(cursor.description)
        finally:
            _close_quietly(cursor)
            self._rollback(connection)
        for column in held:
            kind, _, size = str(column[1]).lower().partition("(")
            size, _, rest = size.partition(")")
            # A list of decimals, `decimal(10,2)[]`, is no decimal.
            kind += rest
            holds: _Holds | None = self.float_types.get(kind)
            if kind in self.decimal_types:
                # DuckDB gives the scale of a decimal in the name of its type only.
                scale = int(size.split(",")[1]) if "," in size else column[5]
                holds = _WHOLE if scale == 0 else _DECIMAL
            elif kind in self.whole_types:
                holds = _WHOLE
            elif kind in self.boolean_types:
                holds = _TRUTH
            if holds is not None:
                yield self._column_name(column[0]), holds

    def _add_missing_columns(
        self,
        cursor: Any,
        table: str,
        columns: Sequence[str],
        held: Sequence[str],
        types: Mapping[str, ColumnType],
    ) -> None:
        """Add each column the rows hold and *table* lacks, as a column that may be null.

        An action's optional field is in no row until an answer carries it, so the
        table made by the first write can lack a column a later write needs.
        """
        dialect = self.dialect
        have = {dialect.same_name(name) for name in held}
        for name in columns:
            if dialect.same_name(name) in have:
                continue
            statement = dialect.add_column.format(
                table=dialect.identifier(table), column=dialect.column(name, types.get(name))
            )
            cursor.execute(statement)
            logger.info("Added column %s to %s", name, table)

    def _refuse_a_lost_key(
        self,
        cursor: Any,
        table: str,
        key: Sequence[str],
        positions: Sequence[int],
        rows: Sequence[Sequence[Any]],
    ) -> None:
        """Refuse a key that its column keeps as another text (7 as 7.0): no later write would
        find the row, and each would add it again. One row of each kind of key is looked up."""
        kinds: dict[tuple[bool, ...], list[str]] = {}
        for row in rows:
            values = [row[position] for position in positions]
            kind = tuple(_may_be_a_number(value) for value in values)
            if kind not in kinds:
                kinds[kind] = [key_text(value) for value in values]
        dialect = self.dialect
        match = " AND ".join(
            f"{dialect.as_text(column)} = {marker}"
            for column, marker in zip(key, dialect.markers(len(key)), strict=True)
        )
        query = f"SELECT 1 FROM {dialect.identifier(table)} WHERE {match}"  # nosec B608
        for texts in kinds.values():
            cursor.execute(query, dialect.bound(texts))
            if not cursor.fetchall():
                raise ConfigurationError(
                    f"{table} does not keep the key ({', '.join(key)}) of a row as it is "
                    f"written: {', '.join(texts)} reads back as another text, so each write "
                    "would add the row again. Give the key columns a text type, or one of "
                    "whole numbers",
                    context={"table": table, "key": list(key)},
                )

    def _delete_keyed(
        self,
        cursor: Any,
        table: str,
        key: Sequence[str],
        positions: Sequence[int],
        batch: list[Sequence[Any]],
    ) -> None:
        """Delete the rows sharing a key with *batch*, keys compared as text.

        Compared as text, a key matches whatever type its column holds: an id an
        earlier write stored as text, or a column made by hand, still matches.
        """
        keys = [[key_text(row[position]) for position in positions] for row in batch]
        dialect = self.dialect
        names = [dialect.as_text(column) for column in key]
        for chunk in _statement_chunks(keys, len(key), dialect.max_params):
            markers = iter(dialect.markers(len(chunk) * len(key)))
            if len(key) == 1:
                match = f"{names[0]} IN ({', '.join(next(markers) for _ in chunk)})"
            else:
                match = " OR ".join(
                    "(" + " AND ".join(f"{name} = {next(markers)}" for name in names) + ")"
                    for _ in chunk
                )
            statement = f"DELETE FROM {dialect.identifier(table)} WHERE {match}"  # nosec B608
            cursor.execute(
                statement, dialect.bound([value for values in chunk for value in values])
            )

    def _not_held(
        self,
        table: str,
        rows: list[Sequence[Any]],
        positions: Sequence[int],
        key: Sequence[str],
    ) -> list[Sequence[Any]]:
        """The rows whose key neither *table* nor an earlier row of *rows* holds."""
        seen = self.held_keys(table, key)
        kept: list[Sequence[Any]] = []
        for row in rows:
            row_key = tuple(key_text(row[position]) for position in positions)
            if row_key not in seen:
                seen.add(row_key)
                kept.append(row)
        return kept

    def held_keys(self, table: str, key: Sequence[str]) -> set[tuple[str | None, ...]]:
        """The *key* values *table* holds, as text.

        None are held when there is no such table, or it lacks a key column, which
        the write then adds.
        """
        held = self._held_columns(self._open(), table)
        if held is None:
            return set()
        have = {self.dialect.same_name(name) for name in held}
        if any(self.dialect.same_name(column) not in have for column in key):
            return set()
        names = ", ".join(self.dialect.as_text(column) for column in key)
        query = f"SELECT {names} FROM {self.dialect.identifier(table)}"  # nosec B608
        try:
            return set(self._read_tuples(query))
        except Exception as error:
            raise ConfigurationError(
                f"Cannot read the keys {table} holds: {error}",
                context={"table": table, "key": list(key)},
                cause=error,
            ) from error

    def _read_tuples(self, query: str) -> Iterator[tuple[Any, ...]]:
        """Read *query* as tuples, without the duplicate-name check: casts may share a name."""
        connection = self._open()
        cursor = None
        try:
            cursor = self._cursor(connection)
            cursor.execute(query)
            while batch := cursor.fetchmany(_READ_BATCH):
                for values in batch:
                    yield tuple(values)
        finally:
            _close_quietly(cursor)
            self._rollback(connection)

    def _held_columns(self, connection: Any, table: str) -> list[str] | None:
        """The columns *table* has, or None when the database has no such table."""
        probe = f"SELECT * FROM {self.dialect.identifier(table)} WHERE 1 = 0"  # nosec B608
        try:
            cursor = self._cursor(connection)
            cursor.execute(probe)
            names = [column[0] for column in cursor.description]
            cursor.close()
            return names
        except Exception as error:
            if not self._is_missing_table(error):
                raise ConfigurationError(
                    f"Cannot read table {table}: {error}", context={"table": table}, cause=error
                ) from error
            logger.debug("Taking %s as absent: %s", table, error)
            return None
        finally:
            self._rollback(connection)

    def _is_missing_table(self, error: Exception) -> bool:
        """Whether *error* says the table does not exist, and nothing worse."""
        message = str(error).lower()
        if any(words in message for words in _NOT_A_MISSING_TABLE):
            return False
        if _ABSENT_OR_NOT_AUTHORIZED in message:
            logger.warning(
                "The database says the table does not exist or the role may not read it; "
                "taking it as absent and creating it. If it exists, grant the role SELECT "
                "and INSERT on it: %s",
                error,
            )
        return any(words in message for words in _MISSING_TABLE)

    @staticmethod
    def _rollback(connection: Any) -> None:
        try:
            connection.rollback()
        except Exception as error:
            logger.debug("Nothing to roll back: %s", error)

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None


def _close_quietly(cursor: Any) -> None:
    if cursor is None:
        return
    try:
        cursor.close()
    except Exception as error:
        logger.debug("Could not close a cursor: %s", error)


def refuse_unmatchable_keys(
    table: str, key: Sequence[str], positions: Sequence[int], rows: Sequence[Sequence[Any]]
) -> None:
    """Refuse a row whose key cannot be matched against the table, before any statement is sent.

    A key is matched as text. A database casts a stored boolean or fraction to text
    its own way (``1`` for true or 1.0), which never equals ``true`` or ``1.0``, so
    such a key would add the row again on every write.
    """
    for row in rows:
        for column, position in zip(key, positions, strict=True):
            value = row[position]
            if value is None:
                raise ConfigurationError(
                    f"A row written to {table} has no value for its key ({', '.join(key)}); "
                    "it cannot be told from another row",
                    context={"table": table, "key": list(key)},
                )
            if isinstance(value, bool | float):
                raise ConfigurationError(
                    f"The key column {column} of {table} holds {value!r}; a key must be "
                    "an id or text, since a boolean or a fraction does not read back as "
                    "the same text and the row would be written again on every write",
                    context={"table": table, "key": list(key), "column": column},
                )


def key_text(value: Any) -> str:
    """*value* as text, the way a database casts a stored key to text."""
    safe = json_safe(value)
    return safe if isinstance(safe, str) else json.dumps(safe)


def _may_be_a_number(value: Any) -> bool:
    if isinstance(value, str):
        return re.match(r"\s*[+-]?\.?[0-9]", value) is not None
    return isinstance(value, int | float)


def _more_bits(value: Any, bits: int) -> bool:
    """Whether *value* is a whole number that a fraction of *bits* bits reads back as another."""
    if isinstance(value, str):
        try:
            number = decimal.Decimal(value.replace("_", "?"))
        except decimal.InvalidOperation:
            return False
        value = int(number) if number.is_finite() and number == number.to_integral_value() else 0
    if isinstance(value, float) and not value.is_integer():
        return False
    whole = abs(int(value))
    return whole > 0 and (whole // (whole & -whole)).bit_length() > bits


def _changed_as_whole(value: Any, *, is_key: bool, fractions: bool) -> bool:
    """Whether a column of whole numbers would read *value* back as another one. With
    *fractions* it keeps one, as a number or as a text."""
    if isinstance(value, float):
        return not fractions and not value.is_integer()
    if not isinstance(value, str):
        return False
    try:
        number = decimal.Decimal(value.replace("_", "?"))
    except decimal.InvalidOperation:
        return False  # No number, so the column refuses it or keeps the text.
    if not number.is_finite():
        return False
    if is_key:
        # A key is found by its text, so another text of a number adds its row each time.
        fraction = r"(\.[0-9]*[1-9])?" if fractions else ""
        return re.fullmatch(rf"-?(0|[1-9][0-9]*){fraction}", value) is None
    # A code such as 007 or 1E3 is no number to its reader; 7.00 is one.
    code = re.match(r"\s*[+-]?(0[0-9]|.*[eE])", value) is not None
    return code or not (fractions or number == number.to_integral_value())


def _statement_chunks(
    rows: Sequence[Sequence[Any]], width: int, max_params: int
) -> Iterator[Sequence[Sequence[Any]]]:
    """*rows* in runs short enough that one statement binds at most *max_params* values."""
    size = max(1, max_params // max(1, width))
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def _batches(rows: Iterable[Sequence[Any]], size: int) -> Iterator[list[Sequence[Any]]]:
    batch: list[Sequence[Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch
