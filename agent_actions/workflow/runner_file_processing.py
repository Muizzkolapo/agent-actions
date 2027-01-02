"""File walking, merging, and storage backend processing for ActionRunner.

Extracted from runner.py to keep both modules under ~500 LOC.
Functions that need instance method dispatch take a ``runner`` parameter
and call ``runner._process_single_file(params)`` so that monkey-patching
in tests (e.g. test_runner_merge.py) continues to work.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import sqlite3
import stat as stat_module
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_actions.errors import (
    ConfigurationError,
    every_record_failed,
    is_action_fatal,
    raised_by_exhaustion_policy,
    raised_by_terminal_failure,
)
from agent_actions.errors.processing import SerializationError
from agent_actions.llm.providers.tools.builtin import builtin_tool
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.processing.repair_lineage import actions_below
from agent_actions.record.elsewhere import gathers, sends_elsewhere
from agent_actions.record.reasons import SENT_ELSEWHERE
from agent_actions.storage.backend import (
    DISPOSITION_DEFERRED,
    DISPOSITION_FILTERED,
    DISPOSITION_SUCCESS,
    NODE_LEVEL_RECORD_ID,
)
from agent_actions.utils.atomic_write import atomic_json_write
from agent_actions.utils.file_handler import walk_files
from agent_actions.utils.limits import forget_slice_observation, resolve_file_limit
from agent_actions.utils.safe_format import safe_format_error
from agent_actions.workflow.merge import merge_fan_in, merge_json_files, split_from

if TYPE_CHECKING:
    from agent_actions.llm.batch.core.batch_models import BatchJobEntry
    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
    from agent_actions.workflow.runner import (
        ActionRunner,
        FileProcessParams,
        SingleFileProcessParams,
    )

logger = logging.getLogger(__name__)


class NoInputFilesError(RuntimeError):
    """A full walk found no input file, so the action has nothing to answer from.

    Raised rather than returned so the executor skips the action and deletes what
    it stored before: a run that walks no file rewrites none of it.
    """

    def __init__(self, action_name: str, upstream_data_dirs: list[str]) -> None:
        self.action_name = action_name
        self.upstream_data_dirs = upstream_data_dirs
        super().__init__(f"'{action_name}' found no input file in {upstream_data_dirs}")


@dataclass
class CollectedErrors:
    """Per-file failures for one collector pass."""

    messages: list[str] = field(default_factory=list)
    halt: Exception | None = None
    halt_message: str | None = None
    fatal: Exception | None = None
    fatal_message: str | None = None
    # Outside the cap too: one file lost partway among many failed whole decides it.
    left_input_unreached: bool = False

    def record(self, relative_path: object, exc: Exception) -> None:
        if len(self.messages) < _MAX_TRACKED_ERRORS:
            self.messages.append(f"{relative_path}: {safe_format_error(exc)}")
        if not every_record_failed(exc):
            self.left_input_unreached = True
        # Deliberately outside the cap: the halt may be the fiftieth failure,
        # and it is the one signal the next run cannot reconstruct.
        if raised_by_exhaustion_policy(exc):
            if self.halt is None:
                self.halt = exc
                self.halt_message = f"{relative_path}: {safe_format_error(exc)}"
        elif self.fatal is None and is_action_fatal(exc):
            self.fatal = exc
            self.fatal_message = f"{relative_path}: {safe_format_error(exc)}"

    def merge(self, other: CollectedErrors) -> None:
        self.messages.extend(other.messages)
        self.left_input_unreached = self.left_input_unreached or other.left_input_unreached
        if self.halt is None:
            self.halt, self.halt_message = other.halt, other.halt_message
        if self.fatal is None:
            self.fatal, self.fatal_message = other.fatal, other.fatal_message

    @property
    def action_fatal(self) -> Exception | None:
        """The error the pass must raise, halt first: it carries the policy tag."""
        return self.halt or self.fatal

    @property
    def action_fatal_message(self) -> str | None:
        return self.halt_message if self.halt is not None else self.fatal_message


@dataclass
class Reached:
    """The input files a walk reached, by their path below its root.

    A file whose processing failed was reached. ``complete`` is False once the walk
    cannot say which inputs it missed: it lost an entry, or a file limit stopped it
    with files left.
    """

    paths: set[str] = field(default_factory=set)
    complete: bool = True


# ---------------------------------------------------------------------------
# Pure helpers (no runner param)
# ---------------------------------------------------------------------------


def is_target_directory(path: str) -> bool:
    """Whether *path* is an action's output, ``.../target/<action>``.

    Judged by its own components: a substring test on the whole path let the
    directories a project sits under, such as ``staging-env/``, decide it.
    """
    return Path(path).parent.name == "target"


_MAX_TRACKED_ERRORS = 10  # Cap to avoid unbounded memory on mass failure
_ERROR_SAMPLE_SIZE = 3


def _format_error_sample(messages: list[str]) -> str:
    """Join the first few per-file errors for display."""
    return "; ".join(messages[:_ERROR_SAMPLE_SIZE])


def _lose_file(runner: Any, action_name: str) -> None:
    """Take the action's record count out of service: a file went uncounted.

    The failure is not fatal to the action — the walk records it and carries on
    — so the run completes holding fewer records than its input offered. A count
    missing them would let a later limit read as one that could not have bitten,
    and the action would be skipped rather than re-run. Said for any per-file
    failure, including one raised after that file was sliced: over-reporting
    costs a re-run, and under-reporting costs the records.
    """
    forget_slice_observation(getattr(runner, "storage_backend", None), action_name)


def _failed_beside_stored_answers(runner: Any, action_name: str, error: Exception) -> bool:
    """Whether *error* is a file's breaker tripping while the action holds answers.

    A retry narrowed to the files holding its records sends only those, and when
    they fail again the file has nothing succeeded in it. The action still holds
    the records it did not send, so the failures are left on their dispositions, where
    the action's outcome is read from. An answer to a record that no file holds now is
    none of those.
    """
    backend = getattr(runner, "storage_backend", None)
    if backend is None or not raised_by_terminal_failure(error):
        return False
    if is_action_fatal(error) or raised_by_exhaustion_policy(error):
        return False
    answered = {
        row["record_id"]
        for row in backend.get_disposition(
            action_name, disposition=DISPOSITION_SUCCESS, snapshots=False
        )
    }
    staged = backend.records_staged_this_run(action_name)
    if staged is None or getattr(runner, "retried_records", None):
        return bool(answered)
    return not answered.isdisjoint(staged)


def _settle_failed_files(
    runner: Any,
    action_name: str,
    late: list[tuple[Path | str, Exception]],
    errors: CollectedErrors,
) -> int:
    """Decide the files whose every record failed, once each staged record is known; returns
    how many of them stand beside stored answers.

    Decided as the walk met them, a file named before the files that hold the answers was
    lost, and the same file named after them was not.
    """
    beside = 0
    for relative_path, error in late:
        if _failed_beside_stored_answers(runner, action_name, error):
            beside += 1
            logger.warning(
                "Every record of %s that was sent failed, and the action holds answers "
                "for the rest: %s",
                relative_path,
                error,
            )
        else:
            _record_lost_file(runner, action_name, relative_path, error, errors)
    return beside


def _record_lost_file(
    runner: Any,
    action_name: str,
    relative_path: Path | str,
    error: Exception,
    errors: CollectedErrors,
) -> None:
    errors.record(relative_path, error)
    _lose_file(runner, action_name)
    logger.warning("Failed to process file %s: %s", relative_path, error, exc_info=error)


def _is_regular_file(item: Path) -> bool:
    """Whether *item* is a regular file, raising when the filesystem will not say.

    ``Path.is_file()`` cannot be used for this: it answers ``False`` for the errnos
    in ``pathlib``'s ``_IGNORED_ERRNOS`` — ``ENOENT``, ``ENOTDIR``, ``EBADF``,
    ``ELOOP`` — which a walk reads as a deliberate "not a file" and drops silently.
    It re-raises the rest, so ``EACCES`` already escaped; catching ``OSError`` here
    is deliberately wider than the silent set, so that a permission failure becomes
    the same named, counted loss rather than an error from the middle of a walk.
    """
    return stat_module.S_ISREG(item.stat().st_mode)


def _walk_label(directory: Path, root: Path) -> Path:
    """How *directory* is named in an error about the walk of *root*.

    The root itself is named rather than rendered as ``.``: the views that show
    these messages truncate at 60-80 characters, so the short end carries it.
    """
    if directory == root:
        return Path(root.name)
    try:
        return directory.relative_to(root)
    except ValueError:
        return directory


def _walk_files(root: Path, unreadable: list[tuple[Path, OSError]]) -> list[Path]:
    """Every file under *root*, collecting the directories it could not open.

    Not ``rglob``: it drops such a directory's whole subtree and raises nothing,
    handing back the directory entry alone — which the question above answers
    correctly as "not a regular file", so no loss is ever declared. A ``batch``
    directory below *root* is left out, its files being skipped whether or not it
    opens.
    """

    def _note(exc: OSError) -> None:
        failed = Path(exc.filename) if exc.filename else root
        if "batch" not in failed.relative_to(root).parts:
            unreadable.append((failed, exc))

    return walk_files(root, _note)


# One staged file: [size, mtime_ns, "sha256:<hex>"]; [-1, -1] when unreadable. A
# fingerprint stored before content digests holds [size, mtime_ns] alone.
StagedInput = dict[str, list[int | str]]


@functools.lru_cache(maxsize=4096)
def _content_digest(path: str, size: int, mtime_ns: int, ctime_ns: int, inode: int) -> str:
    """The sha256 of a staged file, cached while the file stays the same one, untouched:
    a write changes its ctime, which no one can set back."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def staged_input_fingerprint(
    directories: list[Path], file_type_filter: set[str] | None
) -> StagedInput:
    """Size, mtime and content digest of every file a first stage would read, by path.

    Selected by the same rules the walk applies, so a file the walk skips cannot
    read as new input. The digest decides: the same files copied to another machine,
    with new times, are the same input.
    """

    def _note(exc: OSError) -> None:
        logger.debug("Could not list a directory while fingerprinting staged input: %s", exc)

    fingerprint: StagedInput = {}
    for directory in directories:
        if not directory.is_dir():
            continue
        for item in walk_files(directory, _note):
            key = f"{directory.name}/{item.relative_to(directory).as_posix()}"
            try:
                if should_skip_item(item, directory, set(), file_type_filter):
                    continue
                info = item.stat()
                digest = _content_digest(
                    str(item), info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino
                )
            except OSError:
                # Unreadable now: it differs from any readable state, so it still counts.
                fingerprint[key] = [-1, -1]
                continue
            fingerprint[key] = [info.st_size, info.st_mtime_ns, digest]
    return dict(sorted(fingerprint.items()))


def same_staged_file(stored: list[int | str], current: list[int | str]) -> bool:
    """Whether a staged file is unchanged: by size and digest when both hold a digest,
    else (a fingerprint stored before digests, or an unreadable file) by size and time."""
    if len(stored) == 3 and len(current) == 3:
        return stored[0] == current[0] and stored[2] == current[2]
    return stored[:2] == current[:2]


def same_staged_input(stored: StagedInput | None, current: StagedInput | None) -> bool:
    if stored is None or current is None:
        return stored is current
    return stored.keys() == current.keys() and all(
        same_staged_file(stored[key], current[key]) for key in stored
    )


def _log_processing_errors(
    messages: list[str],
    processed: int,
    total: int,
    action_name: str,
    context: str,
) -> None:
    """Log a summary when some files failed processing."""
    if not messages or total == 0:
        return
    error_count = len(messages)
    suffix = (
        f" (and {error_count - _ERROR_SAMPLE_SIZE} more)"
        if error_count > _ERROR_SAMPLE_SIZE
        else ""
    )
    logger.error(
        "%s incomplete for %s: %d/%d files processed (%d errors). Errors: %s%s",
        context,
        action_name,
        processed,
        total,
        error_count,
        _format_error_sample(messages),
        suffix,
        extra={
            # Embeds the per-file messages the handlers above already logged,
            # so it restates them whether the action failed wholly or in part.
            **DIAGNOSTIC,
            "action_name": action_name,
            "files_found": total,
            "files_processed": processed,
            "error_count": error_count,
        },
    )


def _raise_all_files_failed(
    action_name: str,
    files_found: int,
    upstream_dirs: list[str],
    errors: CollectedErrors,
) -> None:
    """Raise DependencyError when files were found but all failed processing.

    Causes lead the message because the views that render it truncate (run
    summary at 80 chars, ``agac dispositions`` at 60).  The total is
    ``files_found``, never the capped error count.  The chain is the *halting*
    cause where there is one, and otherwise the first action-fatal cause:
    chaining the first failure of any kind loses the halt whenever another
    file failed before it.

    Marked as failing all of its input only when each file failed on every one
    of its records: a file stopped partway leaves records nothing reached.
    """
    from agent_actions.errors import DependencyError, mark_every_file_failed

    # The action-fatal cause leads when there is one: the sample is capped, so
    # a halt that failed after the cap would otherwise appear only on the chain.
    fatal = errors.action_fatal_message
    causes = [fatal, *(m for m in errors.messages if m != fatal)] if fatal else errors.messages
    detail = _format_error_sample(causes) or "Check logs for details."
    error = DependencyError(
        f"Action '{action_name}': {detail} (Found {files_found} files but failed to process any.)",
        context={
            "action": action_name,
            "files_found": files_found,
            "upstream_dirs": upstream_dirs,
            "processing_errors": errors.messages,
        },
        cause=errors.action_fatal,
    )
    if errors.action_fatal is None and not errors.left_input_unreached:
        mark_every_file_failed(error)
    raise error


def _raise_action_fatal(
    action_name: str,
    files_found: int,
    files_processed: int,
    upstream_dirs: list[str],
    errors: CollectedErrors,
) -> None:
    """Raise the collected action-fatal error despite other files succeeding.

    The layer below re-raised it deliberately; tolerating it because another
    file processed erases the policy it carries. The processed files keep the
    output they wrote. A halt keeps its dispositions and is not re-run; any other
    failure, a refused batch among them, is resumed by the next run, which keeps
    the records the action had answered while its config is unchanged.
    """
    from agent_actions.errors import DependencyError

    raise DependencyError(
        f"Action '{action_name}': {errors.action_fatal_message} "
        f"(Processed {files_processed} of {files_found} files; the action fails "
        f"on this error.)",
        context={
            "action": action_name,
            "files_found": files_found,
            "files_processed": files_processed,
            "upstream_dirs": upstream_dirs,
            "processing_errors": errors.messages,
        },
        cause=errors.action_fatal,
    )


def _file_limit_reached(
    runner: ActionRunner,
    params: FileProcessParams,
    count: int,
    more_remain: Callable[[], bool],
    reached: Reached | None = None,
    late: Sequence[tuple[Path | str, Exception]] = (),
) -> bool:
    """Whether the walk has taken as many files as the limit in force allows.

    A repair is never held back: it walks the files holding the records it named,
    and stopping short of one leaves that record's cleared disposition unwritten.

    Announced here because only the walk knows whether anything was left unread —
    reaching a limit that equalled the input is not a shortened run. *more_remain*
    is asked only once the limit is reached, so a walk it never bounds pays nothing. A file
    of *late* counts once the records read so far put it beside stored answers.
    """
    if runner.retried_records:
        return False
    limit, source = resolve_file_limit(params.action_config)
    if limit is not None:
        count += sum(_failed_beside_stored_answers(runner, params.action_name, e) for _, e in late)
    if limit is None or count < limit:
        return False
    if more_remain():
        if reached is not None:
            reached.complete = False
        logger.log(
            logging.INFO if source == "file_limit" else logging.WARNING,
            "%s=%d: %s stopped after %d file(s)",
            source,
            limit,
            params.action_name,
            count,
        )
    return True


def should_skip_item(
    item: Path,
    input_path: Path,
    processed_paths: set,
    file_type_filter: set[str] | None = None,
) -> bool:
    """Whether to skip *item*, raising ``OSError`` for one it cannot classify.

    The deliberate exclusions are answered first so that none of them needs the
    filesystem: a dotfile or a filtered suffix would never be processed, and
    reporting it as a lost record because ``stat()`` failed is a false alarm. Only
    an entry that survives all of them is asked whether it is a regular file, and
    that question can fail — the caller has to treat the failure as a loss rather
    than as a skip.

    A ``batch`` directory counts only below *input_path*: one the project sits
    under would leave out every file it stages.
    """
    relative_path = item.relative_to(input_path)
    if "batch" in relative_path.parts:
        return True
    if item.name.startswith("."):
        return True
    if relative_path in processed_paths:
        return True
    if file_type_filter and item.suffix.lstrip(".").lower() not in file_type_filter:
        return True
    return not _is_regular_file(item)


def _build_file_params(
    params: FileProcessParams,
    item: Path,
    input_path: Path,
    output_path: Path,
    input_directory: str,
    *,
    source_relative_path: str | None = None,
    data: Any = None,
    staged_suffixes: Callable[[], tuple[str, ...]] | None = None,
) -> SingleFileProcessParams:
    """Build SingleFileProcessParams with shared fields from FileProcessParams."""
    from agent_actions.workflow.runner import FileLocationParams, SingleFileProcessParams

    kwargs: dict[str, Any] = {
        "locations": FileLocationParams(
            item=item,
            input_path=input_path,
            output_path=output_path,
            input_directory=input_directory,
        ),
        "action_config": params.action_config,
        "action_name": params.action_name,
        "strategy": params.strategy,
        "idx": params.idx,
        "file_type_filter": params.file_type_filter,
    }
    if source_relative_path is not None:
        kwargs["source_relative_path"] = source_relative_path
    if data is not None:
        kwargs["data"] = data
    if staged_suffixes is not None:
        kwargs["staged_suffixes"] = staged_suffixes
    return SingleFileProcessParams(**kwargs)


def _upstream_relative(item: Path, upstream_data_dirs: list[str]) -> Path:
    """*item* as a path under whichever upstream holds it, falling back to its name.

    A bare basename drops the subdirectory, so a lost ``sub/a.json`` records as
    ``a.json`` — unlike every other record in the merge walk, which is keyed by the
    group path. Two upstreams holding the same relative path still record alike;
    that is the group key's own behaviour, not something this resolves.
    """
    for directory in upstream_data_dirs:
        try:
            relative = item.relative_to(Path(directory))
        except ValueError:
            continue
        return Path(item.name) if relative == Path(".") else relative
    return Path(item.name)


def collect_files_from_upstream(
    upstream_data_dirs: list[str],
) -> tuple[dict[Path, list[Path]], list[tuple[Path, OSError]]]:
    """Collect upstream files by relative path → (grouped, the ones it could not read).

    Returned in sorted key order, not raw walk order: a file limit truncates this
    mapping, so an unordered walk makes "the first N" mean whatever the filesystem
    happened to enumerate first — a different subset on the next run of the same
    command, and interleaved by first-seen when several upstreams contribute.

    Losses are returned rather than logged here because the caller owns the action's
    record count, which a staged file that never reached the grouping leaves short.
    """
    files_by_relative_path: dict[Path, list[Path]] = {}
    lost: list[tuple[Path, OSError]] = []

    for input_directory in upstream_data_dirs:
        input_path = Path(input_directory)
        if not input_path.exists():
            continue

        for item in _walk_files(input_path, lost):
            relative_path = item.relative_to(input_path)
            if "batch" in relative_path.parts:
                continue
            if item.name.startswith("."):
                continue

            try:
                if not _is_regular_file(item):
                    continue
            except OSError as e:
                lost.append((item, e))
                continue

            if relative_path not in files_by_relative_path:
                files_by_relative_path[relative_path] = []
            files_by_relative_path[relative_path].append(item)

    grouped = {path: files_by_relative_path[path] for path in sorted(files_by_relative_path)}
    return grouped, sorted(lost, key=lambda pair: pair[0])


def _found_no_input(runner: ActionRunner, params: FileProcessParams) -> None:
    """End a walk that found no file: a repair carries on, anything else raises.

    A repair touches only the records it named, so finding nothing is no reason
    to delete the rest; the single-directory walk narrows to their files, which
    may all be gone. A file limit needs no exemption: it stops a walk only after
    it has taken a file.
    """
    if runner.retried_records:
        warn_no_files_found(params)
        return
    raise NoInputFilesError(params.action_name, params.upstream_data_dirs)


def warn_no_files_found(params: FileProcessParams) -> None:
    """Log warning if no files were found in upstream directories."""
    has_content = any(
        Path(d).exists() and any(Path(d).iterdir()) for d in params.upstream_data_dirs
    )
    if not has_content:
        logger.debug(
            "No files found in upstream directories: %s. Processing continues.",
            params.upstream_data_dirs,
            extra={
                "upstream_data_dirs": params.upstream_data_dirs,
                "action_name": params.action_name,
                "operation": "directory_processing",
            },
        )


# ---------------------------------------------------------------------------
# Functions taking ``runner`` param (call runner._process_single_file)
# ---------------------------------------------------------------------------


def _refuse_inputs_sharing_a_stored_name(
    storage_backend: Any,
    items: list[Path],
    input_path: Path,
    processed_paths: set,
    file_type_filter: set[str] | None,
) -> None:
    """Raise when two files the walk would take are stored under one name.

    Both modes store a staged file under ``batch_output_name``, which drops its
    suffix, so ``page.csv`` and ``page.json`` would overwrite each other. So would two
    names that the store reads as one, such as `` page.json`` and ``page.json``. A file
    the walk cannot classify is left to the walk, which records it as a loss.
    """
    from agent_actions.llm.batch.infrastructure.context import batch_output_name

    owners: dict[str, list[str]] = {}
    for item in items:
        try:
            if should_skip_item(item, input_path, processed_paths, file_type_filter):
                continue
        except OSError:
            continue
        relative = item.relative_to(input_path).as_posix()
        stored = batch_output_name(relative)
        if storage_backend is not None:
            stored = storage_backend.stored_path(stored)
        owners.setdefault(stored, []).append(relative)
    shared = {stored: names for stored, names in owners.items() if len(names) > 1}
    if not shared:
        return
    clashes = "; ".join(
        f"{', '.join(n if n == n.strip() else repr(n) for n in sorted(names))} -> {stored}"
        for stored, names in sorted(shared.items())
    )
    raise ConfigurationError(
        f"Staged files in {input_path} would be stored under one name and overwrite "
        f"each other: {clashes}. Rename or remove one of each.",
        context={"input_directory": str(input_path), "shared_names": shared},
    )


def _refuse_staged_files_the_first_stage_would(
    runner: ActionRunner,
    items: list[Path],
    input_path: Path,
    output_path: Path,
    input_directory: str,
    params: FileProcessParams,
    processed_paths: set,
    staged_suffixes: Callable[[], tuple[str, ...]],
) -> None:
    """Check every staged file the walk will process before it processes the first.

    Only the first stage reads the staging folder, so only its strategy checks. A
    file the first stage would refuse raises here, with its own text, before any
    record of any file is stored or sent; a file limit does not shorten this pass.
    A file that cannot be read or parsed is left to the walk, which records the loss.
    """
    from agent_actions.workflow.strategies import InitialStrategy

    if not isinstance(params.strategy, InitialStrategy):
        return
    for item in items:
        try:
            if should_skip_item(item, input_path, processed_paths, params.file_type_filter):
                continue
        except OSError:
            continue
        runner._precheck_single_file(
            _build_file_params(
                params,
                item,
                input_path,
                output_path,
                input_directory,
                staged_suffixes=staged_suffixes,
            )
        )


def process_directory_files(
    runner: ActionRunner,
    input_path: Path,
    output_path: Path,
    input_directory: str,
    params: FileProcessParams,
    processed_paths: set,
    reached: Reached | None = None,
) -> tuple[int, int, CollectedErrors]:
    """Process a directory → (files_found, files_processed, per_file_errors)."""
    reached = reached if reached is not None else Reached()
    count = 0
    errors = CollectedErrors()
    late: list[tuple[Path | str, Exception]] = []

    files_seen = 0
    unreadable: list[tuple[Path, OSError]] = []
    # Sorted, not raw walk order: file_limit truncates this sequence, so an
    # unordered walk makes "the first N files" mean whatever the filesystem
    # happened to enumerate first.
    walked = sorted(_walk_files(input_path, unreadable))
    items = _files_holding_retried_records(runner, walked, input_path)

    @functools.cache
    def staged_suffixes() -> tuple[str, ...]:
        """Every file the walk stages, a repair's narrowing aside, by its suffix."""
        suffixes = []
        for item in walked:
            try:
                if not should_skip_item(item, input_path, set(), params.file_type_filter):
                    suffixes.append(item.suffix.lower())
            except OSError:
                continue
        return tuple(suffixes)

    # Same reason the walk above is sorted: `errors` keeps only the first
    # _MAX_TRACKED_ERRORS, so filesystem order would decide which losses are named.
    _refuse_inputs_sharing_a_stored_name(
        runner.storage_backend, items, input_path, processed_paths, params.file_type_filter
    )
    _refuse_staged_files_the_first_stage_would(
        runner,
        items,
        input_path,
        output_path,
        input_directory,
        params,
        processed_paths,
        staged_suffixes,
    )
    unreadable.sort(key=lambda pair: pair[0])
    for directory, error in unreadable:
        where = _walk_label(directory, input_path)
        files_seen += 1
        errors.record(where, error)
        _lose_file(runner, params.action_name)
        reached.complete = False
        logger.warning(
            "Could not list the staging directory %s, so every file beneath it "
            "went unprocessed: %s",
            where,
            error,
        )
    for position, item in enumerate(items):
        try:
            if should_skip_item(item, input_path, processed_paths, params.file_type_filter):
                continue
        except OSError as e:
            # Counted as found because a walk that found nothing is skipped as
            # having no input and its stored rows deleted; a walk that lost every
            # entry has to fail instead.
            files_seen += 1
            errors.record(item.relative_to(input_path), e)
            _lose_file(runner, params.action_name)
            reached.complete = False
            logger.warning(
                "Could not read the staged file %s, so it went unprocessed: %s",
                item.relative_to(input_path),
                e,
            )
            continue

        relative_path = item.relative_to(input_path)
        processed_paths.add(relative_path)
        reached.paths.add(relative_path.as_posix())
        files_seen += 1

        try:
            runner._process_single_file(
                _build_file_params(
                    params,
                    item,
                    input_path,
                    output_path,
                    input_directory,
                    staged_suffixes=staged_suffixes,
                )
            )
            count += 1
        except Exception as e:
            if raised_by_terminal_failure(e):
                late.append((relative_path, e))
            else:
                _record_lost_file(runner, params.action_name, relative_path, e, errors)

        def _unread(position: int = position) -> bool:
            """Whether any entry past *position* would have been processed.

            An entry that cannot be classified counts as one that would: treating
            it as skippable is how a run stops short of a file and says nothing.
            """

            def _would_process(later: Path) -> bool:
                try:
                    return not should_skip_item(
                        later, input_path, processed_paths, params.file_type_filter
                    )
                except OSError:
                    return True

            return any(_would_process(later) for later in items[position + 1 :])

        if _file_limit_reached(runner, params, count, _unread, reached, late):
            break

    count += _settle_failed_files(runner, params.action_name, late, errors)
    _log_processing_errors(
        errors.messages, count, files_seen, params.action_name, "Directory processing"
    )
    return (files_seen, count, errors)


def _files_holding_retried_records(
    runner: ActionRunner, items: list[Path], input_path: Path
) -> list[Path]:
    """The subset of *items* a repair needs, or all of them when not repairing.

    A repair names records, not files, and walking every staged file lets
    `file_limit` spend its budget on ones holding none of them. Falls back to
    walking everything when the selection is unresolvable, or when a named record
    shares a repeat chain with another file, which needs every sibling present.
    """
    if not runner.retried_records or runner.storage_backend is None:
        return items
    retried = runner.retried_records
    if runner.storage_backend.records_share_a_repeat_chain(retried):
        logger.info(
            "Repairing %d record(s) that share identity with content staged in "
            "another file — walking every staged file so identity re-derives "
            "with the context it needs",
            len(retried),
        )
        return items
    wanted = runner.storage_backend.source_files_for_records(retried)
    if not wanted:
        logger.warning(
            "Repairing %d record(s) but no source row names the file holding any of them — "
            "walking every staged file",
            len(retried),
        )
        return items
    narrowed = [
        item for item in items if str(item.relative_to(input_path).with_suffix("")) in wanted
    ]
    if len(narrowed) != len(items):
        logger.info(
            "Repair narrowed the walk to %d of %d staged file(s)", len(narrowed), len(items)
        )
    return narrowed


def process_merged_files(
    runner: ActionRunner, params: FileProcessParams, reached: Reached | None = None
) -> tuple[int, int, CollectedErrors]:
    """Merge and process files from several upstreams → (found, processed, per_file_errors)."""
    reached = reached if reached is not None else Reached()
    output_path = Path(params.output_directory)
    files_by_path, lost = collect_files_from_upstream(params.upstream_data_dirs)
    files_processed_count = 0
    errors = CollectedErrors()
    files_seen = 0
    # Not files_seen, which also counts losses: the limit probe asks how far through
    # the groups the walk is, and a loss-inclusive count compared against the group
    # total suppresses the truncation announcement by exactly the number of losses.
    # Answering in pure group terms is only correct because every loss is drained
    # below before the group loop starts, so none is ever still to come.
    groups_seen = 0

    for item, error in lost:
        files_seen += 1
        errors.record(_upstream_relative(item, params.upstream_data_dirs), error)
        _lose_file(runner, params.action_name)
        reached.complete = False
        logger.warning("Could not read the upstream path %s, so it went unmerged: %s", item, error)

    for relative_path, file_paths in files_by_path.items():
        files_seen += 1
        groups_seen += 1
        reached.paths.add(relative_path.as_posix())
        try:
            if len(file_paths) == 1:
                file_path = file_paths[0]
                input_path = _resolve_upstream_root(file_path, params.upstream_data_dirs)

                runner._process_single_file(
                    _build_file_params(params, file_path, input_path, output_path, str(input_path))
                )
            else:
                logger.debug(
                    "Merging %d files for %s",
                    len(file_paths),
                    relative_path,
                )
                unreadable: list[Path] = []
                merged_data = merge_json_files(file_paths, unreadable=unreadable)
                if unreadable:
                    # The merge reads fail-open, so a corrupt branch arrives as
                    # a short result rather than an exception the handler below
                    # could catch. Those records never reach a slice either.
                    _lose_file(runner, params.action_name)
                # Guard-`filter` subtraction lives only in the storage-backend
                # fan-in (where FILTERED dispositions exist); this filesystem path
                # is unreachable whenever they do. Add it here if that changes.

                # TemporaryDirectory instead of in-place overwrite: the old approach
                # (overwrite + restore in finally) left corrupt files on SIGKILL.
                with tempfile.TemporaryDirectory() as td:
                    tmp_file = Path(td) / relative_path
                    tmp_file.parent.mkdir(parents=True, exist_ok=True)
                    atomic_json_write(tmp_file, merged_data, fsync=False)

                    runner._process_single_file(
                        _build_file_params(params, tmp_file, Path(td), output_path, td)
                    )

            files_processed_count += 1
        except Exception as e:
            errors.record(relative_path, e)
            _lose_file(runner, params.action_name)
            logger.warning(
                "Failed to process merged file %s: %s",
                relative_path,
                e,
                exc_info=True,
            )

        def _unread(seen: int = groups_seen, total: int = len(files_by_path)) -> bool:
            """Whether any group past this one is still to be merged."""
            return seen < total

        if _file_limit_reached(runner, params, files_processed_count, _unread, reached):
            break

    _log_processing_errors(
        errors.messages,
        files_processed_count,
        files_seen,
        params.action_name,
        "Merged file processing",
    )
    return (files_seen, files_processed_count, errors)


def _resolve_upstream_root(file_path: Path, upstream_data_dirs: list[str]) -> Path:
    """Find which upstream directory a file belongs to."""
    for upstream_dir in upstream_data_dirs:
        upstream_path = Path(upstream_dir)
        if file_path.is_relative_to(upstream_path):
            return upstream_path
    return file_path.parent


def stored_ancestors(storage_backend: Any) -> dict[str, list[str]] | None:
    """The stored dependency graph: each action's transitive upstream actions."""
    try:
        raw = storage_backend.load_metadata("dependency_graph")
    except Exception:
        raw = None
    if not raw:
        return None
    try:
        graph = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return graph if isinstance(graph, dict) else None


def _ancestor_action_names(
    storage_backend: Any, action_name: str, upstream_data_dirs: list[str]
) -> list[str]:
    """Transitive upstream actions of ``action_name``.

    A guard ``filter`` is authoritative for the filtering action AND everything
    downstream of it, so a filtered guid must be subtracted even when the
    filtering action is a grandparent reached only via one branch.  Prefer the
    stored dependency graph (precise transitive ancestors); fall back to the
    DIRECT dependency directories — never the flat execution order, which would
    include parallel peers and could drop records that are legitimately live on
    an independent branch.
    """
    graph = stored_ancestors(storage_backend)
    if graph is not None and isinstance(graph.get(action_name), list):
        return [a for a in graph[action_name] if a != "staging"]
    return [Path(d).name for d in upstream_data_dirs if Path(d).name != "staging"]


def _gathered_above(
    graph: dict[str, Any],
    action_name: str,
    ancestors: list[str],
    action_configs: dict[str, Any],
) -> set[str]:
    """The ancestors whose records sent elsewhere may come back by ``action_name``.

    Each gathering action, this one or one above it, can take back what an action above
    it sent elsewhere.
    """
    gatherers = [name for name in [action_name, *ancestors] if gathers(action_configs.get(name))]
    covered: set[str] = set()
    for gatherer in gatherers:
        above = graph.get(gatherer)
        if isinstance(above, list):
            covered.update(above)
        elif gatherer == action_name:
            covered.update(ancestors)
    return covered


@dataclass
class _DeadRecords:
    """What is dead above an action: *dead* for good, *elsewhere* unless it comes back.

    A record sent elsewhere comes back only through an input in *carriers*, an input at or
    below a sending action, which holds a row for it: the record went down that branch.
    """

    dead: set[str] = field(default_factory=set)
    elsewhere: set[str] = field(default_factory=set)
    carriers: set[str] = field(default_factory=set)

    def for_inputs(self, sources: list[tuple[str, Any]]) -> set[str]:
        """The guids to drop from *sources*, the rows of each input of one file."""
        if not self.elsewhere:
            return self.dead
        came_back = {
            guid
            for name, rows in sources
            if name in self.carriers and isinstance(rows, list)
            for record in rows
            if isinstance(record, dict)
            # The branch may have split the record: its parts bring it back.
            for guid in (record.get("source_guid"), *split_from(record))
        }
        return self.dead | (self.elsewhere - came_back)


def _collect_upstream_filtered_guids(
    storage_backend: Any,
    action_name: str,
    upstream_data_dirs: list[str],
    action_configs: dict[str, Any],
) -> _DeadRecords:
    """The source_guids a guard `filter` excluded anywhere upstream of ``action_name``.

    A filtered record is dead (guards/ARCHITECTURE.md) but leaves a per-record
    FILTERED disposition, so it can re-enter via an unfiltered sibling — these
    guids are subtracted at fan-in.  A record sent elsewhere is dead the same way,
    unless an action that gathers it is at or above this one and the record reaches
    it down the branch it went to.  ``__node__`` markers are rerun signals, not
    record ids.  Fails open on storage errors (a safety net must not abort).
    """
    found = _DeadRecords()
    ancestors = _ancestor_action_names(storage_backend, action_name, upstream_data_dirs)
    graph = stored_ancestors(storage_backend) or {}
    gathered = _gathered_above(graph, action_name, ancestors, action_configs)
    senders = {name for name in gathered if sends_elsewhere(action_configs.get(name))}
    inputs = [Path(d).name for d in upstream_data_dirs]
    found.carriers = {
        name
        for name in inputs
        if name in senders
        or (isinstance(graph.get(name), list) and senders.intersection(graph[name]))
    }
    # A loop's result names the branches it closes, the exit of each iteration among them.
    spec = builtin_tool(action_configs.get(action_name))
    if spec is not None and isinstance(spec.get("loop"), dict):
        found.carriers.update(name for name in spec.get("of", []) if name in inputs)
    for dep in ancestors:
        try:
            dispositions = storage_backend.get_disposition(
                dep, disposition=DISPOSITION_FILTERED, snapshots=False
            )
        except (OSError, sqlite3.Error, ValueError) as e:
            logger.warning(
                "Could not read FILTERED dispositions for upstream '%s' — "
                "filter authority not enforced for it this run: %s",
                dep,
                e,
            )
            continue
        for disp in dispositions:
            record_id = disp.get("record_id")
            if not record_id or record_id == NODE_LEVEL_RECORD_ID:
                continue
            if dep in senders and disp.get("reason") == SENT_ELSEWHERE:
                found.elsewhere.add(record_id)
            else:
                found.dead.add(record_id)
    found.elsewhere -= found.dead
    return found


def _drop_filtered_records(data: Any, filtered_guids: set[str]) -> tuple[Any, int]:
    """Drop records whose source_guid was guard-filtered upstream. Returns (kept, dropped).

    A record split from a filtered record goes too: in a fan-in, the branch that split
    it has no partner left for it.
    """
    if not filtered_guids or not isinstance(data, list):
        return data, 0
    kept = [
        record
        for record in data
        if not (
            isinstance(record, dict)
            and (
                record.get("source_guid") in filtered_guids
                or any(guid in filtered_guids for guid in split_from(record))
            )
        )
    ]
    return kept, len(data) - len(kept)


def process_from_storage_backend(
    runner: ActionRunner, params: FileProcessParams, reached: Reached | None = None
) -> tuple[int, int, CollectedErrors]:
    """Process backend data instead of filesystem → (found, processed, per_file_errors)."""

    backend = runner.storage_backend
    if backend is None:
        return (0, 0, CollectedErrors())
    reached = reached if reached is not None else Reached()

    errors = CollectedErrors()

    # Each stored entry's upstreams, read for processing only when the entry is
    # processed: kept from the first read, every file of every upstream is held
    # until the walk ends.
    listed: dict[str, list[str]] = {}
    # Upstream files whose read failed while checking; not read again.
    failed_reads: set[tuple[str, str]] = set()
    # Entries lost before processing. files_found is computed from what was READ,
    # so without this a walk that loses everything returns (0, 0) and falls through to a
    # walk that finds nothing: the action is skipped and its rows deleted as though its
    # input were gone. #1026 fixed the same shape for the two filesystem walks by widening
    # files_seen; this walker counts differently, hence a separate tally.
    lost = 0
    # Entries the check read but the processing read lost: not found, only lost.
    unreadable = 0

    upstream_to_read = params.upstream_data_dirs
    merged_versions = params.correlated_input
    if merged_versions is not None:
        # A version merge's versions are handed over, not read: its own target holds
        # its answers, which a run carries records from. Each entry's merged input is
        # correlated when it is looked up and held only while it is processed. Its
        # other dependencies are read and paired with it below as a fan-in's branches
        # are, in the files the versions hold.
        listed = {path: [] for path in merged_versions}
        upstream_to_read = [
            d for d in params.upstream_data_dirs if Path(d).name != params.action_name
        ]

    def read_branch(action_name: str, relative_path: str) -> Any:
        """One upstream's rows of the entry, or None for a lost read, counted and named."""
        nonlocal lost
        try:
            return backend.read_target(action_name, relative_path)
        except (OSError, sqlite3.Error, SerializationError) as e:
            # Never reaches the handler of the processing loop. Counted and recorded
            # here instead, or it is absent from files_found and from CollectedErrors.
            lost += 1
            errors.record(f"{action_name}/{relative_path}", e)
            _lose_file(runner, params.action_name)
            reached.complete = False
            logger.warning(
                "Failed to read backend entry %s/%s: %s",
                action_name,
                relative_path,
                e,
                exc_info=True,
            )
            return None

    def read_branches(relative_path: str) -> list[tuple[str, Any]]:
        """The entry's rows from each upstream whose file the check could read."""
        branches: list[tuple[str, Any]] = []
        if merged_versions is not None:
            branches.append((params.action_name, merged_versions[relative_path]))
        for action_name in listed[relative_path]:
            if (action_name, relative_path) in failed_reads:
                continue
            rows = read_branch(action_name, relative_path)
            if rows is not None:
                branches.append((action_name, rows))
        return branches

    for input_directory in upstream_to_read:
        input_path = Path(input_directory)
        action_name = input_path.name

        if input_path.name == "staging":
            continue

        try:
            target_files = backend.list_target_files(action_name)
        except (OSError, sqlite3.Error) as e:
            # Every file of this upstream is gone. Counted as one loss because the
            # listing is what failed, so how many files it held is unknowable -- a floor,
            # but enough to make the walk fail loudly and name the upstream.
            # Keyed on the action being run, not the upstream being read.
            lost += 1
            errors.record(f"{action_name}/*", e)
            _lose_file(runner, params.action_name)
            reached.complete = False
            logger.warning(
                "Could not list target files from backend for %s: %s",
                action_name,
                e,
                exc_info=True,
            )
            continue

        for relative_path in target_files:
            if merged_versions is not None and relative_path not in merged_versions:
                continue
            listed.setdefault(relative_path, []).append(action_name)
            # Every file is read once before any is processed and let go, so a store
            # the read refuses (a record in no lifecycle state, a format this version
            # cannot read) stops the action before it writes or sends anything.
            if read_branch(action_name, relative_path) is None:
                failed_reads.add((action_name, relative_path))
            backend.forget_reconstructed(action_name, relative_path)

    # Sorted, not upstream-major: a file limit truncates this list, and the union of
    # several upstreams is otherwise ordered by which one was read first. An entry none
    # of whose upstreams the check could read is only lost: not found, not processed.
    paths = [
        path
        for path in sorted(listed)
        if merged_versions is not None
        or any((action_name, path) not in failed_reads for action_name in listed[path])
    ]
    files_processed = 0
    late: list[tuple[Path | str, Exception]] = []

    # A guard `filter` anywhere upstream makes those records dead — they must not
    # re-enter here through an unfiltered sibling dependency.
    if runner.action_configs is None:
        raise RuntimeError(
            "The runner reads stored input before its action configs are set, so it cannot "
            "tell which upstream actions send records elsewhere or gather them."
        )
    dead_above = _collect_upstream_filtered_guids(
        backend,
        params.action_name,
        params.upstream_data_dirs,
        runner.action_configs,
    )

    for seen, relative_path in enumerate(paths, start=1):
        data_sources = read_branches(relative_path)
        if not data_sources:
            unreadable += 1
            continue
        reached.paths.add(relative_path)
        try:
            _process_stored_entry(runner, params, relative_path, data_sources, dead_above)
            files_processed += 1

        except Exception as e:
            if raised_by_terminal_failure(e):
                late.append((relative_path, e))
            else:
                _record_lost_file(runner, params.action_name, relative_path, e, errors)
        # Released before the next entry is read. A batch action writes nothing, and a
        # write is what otherwise clears the store's cache of reconstructed files.
        del data_sources
        for action_name in listed[relative_path]:
            backend.forget_reconstructed(action_name, relative_path)

        def _unread(taken: int = seen, total: int = len(paths)) -> bool:
            """Whether any stored entry past this one is still to be read."""
            return taken < total

        if _file_limit_reached(runner, params, files_processed, _unread, reached, late):
            break

    files_processed += _settle_failed_files(runner, params.action_name, late, errors)
    # What was there, not what survived: a lost entry is still an input this action was
    # meant to process, and counting only survivors is what let an all-lost walk pass.
    # An entry past a file limit is not read, and counts as found.
    files_found = len(paths) - unreadable + lost

    _log_processing_errors(
        errors.messages,
        files_processed,
        files_found,
        params.action_name,
        "Storage backend processing",
    )
    return (files_found, files_processed, errors)


def _process_stored_entry(
    runner: ActionRunner,
    params: FileProcessParams,
    relative_path: str,
    data_sources: list[tuple[str, Any]],
    dead_above: Any,
) -> None:
    """Process one stored entry from its upstreams' rows, paired as a fan-in."""
    output_path = Path(params.output_directory)
    # Before the merge, so a fan-in pairs only records still alive in every branch.
    dropped = 0
    live_sources: list[tuple[str, Any]] = []
    filtered_guids = dead_above.for_inputs(data_sources)
    for branch, source_data in data_sources:
        kept, gone = _drop_filtered_records(source_data, filtered_guids)
        live_sources.append((branch, kept))
        dropped += gone
    if len(live_sources) == 1:
        _, data = live_sources[0]
    else:
        logger.debug(
            "Merging %d sources for %s from parallel branches",
            len(live_sources),
            relative_path,
        )
        data = merge_fan_in(live_sources)

    if dropped:
        logger.info(
            "%s: dropped %d record(s) filtered by an upstream guard "
            "(filter is authoritative — dead records are not carried forward)",
            params.action_name,
            dropped,
        )

    source_key = str(Path(relative_path).with_suffix(""))
    virtual_input_path = output_path / relative_path

    record_count = len(data) if isinstance(data, list) else 1
    logger.debug(
        "Processing %s with %d pre-loaded records (no file read)",
        relative_path,
        record_count,
    )
    runner._process_single_file(
        _build_file_params(
            params,
            virtual_input_path,
            output_path,
            output_path,
            str(output_path),
            source_relative_path=source_key,
            data=data,
        )
    )


def forget_files_of_inputs_gone(
    storage_backend: Any,
    action_name: str,
    gone: list[str],
    *,
    forget_their_records: bool = False,
    inputs: set[str] | None = None,
) -> set[str]:
    """Delete *gone*, files an action stores from input that is gone, and their batch state.

    The batch state goes first, each file on its own. Batch state that cannot be deleted
    stays with a warning, but the rows go: no later walk comes back to the file, and rows
    left behind would feed the actions below. With *forget_their_records*, from a walk that
    read every input, the records only those files held lose their dispositions and
    checkpoints too; *inputs*, the records the action's input holds now, when known, also
    finds those that hold no row (a record the guard filtered) and keeps those still in it.
    The records it forgot. Raises what the store raises when it deletes the rows.
    """
    gone_set = set(gone)
    held_there: set[str] = set()
    if forget_their_records:
        # Read before the batch state goes: a record the guard filtered holds no row, and
        # only its batch's context map names it.
        held_there = _identities_held(storage_backend, action_name, gone)
        held_there |= (
            _records_batched(storage_backend, action_name, gone_set.__contains__) or set()
        )
    _forget_batch_state_of_files_gone(storage_backend, action_name, gone_set.__contains__)
    storage_backend.delete_target_files(action_name, gone)
    forgotten = _forget_records_only_they_held(storage_backend, action_name, held_there, inputs)
    more = len(gone) - _ERROR_SAMPLE_SIZE
    logger.warning(
        "'%s' has no input for %s%s any more, so what it stored for them is deleted. "
        "Restore the input and run with --fresh to rebuild it (with --abandon-in-flight "
        "while a batch is open).",
        action_name,
        ", ".join(gone[:_ERROR_SAMPLE_SIZE]),
        f" (and {more} more)" if more > 0 else "",
    )
    if more > 0:
        logger.debug("'%s' deleted what it stored for %s", action_name, ", ".join(gone))
    return forgotten


def _identities_held(
    storage_backend: Any, action_name: str, files: list[str] | None = None
) -> set[str]:
    """The records the rows of *files* (every file, when None) answer.

    An expansion's rows carry new guids, and its input's, which its disposition names,
    under ``parent_source_guid``.
    """
    try:
        return {
            guid
            for identity in storage_backend.target_row_identities(action_name, files)
            for guid in identity
            if guid
        }
    except Exception as e:
        logger.warning(
            "Could not read the records '%s' stores for input that is gone, so their "
            "dispositions stay: %s",
            action_name,
            e,
        )
        return set()


def _records_batched(
    storage_backend: Any, action_name: str, is_wanted: Callable[[str], bool]
) -> set[str] | None:
    """The records the context maps of the action's batch input files name, for each file
    whose stored path *is_wanted*; None when one of them cannot be read."""
    from agent_actions.llm.batch.infrastructure.context import (
        BatchContextManager,
        batch_output_name,
    )

    start = f"batch_context:{action_name}:"
    records: set[str] = set()
    try:
        names = {
            key.removeprefix(start).split("#", 1)[0]
            for key in storage_backend.list_metadata_prefix(start)
        }
        for name in sorted(name for name in names if name):
            if not is_wanted(storage_backend.stored_path(batch_output_name(name))):
                continue
            context_map = BatchContextManager.load_batch_context_map(
                storage_backend, action_name, name
            )
            records |= {
                guid
                for entry in context_map.values()
                if isinstance(entry, dict) and (guid := entry.get("source_guid"))
            }
    except Exception as e:
        logger.warning(
            "Could not read a batch context map of '%s', so the records only it names keep "
            "their dispositions: %s",
            action_name,
            e,
        )
        return None
    return records


def _forget_records_only_they_held(
    storage_backend: Any, action_name: str, held_there: set[str], inputs: set[str] | None
) -> set[str]:
    """Forget the dispositions and checkpoints of records no longer in the action's input.

    A batch collected after its file's input left wrote them. They are the records the gone
    files held and, when *inputs* is known, every record with a disposition and no row (a
    record the guard filtered, in a file whose batch saved no context map). A record a row
    of the action holds, one still in its input, and one still ``deferred`` keep their own.
    The records whose own are gone.
    """
    try:
        dispositions = storage_backend.get_disposition(action_name, snapshots=False)
        rows = _identities_held(storage_backend, action_name)
        candidates = set(held_there)
        if inputs is not None:
            candidates |= {row["record_id"] for row in dispositions} - rows
        deferred = {
            row["record_id"]
            for row in dispositions
            if row.get("disposition") == DISPOSITION_DEFERRED
        }
        forgotten = candidates - rows - (inputs or set()) - deferred - {NODE_LEVEL_RECORD_ID}
        if forgotten:
            storage_backend.clear_dispositions_batch(action_name, forgotten)
            storage_backend.clear_checkpoint_records(action_name, source_guids=forgotten)
        return forgotten
    except Exception as e:
        logger.warning(
            "Could not forget the dispositions of the records of '%s' whose input is gone: %s",
            action_name,
            e,
        )
        return set()


def _current_inputs(storage_backend: Any, params: FileProcessParams) -> set[str] | None:
    """The records the action's input holds now: its upstream actions' rows, or what a
    first stage's walk found staged; None when that cannot be told."""
    if params.correlated_input is not None:
        # A version merge's first directory is its own target, not its input.
        return None
    dirs = params.upstream_data_dirs
    try:
        if dirs and all(is_target_directory(d) for d in dirs):
            return {
                guid
                for d in dirs
                for identity in storage_backend.target_row_identities(Path(d).name)
                for guid in identity
                if guid
            }
        staged = storage_backend.records_staged_this_run(params.action_name)
    except Exception as e:
        logger.warning(
            "Could not read the input of '%s', so only the records of the files that are "
            "gone lose their dispositions: %s",
            params.action_name,
            e,
        )
        return None
    return staged if isinstance(staged, set) else None


_LEFT_BATCH_STATE = "agac clean --all, or a run with --fresh, removes it"


_BATCH_STATE_PREFIXES = ("batch_context", "batch_inputs", "batch_no_input", "recovery_state")


def _forget_batch_state_of_files_gone(
    storage_backend: Any, action_name: str, is_gone: Callable[[str], bool]
) -> None:
    """Delete the batch state of each batch input file whose stored file *is_gone*.

    A batch input file is named by its registry entries and by its metadata keys, each read
    alone. A failure for one file only warns and leaves that file's batch state.
    """
    from agent_actions.llm.batch.infrastructure.context import batch_output_name
    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

    try:
        registry = BatchRegistryManager(storage_backend, action_name)
        jobs = registry.get_all_jobs()
        names = {name for name, entry in jobs.items() if entry.parent_file_name is None}
        for prefix in _BATCH_STATE_PREFIXES:
            start = f"{prefix}:{action_name}:"
            names |= {
                key.removeprefix(start).split("#", 1)[0]
                for key in storage_backend.list_metadata_prefix(start)
            }
    except Exception as e:
        logger.warning(
            "Could not read the batch state of '%s', so the batch state it holds for input "
            "that is gone stays: %s. %s",
            action_name,
            e,
            _LEFT_BATCH_STATE,
        )
        return
    for name in sorted(name for name in names if name):
        if not is_gone(storage_backend.stored_path(batch_output_name(name))):
            continue
        try:
            _forget_batch_state(storage_backend, registry, jobs, action_name, name)
        except Exception as e:
            logger.warning(
                "Could not delete the batch state '%s' holds for %s, whose input is gone, "
                "so it stays: %s. %s",
                action_name,
                name,
                e,
                _LEFT_BATCH_STATE,
            )


def _forget_batch_state(
    storage_backend: Any,
    registry: BatchRegistryManager,
    jobs: dict[str, BatchJobEntry],
    action_name: str,
    name: str,
) -> None:
    """Delete one batch input file's batch state, or warn and leave it.

    A batch still owed (sent, not collected and not ended by the provider) keeps all of it:
    its results are paid for, and a collect pass reads that state. The file is marked as
    taking no input, so that pass stores it empty rather than write back records that
    are gone. Each registry entry stays until the provider's local record of its batch
    is released.
    """
    from agent_actions.llm.batch.core.batch_constants import BatchStatus
    from agent_actions.llm.batch.infrastructure.context import (
        BatchContextManager,
        checked_batch_file_name,
    )
    from agent_actions.llm.batch.infrastructure.recovery_state import RecoveryStateManager
    from agent_actions.llm.providers.local_batch_records import release_local_batch_record

    entries = {
        key: entry for key, entry in jobs.items() if key == name or entry.parent_file_name == name
    }
    ended = {BatchStatus.FAILED.value, BatchStatus.CANCELLED.value}
    owed = [
        entry.batch_id
        for entry in entries.values()
        if entry.collected_at is None and entry.status not in ended
    ]
    if owed:
        BatchContextManager.record_no_input(storage_backend, action_name, name)
        logger.warning(
            "'%s' has no input for %s any more, but batch %s sent for it is not collected: "
            "a collect pass reads it and stores the file empty",
            action_name,
            name,
            ", ".join(owed),
        )
        return
    unreleased = [
        entry.batch_id
        for entry in entries.values()
        if entry.batch_id and not release_local_batch_record(entry.batch_id)
    ]
    if unreleased:
        logger.warning(
            "'%s' keeps the batch state of %s, whose input is gone: the local record of "
            "batch %s is not released. %s",
            action_name,
            name,
            ", ".join(unreleased),
            _LEFT_BATCH_STATE,
        )
        return
    # By prefix, not by the parts its parts key names: an unreadable parts key, or parts
    # an interrupted save left, go too. A name holds no "#", so no other file's key matches.
    storage_backend.delete_metadata_prefix(
        f"batch_context:{action_name}:{checked_batch_file_name(name)}#"
    )
    BatchContextManager.clear_batch_inputs(storage_backend, action_name, name)
    RecoveryStateManager.delete(storage_backend, action_name, name)
    for key in entries:
        registry.remove_batch_job(key)


def _forget_files_no_input_maps_to(
    runner: ActionRunner, params: FileProcessParams, reached: Reached, *, input_lost: bool = False
) -> None:
    """Delete what the action stores for an input no file of a complete walk maps to.

    A reset relies on the re-run writing each file again, and a file whose input is
    gone is never written. A file is stored under its path, a first stage's or a batch
    input file's with a `.json` suffix, each as the store lists it. Not under a repair,
    which touches only the records it named. A failure only warns: the rows stay.
    """
    from agent_actions.llm.batch.infrastructure.context import batch_output_name

    backend = runner.storage_backend
    if backend is None or runner.retried_records or not reached.complete:
        return
    action_name = params.action_name
    try:
        names = reached.paths | {batch_output_name(path) for path in reached.paths}
        kept = {backend.stored_path(name) for name in names}
        stored = backend.list_target_files(action_name)
        gone = [name for name in stored if name not in kept]
        if gone:
            forgotten = forget_files_of_inputs_gone(
                backend,
                action_name,
                gone,
                forget_their_records=True,
                # A file lost partway may hold records the walk did not see.
                inputs=None if input_lost else _current_inputs(backend, params),
            )
            # A run killed before an action below stored the file left no file to find there.
            for reader in actions_below(backend, action_name):
                _forget_records_only_they_held(backend, reader, forgotten, None)
        # A file sent in a batch is stored only once the batch is collected.
        unstored = set(stored) | kept
        _forget_batch_state_of_files_gone(backend, action_name, lambda path: path not in unstored)
    except Exception as e:
        logger.warning(
            "Could not delete what '%s' stores for input that is gone: %s", action_name, e
        )


def process_files(runner: ActionRunner, params: FileProcessParams) -> None:
    """Walk upstream data directories and process each file with the given strategy.

    A pass that ends without raising may still have lost files to per-file failures.
    The runner is told whether any of them left records unreached, for the executor
    to read should every record it did reach have failed.
    """
    unreached = runner.input_left_unreached
    unreached.discard(params.action_name)
    if _walk_and_process(runner, params).left_input_unreached:
        unreached.add(params.action_name)


def _walk_and_process(runner: ActionRunner, params: FileProcessParams) -> CollectedErrors:
    """The walk behind ``process_files``, returning the per-file errors it tolerated."""
    reached = Reached()
    if runner.storage_backend is not None:
        all_targets = all(is_target_directory(d) for d in params.upstream_data_dirs)
        if all_targets:
            files_found, files_processed, errors = process_from_storage_backend(
                runner, params, reached
            )
            if files_processed > 0:
                if errors.action_fatal is not None:
                    _raise_action_fatal(
                        params.action_name,
                        files_found,
                        files_processed,
                        params.upstream_data_dirs,
                        errors,
                    )
                _forget_files_no_input_maps_to(
                    runner, params, reached, input_lost=errors.left_input_unreached
                )
                return errors
            if files_found > 0:
                # Data was found in DB but processing failed
                # Don't fall through to filesystem (virtual paths don't exist)
                _raise_all_files_failed(
                    params.action_name, files_found, params.upstream_data_dirs, errors
                )
            # Fall through to filesystem if backend had no data

    if len(params.upstream_data_dirs) > 1:
        upstream_paths = [Path(d) for d in params.upstream_data_dirs]
        dep_names = [p.name for p in upstream_paths]
        unique_names = set(dep_names)

        if len(unique_names) == 1:
            logger.info(
                "Parallel branches from '%s': merging %d outputs.",
                next(iter(unique_names)),
                len(upstream_paths),
            )
        else:
            logger.info("Multiple dependencies detected: %s. Merging all inputs.", dep_names)

        files_found, files_processed, errors = process_merged_files(runner, params, reached)
        if files_processed == 0:
            if files_found > 0:
                _raise_all_files_failed(
                    params.action_name, files_found, params.upstream_data_dirs, errors
                )
            _found_no_input(runner, params)
        elif errors.action_fatal is not None:
            _raise_action_fatal(
                params.action_name, files_found, files_processed, params.upstream_data_dirs, errors
            )
        _forget_files_no_input_maps_to(
            runner, params, reached, input_lost=errors.left_input_unreached
        )
        return errors

    total_found = 0
    total_processed = 0
    all_errors = CollectedErrors()
    output_path = Path(params.output_directory)
    processed_relative_paths: set = set()

    for input_directory in params.upstream_data_dirs:
        input_path = Path(input_directory)
        if not input_path.exists():
            logger.warning("Upstream directory not found: %s", input_directory)
            continue

        found, processed, errors = process_directory_files(
            runner,
            input_path,
            output_path,
            input_directory,
            params,
            processed_relative_paths,
            reached,
        )
        total_found += found
        total_processed += processed
        all_errors.merge(errors)

    if total_processed == 0:
        if total_found > 0:
            _raise_all_files_failed(
                params.action_name, total_found, params.upstream_data_dirs, all_errors
            )
        _found_no_input(runner, params)
    elif all_errors.action_fatal is not None:
        _raise_action_fatal(
            params.action_name, total_found, total_processed, params.upstream_data_dirs, all_errors
        )
    _forget_files_no_input_maps_to(
        runner, params, reached, input_lost=all_errors.left_input_unreached
    )
    return all_errors
