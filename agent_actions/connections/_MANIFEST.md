# Connections Manifest

## Overview

Named database connections a workflow reads its input rows from and writes its
results to. The store stays the system of record: a query is read once into
staging documents before the first action, and a table is written from the
store after the last.

## Modules

| Name | Type | Description | Signals |
|------|------|-------------|---------|
| `__init__.py` | Module | `open_connection(..., read_only=True)` marks the connector read-only before it connects. `CONNECTORS` registry (type name to `module:Class`, imported when a project names the type), `connection_settings(name, project_root)`, which reads one entry of the project's `connections:` block, and `open_connection(name, project_root)`. | `config.path_config`, `errors` |
| `base.py` | Module | `Connector` contract (`from_settings`, `check`, `read`, `write`, `close`), `WriteMode` (`append`, `replace`, `merge`), `ColumnType` (the type a created column is given), `quoted_identifier` (a table or column name is validated, then quoted) and `json_safe` (a database value's one JSON form, so a row read twice has one identity; NaN and Infinity become null, which JSON can hold). | `errors` |
| `settings.py` | Module | `read_settings` validates one connection's settings against its model, reads each `${NAME}` value from the environment, refuses a secret written in the project file, and registers a secret's value with the log redaction. `settings_as_resolved` gives a connection's settings with each non-credential `${NAME}` read in, which names a snapshot. A setting is a secret when its settings model marks it (`Field(json_schema_extra=CREDENTIAL)`) or its name holds `password`, `pwd`, `token`, `secret` or `passphrase`. | `pydantic`, `logging.filters`, `errors` |
| `dbapi.py` | Module | `DbApiConnector`: `read` and `write` over any PEP 249 driver, and `Dialect` (parameter style, identifier quote, `fold_upper` for a database that folds unquoted names, column type names). `read` refuses a statement with no result set and a result naming a column twice, and closes its cursor on every path. `write` refuses on a read-only connection, checks the key names and refuses a null, boolean or fractional key before any statement (`refuse_unmatchable_keys`, which the export also runs before its shared-key check: the database casts those to other text, so the row would be added again), adds a column the rows hold and the table lacks (`Dialect.add_column`; names matched by `Dialect.same_name`, case-insensitive except Postgres), and compares keys as text (`CAST(... AS Dialect.text_cast)` against `key_text`) in a merge's delete and an append's `held_keys`, dropping a key repeated within the write. A probe error counts as a missing table only when the driver says so (`_MISSING_TABLE`); any other is raised. `held_keys` holds no keys for a table that lacks a key column (the write adds it) and refuses an unreadable one as a `ConfigurationError`. `_refuse_a_changed_value` refuses a fraction, and a text that reads back as another one (`007`; in a key each text that is not the number's own), for a column whose driver type is in `whole_types` (or in `decimal_types` with scale 0), a number other than 0 and 1 for one in `boolean_types`, and for one in `float_types` (its bits) or `decimal_types` a code (`007`, `1e3`) and a whole number of more bits: the database changes them and says nothing. After a `merge` or an `append` with a key, `_refuse_a_lost_key` looks up one written row of each kind of key and refuses the write when the column keeps its key as another text (7 as 7.0). BigQuery and Databricks have no transaction, so there the rows of such a write stay. `_narrow_columns` tells these columns (SQLite reads the declared types; it keeps a fraction, `keeps_fractions`). `write_batch` is the rows one `_insert` gets (None: all of them), and `check_driver` imports the connector's `driver` module before a connection opens. Rows are inserted many to a statement and a merge deletes a batch's keys in one statement (`IN`, or `OR` of `AND`s for a key of several columns), each statement binding at most `Dialect.max_params` values. An `append` given a key adds only rows whose key `held_keys` does not find. A database's connector adds how to connect and the hooks it needs (`_begin`, `_commit`, `_cursor`, `_read_cursor`, `_insert`, `_column_name`). A write probes the table with a zero-row select, creates it when absent (`_is_missing_table`: a probe error naming a schema or database, or a right the role lacks, is refused instead; Postgres, MySQL and DuckDB report a table in a missing schema or database as a missing table, so that write fails at CREATE TABLE with the database's own message; Snowflake's 'does not exist or not authorized' is taken as absent with a warning to grant the role SELECT and INSERT), then deletes and inserts in one transaction where the database has them. | `connections.base`, `errors` |
| `sqlite.py` | Module | `SqliteConnector`, on the standard library; an untyped column is declared with no type; read-only opens the file with `mode=ro`. | `sqlite3` |
| `duckdb.py` | Module | `DuckdbConnector`; statements run on the connection itself, since a DuckDB cursor is another connection outside its transaction. | `duckdb` |
| `postgres.py` | Module | `PostgresConnector` through psycopg; a query is read through a server-side cursor; connects with `client_encoding=utf8` (a SQL_ASCII database otherwise returns bytes) and, read-only, with `default_transaction_read_only`; quoted names are case-sensitive. | `psycopg` |
| `mysql.py` | Module | `MysqlConnector` through PyMySQL; a query is read unbuffered; text columns are `LONGTEXT`; read-only sets a read-only session. | `pymysql` |
| `redshift.py` | Module | `RedshiftConnector` through `redshift_connector`, with password or IAM sign-in. | `redshift_connector` |
| `snowflake.py` | Module | `SnowflakeConnector`; names are quoted upper-cased (`fold_upper`), so a reserved word is still a name, and an upper-case result column is read back in lower case. A relative `private_key_file` is joined to the project root. | `snowflake.connector` |
| `bigquery.py` | Module | `BigqueryConnector`; a write's rows are added by one load job into the full table id (`write_batch = None`), and a merge deletes up to 10000 keys a statement. | `google.cloud.bigquery` |
| `databricks.py` | Module | `DatabricksConnector`; named parameters, and nothing to commit. | `databricks.sql` |
| `export.py` | Module | `output_table` turns an action's stored records into columns and rows (identity, carried source fields, the action's own fields, less the verdict of a FILE tool; nested values as JSON text; a record the action did not answer makes no row; a carried field no answered record's source holds is refused). `column_types` gives each column the type its values share. `write_output` / `write_outputs` write the outputs a workflow declares, refusing one that names an action the workflow does not run, and an `only_action` no output names; an output with no answered rows writes nothing before its key is checked (a replace empties its table when the action holds no records or only records its guard filtered or `on_empty: skip` passed on; it reads the records with `read_target_for_rewrite`, since `read_target` resets a guard-skipped record to active; when none was answered and one failed, it is left as it was, reported as None, printed by `written_line` as kept, and not logged as rows written); a merge or an append refuses two different rows sharing a key, keys compared as text as the write compares them (`dbapi.key_text`), and writes a repeated row once. Field names that differ only in case are refused. `check_outputs` also refuses a connection whose driver is not installed, a table, key or carry name that is not a plain name, and two outputs writing one table on one connection; `write_outputs` names a table two connections share by its connection. | `storage.backend`, `record.state`, `config.schema` |

## Project Surface

| Symbol | File | Interaction | Config Key |
|--------|------|-------------|------------|
| `open_connection()` | `agent_actions.yml` | Reads | `connections` |
| `write_outputs()` | `agent_config/{workflow}.yml` | Reads | `outputs` |
| `write_outputs()` | `agent_io/store/` | Reads | — |

## Dependencies

| Package | Direction | Why |
|---------|-----------|-----|
| `config` | outbound | Project config holds the `connections:` block; `OutputConfig` models an `outputs:` entry |
| `storage` | outbound | An export reads an action's records from the store |
| `record` | outbound | The record states that make no output row |
| `input` | inbound | A `database` data source snapshots a query through a connector |
| `workflow` | inbound | A run's workflow load refuses outputs that cannot be written (`check_outputs`) before it clears anything |
| `cli` | inbound | `agac run` writes declared outputs once a run finishes; `agac export` repeats it |

## Notes

- A new type is one more `CONNECTORS` entry, a `DbApiConnector` subclass and an extra in
  `pyproject.toml` named as the type; its driver is imported only when a connection opens.
- `sqlite`, `duckdb`, `postgres` and `mysql` are held to one contract against a real database
  (`tests/integration/test_every_connection_type_reads_and_writes_alike.py`); the types that
  need an account are tested against a stand-in driver.
