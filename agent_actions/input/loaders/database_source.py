"""A query's rows, kept as staging documents the first stage walks like any others."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import IO, Any

from agent_actions.connections import Connector, Row, json_safe
from agent_actions.errors import ConfigurationError

logger = logging.getLogger(__name__)

# One file keeps the query's order, and gives a File-granularity action every row.
DEFAULT_SNAPSHOT_FILES = 1
REMOTE_CACHE_DIR = "_remote_cache"

# The statements a source may be: anything else could change the data it reads.
_READING_STATEMENT = re.compile(r"^(select|with|values|table)\b", re.IGNORECASE)
_LEADING_NOISE = re.compile(r"^(\s+|--[^\n]*(\n|$)|/\*.*?\*/|\()+", re.DOTALL)
# What can hold a `;` that does not end a statement: a quoted text or name, a comment.
_QUOTED_OR_COMMENT = re.compile(
    r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`[^`]*`|--[^\n]*|/\*.*?\*/", re.DOTALL
)
# The same where a backslash escapes a quote. A query whose connection type is not known
# is read both ways.
_QUOTED_OR_COMMENT_ESCAPED = re.compile(
    r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"\\]|\\.|\"\")*\"|`[^`]*`|--[^\n]*|/\*.*?\*/",
    re.DOTALL,
)
_BACKSLASH_ESCAPES = frozenset({"mysql", "bigquery", "databricks"})
# A read starting with SELECT or WITH can still write, in six places only: a statement
# that changes data opening a parenthesis (WITH x AS (DELETE ...) SELECT) or after the
# last one of a WITH (WITH x AS (...) DELETE), INSERT OVERWRITE, SELECT ... INTO, a row
# lock (FOR UPDATE, FOR SHARE) and a sequence call (setval, nextval). A word such as DROP
# or GRANT can only start a statement, which the first-word and one-statement checks already
# refuse; matched anywhere, it would refuse a column named copy or merge.
# A statement keyword after "(" counts only in its statement's shape (DELETE FROM,
# UPDATE t SET, INSERT INTO), so COUNT(copy) or COALESCE(update, 0) still reads. A quoted
# name is blanked out before the match, so a table name is optional in the shape.
_NAME = r"(?:\s+[\w.\[\]]+)?"
# What stands between UPDATE and SET: [ONLY] table [AS] [alias].
_TARGET = r"(?:\s+[\w.\[\]]+){0,4}"
_WRITING_WORD = re.compile(
    r"\(\s*(?P<dml>insert\s+into|delete\s+from|merge\s+into|upsert\s+into"
    rf"|update{_TARGET}\s+set|copy{_NAME}\s*(?:\([^)]*\)\s*)?(?:from|to)"
    r"|call\s+[\w.]+\s*\(|exec(?:ute)?\s+[\w.]+)\b"
    # After the parenthesis that closes a WITH, the statement itself writes, in any shape: an
    # alias, a join, ONLY. Without a WITH it is the name of a column: COUNT(*) update.
    r"|\)\s*(?P<main>delete|update|insert|merge)\b"
    # Spark: it replaces the rows of a table, and has no INTO.
    r"|\b(?P<overwrite>insert\s+overwrite)\b"
    r"|\b(?P<into>into)\b"
    r"|\b(?P<lock>for\s+(?:no\s+key\s+update|key\s+share|update|share))\b"
    r"|\b(?P<sequence>setval|nextval)\s*\(",
    re.IGNORECASE,
)

# Start nodes run in threads and may share one source, whose rows they then share.
# _STATE_LOCK guards the refresh bookkeeping and the table of query locks, held only
# briefly. A read holds its query's lock, so one query is read once at a time while
# other queries read in parallel.
_STATE_LOCK = threading.Lock()
_QUERY_LOCKS: dict[str, threading.Lock] = {}
_refresh_requested = False
_refreshed: set[Path] = set()


def _query_lock(snapshot_dir: Path) -> threading.Lock:
    """The lock of the query *snapshot_dir* holds, shared by every action reading it."""
    with _STATE_LOCK:
        return _QUERY_LOCKS.setdefault(snapshot_dir.parent.name, threading.Lock())


def _is_current(snapshot_dir: Path) -> bool:
    """Whether *snapshot_dir* exists and no refresh still asks for it to be read."""
    with _STATE_LOCK:
        if not snapshot_dir.exists():
            return False
        return not (_refresh_requested and snapshot_dir not in _refreshed)


def _was_read_here(snapshot_dir: Path) -> bool:
    with _STATE_LOCK:
        return snapshot_dir in _refreshed


def _mark_read(snapshot_dir: Path) -> None:
    with _STATE_LOCK:
        _refreshed.add(snapshot_dir)


def snapshot_fingerprint(
    connection: str, query: str, settings: Mapping[str, Any], files: int = DEFAULT_SNAPSHOT_FILES
) -> str:
    """What names a snapshot: the same query through the same connection settings and files.

    *settings* are the connection's entry with its ``${NAME}`` values read in,
    except a credential, which is hashed as its reference, never as its value.
    """
    written = json.dumps(dict(settings), sort_keys=True, default=str)
    key = f"{connection}\n{query}\n{written}\n{files}"
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def snapshot_directory(agent_folder: Path, action: str, fingerprint: str) -> Path:
    """Where *action* keeps the snapshot named *fingerprint*."""
    return agent_folder / REMOTE_CACHE_DIR / "database" / action / fingerprint / "data"


def request_refresh() -> None:
    """Have each snapshot this process resolves next read its query again, once."""
    global _refresh_requested
    with _STATE_LOCK:
        _refresh_requested = True
        _refreshed.clear()


def forget_refresh_request() -> None:
    """Undo :func:`request_refresh`; for a process that runs more than one command."""
    global _refresh_requested
    with _STATE_LOCK:
        _refresh_requested = False
        _refreshed.clear()


def refuse_a_statement_that_writes(query: str, kind: str | None = None) -> None:
    """Refuse a source query that is not one read, before it can reach the database.

    It catches the common ways a query writes, not every one: a function that writes
    (a user-defined one, say) is not seen. Redshift, Snowflake, BigQuery and
    Databricks open no read-only session, so give those connections a role that
    can only read. *kind*, the connection's type, decides whether a backslash
    escapes a quote; without it the query is read both ways.
    """
    stripped = _LEADING_NOISE.sub("", query, count=1)
    patterns: tuple[re.Pattern[str], ...]
    if kind is None:
        patterns = (_QUOTED_OR_COMMENT, _QUOTED_OR_COMMENT_ESCAPED)
    elif kind in _BACKSLASH_ESCAPES:
        patterns = (_QUOTED_OR_COMMENT_ESCAPED,)
    else:
        patterns = (_QUOTED_OR_COMMENT,)
    bare = [pattern.sub(" ", query) for pattern in patterns]
    if any(";" in text.strip().rstrip(";") for text in bare):
        # Only the first statement is checked here, and BigQuery, Snowflake, Redshift
        # and Databricks open no read-only session, so a second one would run.
        raise ConfigurationError(
            "A database data source reads one statement, and its sql holds more than one "
            "(a ';' before the end). Remove the statements after the first",
            context={"sql": query},
        )
    if not _READING_STATEMENT.match(stripped):
        first = (stripped.split() or ["(nothing)"])[0]
        raise ConfigurationError(
            f"A database data source reads rows, so its sql must be a SELECT (or WITH ... "
            f"SELECT); it starts with {first!r}",
            context={"sql": query},
        )
    has_with = stripped[:4].lower() == "with"
    found_words = (match for text in bare for match in _WRITING_WORD.finditer(text))
    writing = next((match for match in found_words if has_with or not match["main"]), None)
    if writing:
        found = next(group for group in writing.groups() if group)
        # A statement shape is named by its keyword: DELETE, not DELETE FROM topics.
        word = (
            found.split()[0] if writing["dml"] or writing["main"] else " ".join(found.split())
        ).upper()
        raise ConfigurationError(
            f"A database data source's sql must be a SELECT that only reads; it holds "
            f"{word!r}, which can change data",
            context={"sql": query},
        )


def snapshot_needs_reading(snapshot_dir: Path) -> bool:
    """Whether *snapshot_dir* must be read: it does not exist, or a refresh asked for it."""
    return not _is_current(snapshot_dir)


def replaces_a_snapshot(snapshot_dir: Path) -> bool:
    """Whether reading *snapshot_dir* would remove a snapshot the action already has."""
    fingerprint_dir = snapshot_dir.parent
    if snapshot_dir.exists() or not fingerprint_dir.parent.is_dir():
        return False
    return any(
        sibling != fingerprint_dir and sibling.is_dir()
        for sibling in fingerprint_dir.parent.iterdir()
    )


def snapshot_query(
    connector: Connector, query: str, snapshot_dir: Path, files: int = DEFAULT_SNAPSHOT_FILES
) -> int:
    """Write the rows of *query* as *snapshot_dir*, spread over at most *files* files.

    With more than one file, a row's file is chosen by its content, not its place
    in the result: a record is answered again when the file holding it changes
    name, so a row added or removed must not move the rows after it.

    The rows are written beside *snapshot_dir* and swapped in only once the read
    has finished, so a read that fails, or a refresh that fails, leaves the
    snapshot that was there. Snapshots of the same action under other queries are
    removed, so going back to one of them reads it again. When another start action
    already holds this query's rows for the run, they are copied rather than read
    again, so both see the same rows.
    """
    refuse_a_statement_that_writes(query, getattr(connector, "kind", None))
    with _query_lock(snapshot_dir):
        if _is_current(snapshot_dir):
            return 0
        if _take_shared_snapshot(snapshot_dir):
            return 0
        partial = snapshot_dir.with_name(f"{snapshot_dir.name}.partial")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir(parents=True)
        save: Callable[[], None] | None = None
        try:
            total = _write_documents(connector, query, partial, files)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        _swap_in(partial, snapshot_dir)
        if save is not None:
            save()
        _mark_read(snapshot_dir)
        _remove_other_snapshots(snapshot_dir)
    logger.info("Read %d rows into %s", total, snapshot_dir)
    return total


def take_shared_snapshot(snapshot_dir: Path) -> bool:
    """Fill *snapshot_dir* from another start action's current snapshot of the same query."""
    with _query_lock(snapshot_dir):
        return _take_shared_snapshot(snapshot_dir)


def _take_shared_snapshot(snapshot_dir: Path) -> bool:
    shared = _same_snapshot_of_another_action(snapshot_dir)
    if shared is None:
        return False
    partial = snapshot_dir.with_name(f"{snapshot_dir.name}.partial")
    shutil.rmtree(partial, ignore_errors=True)
    try:
        _copy_snapshot(shared, partial)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    _swap_in(partial, snapshot_dir)
    _mark_read(snapshot_dir)
    _remove_other_snapshots(snapshot_dir)
    logger.info("Shared the snapshot %s with %s, without reading again", shared, snapshot_dir)
    return True


def _same_snapshot_of_another_action(snapshot_dir: Path) -> Path | None:
    """Another start action's snapshot of the same query, read in this process, or None.

    Start actions reading one query share its rows, so each sees the same input and
    the database is asked once. Called holding the query's lock.
    """
    fingerprint = snapshot_dir.parent.name
    actions_dir = snapshot_dir.parent.parent.parent
    if not actions_dir.is_dir():
        return None
    for action_dir in sorted(actions_dir.iterdir()):
        candidate = action_dir / fingerprint / snapshot_dir.name
        # Only rows read in this process: a snapshot an earlier run left can be any age,
        # and a new action would take it in place of reading the database.
        if candidate != snapshot_dir and candidate.is_dir() and _was_read_here(candidate):
            return candidate
    return None


def _copy_snapshot(source: Path, target: Path) -> None:
    """Copy *source* to *target*, linking each file where the filesystem allows."""

    def link_or_copy(src: str, dst: str) -> None:
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)

    shutil.copytree(source, target, copy_function=link_or_copy)


def _swap_in(partial: Path, snapshot_dir: Path) -> None:
    """Put *partial* in the place of *snapshot_dir*.

    The cursor is saved after this, never before: a process that dies in between leaves the
    new rows with the old cursor, which reads some of them again. The other way round, the
    next read would start above rows that no snapshot holds.
    """
    for stale in snapshot_dir.parent.glob(f"{snapshot_dir.name}.stale-*"):
        shutil.rmtree(stale, ignore_errors=True)
    if not snapshot_dir.exists():
        os.replace(partial, snapshot_dir)
        return
    stale = snapshot_dir.with_name(f"{snapshot_dir.name}.stale-{uuid.uuid4().hex[:8]}")
    os.replace(snapshot_dir, stale)
    os.replace(partial, snapshot_dir)
    shutil.rmtree(stale, ignore_errors=True)


def _remove_other_snapshots(snapshot_dir: Path) -> None:
    fingerprint_dir = snapshot_dir.parent
    for sibling in fingerprint_dir.parent.iterdir():
        if sibling != fingerprint_dir and sibling.is_dir():
            shutil.rmtree(sibling, ignore_errors=True)


def _write_documents(connector: Connector, query: str, directory: Path, files: int) -> int:
    """Stream the rows into JSON array documents, one open file a bucket."""
    documents: dict[int, IO[str]] = {}
    total = 0
    with ExitStack() as opened:
        for row in connector.read(query):
            record = {name: json_safe(value) for name, value in row.items()}
            bucket = _bucket(record, files)
            document = documents.get(bucket)
            if document is None:
                path = directory / f"part-{bucket:05d}.json"
                document = opened.enter_context(path.open("w", encoding="utf-8"))
                documents[bucket] = document
                document.write("[")
            else:
                document.write(",\n")
            document.write(json.dumps(record, ensure_ascii=False))
            total += 1
        for document in documents.values():
            document.write("]\n")
    return total


def _bucket(record: Row, files: int) -> int:
    """The file a record goes to, the same whatever order its columns came in."""
    if files == 1:
        return 0
    text = json.dumps(record, ensure_ascii=False, sort_keys=True)
    return int(hashlib.sha256(text.encode()).hexdigest(), 16) % files
