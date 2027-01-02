"""Atomic file writes — temp file, fsync, rename.

Prevents crash-corrupted state files by ensuring the target path
is either the old content or the new content, never a partial write.
"""

import json
import logging
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any

from agent_actions.utils import deep_json

logger = logging.getLogger(__name__)

# A temporary file this old belongs to a process that died: a write takes much less.
LEFT_OVER_SECONDS = 600
# Windows refuses to replace a file while another process, such as the docs server, reads it.
_REPLACE_ATTEMPTS = 20


def _take_the_place(written: Path, target: Path) -> None:
    for attempt in range(1, _REPLACE_ATTEMPTS + 1):
        try:
            written.replace(target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS:
                raise
            time.sleep(0.1)


@contextmanager
def atomic_file(
    path: Path, mode: str = "w", *, newline: str | None = None, fsync: bool = True
) -> Iterator[IO[Any]]:
    """A file to write, which takes the place of *path* when the block ends without an error.

    What *path* is keeps its permissions, and a link stays a link. A pipe or a device is
    written directly; /dev/shm holds usual files.
    """
    encoding = None if "b" in mode else "utf-8"
    device = str(path).startswith("/dev/") and not str(path).startswith("/dev/shm/")  # nosec B108
    if device or (path.exists() and not path.is_file()):
        with open(path, mode, encoding=encoding, newline=newline) as file:
            yield file
        return
    target = path.resolve()
    written = target.with_name(f"{target.stem}_{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(written, mode.replace("w", "x"), encoding=encoding, newline=newline) as file:
            yield file
            if fsync:
                file.flush()
                os.fsync(file.fileno())
        if target.exists():
            shutil.copymode(target, written)
        _take_the_place(written, target)
    except BaseException:
        written.unlink(missing_ok=True)
        raise


def atomic_text_write(path: Path, text: str, *, fsync: bool = True) -> None:
    with atomic_file(path, fsync=fsync) as file:
        file.write(text)


def remove_left_over_writes(target: Path) -> None:
    """Remove the temporary files that writes of *target* left when their process died."""
    for path in target.parent.glob(f"{target.stem}_????????.tmp"):
        try:
            if path.is_file() and time.time() - path.stat().st_mtime > LEFT_OVER_SECONDS:
                path.unlink()
        except OSError as error:
            logger.debug("Could not remove the left-over file %s: %s", path, error)


def atomic_json_write(
    path: Path,
    data: Any,
    *,
    fsync: bool = True,
    **json_kwargs: Any,
) -> None:
    """Write JSON data to *path* atomically.

    Writes to a temporary file in the same directory, optionally fsyncs
    to disk, then renames to the target. If anything fails, the temp file
    is cleaned up and the original file (if any) is left untouched.

    Args:
        path: Target file path (must be a concrete path, not a string).
        data: JSON-serializable data.
        fsync: Whether to fsync before rename (default True). Disable only
               for non-critical data where speed matters more than durability.
        **json_kwargs: Forwarded to ``json.dump`` (e.g. ``indent=2``,
                       ``ensure_ascii=False``); data nested too deep for it is
                       written by ``deep_json.dumps``, which takes ``indent``,
                       ``ensure_ascii``, ``sort_keys`` and ``default``.

    Raises:
        OSError: If the write or rename fails. The original exception is
                 chained via ``from``.
    """
    fd, tmp_path_str = tempfile.mkstemp(dir=path.parent, suffix=".tmp", prefix=path.stem + "_")
    tmp_path = Path(tmp_path_str)

    try:
        f = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise

    try:
        with f:
            try:
                json.dump(data, f, **json_kwargs)
            except RecursionError:
                f.seek(0)
                f.truncate()
                f.write(deep_json.dumps(data, **json_kwargs))
            if fsync:
                f.flush()
                os.fsync(f.fileno())

        _take_the_place(tmp_path, path)

    except Exception as e:
        tmp_path.unlink(missing_ok=True)
        raise OSError(f"Failed to write {path}: {e}") from e
