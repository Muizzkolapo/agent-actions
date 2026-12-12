#!/usr/bin/env python3
"""Reset workflow state.

Default (soft reset): removes .agent_status.json so the next run re-drives the
workflow, while keeping source data and the SQLite store intact. Records already
completed in the store are carried forward, not regenerated — use --full for a
true from-scratch rebuild.

--full: wipes target/, everything in store/ but the run lock file,
.agent_status.json and sandbox/ (the output of `agac run --sandbox`), then
recreates target/, and reclaims what a provider recorded locally under .agac/ about this
workflow's batches, since the store being removed is what names them. It holds the
run lock `agac run` takes, so it exits 75 while a run is in progress (without
the framework and without fcntl, as on Windows, it can only warn).

Usage:
  python reset_workflow.py <workflow> [--full]

Self-locates the project root by walking up looking for agent_actions.yml.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def find_project_root(start: Path) -> Path:
    for d in [start, *start.parents]:
        if (d / "agent_actions.yml").is_file():
            return d
    sys.exit("error: agent_actions.yml not found in current directory or any parent")


def remove(p: Path) -> None:
    if p.is_dir():
        shutil.rmtree(p)
    elif p.exists():
        p.unlink()


def lock_file(base: Path, workflow: str) -> Path:
    return base / "store" / f"{workflow}.db.lock"


def clear_store(store: Path, keep: Path) -> None:
    """Remove everything in *store* but the run lock file this reset holds.

    Deleting the held file would let a run lock a new one beside it, and Windows
    refuses to delete a file held open.
    """
    if not store.is_dir():
        return
    for child in store.iterdir():
        if child != keep:
            remove(child)


# EX_TEMPFAIL, as `agac` exits when the run lock refuses a command.
EXIT_RUN_IN_PROGRESS = 75


def _refused(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(EXIT_RUN_IN_PROGRESS)


@contextmanager
def held_run_lock(base: Path, workflow: str) -> Iterator[None]:
    """Hold the lock `agac run` takes for the reset, or exit while a run holds it.

    It is an advisory lock on store/<workflow>.db.lock: agac's own module where the
    framework imports, else the same flock the operating system gives it. Taken
    even with no store yet, so a run cannot start between this check and the wipe.
    """
    path = lock_file(base, workflow)
    try:
        from agent_actions.errors import RunInProgressError
        from agent_actions.storage.run_lock import hold_run_lock
    except ImportError:
        pass
    else:
        try:
            with hold_run_lock(base, workflow):
                yield
        except RunInProgressError as exc:
            _refused(str(exc))
        return
    try:
        import fcntl
    except ImportError:
        print(
            "warning: cannot check for a run in progress here; make sure none is.",
            file=sys.stderr,
        )
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            _refused(
                f"Another run of workflow '{workflow}' is in progress. "
                "Wait for it to finish or stop it, then reset again."
            )
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def release_batch_records(root: Path, base: Path, workflow: str) -> bool:
    """Reclaim what a provider recorded locally about this workflow's batches.

    The store about to go holds the registry, and the registry is what names a
    batch: afterwards nothing can find these records, and each holds the payload
    its batch was submitted with. False says the store has to stay.

    Without the framework this cannot reclaim anything, but it can still see
    whether there is anything to lose: records live at a fixed path and only a
    submit creates it. Nothing there, nothing to keep the store for.
    """
    if not (base / "store").is_dir():
        return True
    released = True
    try:
        from agent_actions.config.paths import PathManager
        from agent_actions.config.sandbox import sandbox_mode, store_file
        from agent_actions.errors.configuration import StoreFormatError
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
        from agent_actions.llm.providers.local_batch_records import (
            discard_partial_batch_records,
            release_local_batch_record,
        )
        from agent_actions.storage import get_storage_backend
        from agent_actions.utils.path_utils import set_path_manager
    except ImportError:
        # `SKILL.md` tells users to run this with a plain `python3`, where the
        # framework is usually not importable — the documented path, so refusing
        # the wipe outright would make --full quietly mean something narrower.
        if not any(root.glob(".agac/batch_state/*.json")):
            return True
        print(
            f"warning: agent_actions is not importable, so this cannot reclaim what a "
            f"provider recorded locally about {workflow}'s batches, and the store it is "
            f"about to remove is what names them. Keeping store/. Run "
            f"`agac clean -w {workflow} --all` with the project's interpreter instead, "
            f"or re-run this with that interpreter.",
            file=sys.stderr,
        )
        return False
    except Exception as e:  # noqa: BLE001 - reported, and the store then stays
        print(f"warning: could not load the reclaimer ({e}).", file=sys.stderr)
        return False

    try:
        set_path_manager(PathManager(project_root=root))
        discard_partial_batch_records()
    except Exception as e:  # noqa: BLE001 - reported, and the store then stays
        print(
            f"warning: could not reclaim what a provider recorded locally ({e}).",
            file=sys.stderr,
        )
        return False
    # The real store and the sandbox store each name their own batches.
    for in_sandbox in (False, True):
        with sandbox_mode(in_sandbox):
            db_path = store_file(base, workflow)
            # Opening a store that is not there would create it.
            if not db_path.exists():
                continue
            try:
                backend = get_storage_backend(
                    workflow_path=str(base.parent), workflow_name=workflow
                )
                try:
                    backend.initialize()
                    for action_name in BatchRegistryManager.list_action_names(backend):
                        for batch_id in BatchRegistryManager.batch_ids(backend, action_name):
                            released = release_local_batch_record(batch_id) and released
                finally:
                    backend.close()
            except StoreFormatError:
                # This version cannot read the store, so nothing can name its batches.
                print(
                    f"warning: the store {db_path.name} for {workflow} uses another storage "
                    f"format, so the batches it names cannot be reclaimed. Removing it.",
                    file=sys.stderr,
                )
            except Exception as e:  # noqa: BLE001 - reported, and the store then stays
                print(
                    f"warning: could not reclaim what a provider recorded locally ({e}).",
                    file=sys.stderr,
                )
                return False
    return released


def _full_reset(root: Path, base: Path, workflow: str, status: Path, had_store: bool) -> None:
    print(
        f"Full reset: wiping store, target, sandbox output and status under {base}, "
        "and reclaiming this workflow's local batch records"
    )
    # The store is what names these batches. Removing it over a record that
    # would not go puts that payload out of reach of every command. With no store
    # before the lock created its folder, there is nothing to name.
    reclaimed = release_batch_records(root, base, workflow) if had_store else True
    if not reclaimed:
        print("Keeping store/: it is what names the batches whose records stayed.")
    remove(base / "target")
    # Only a store that was there before the lock: one a run made since has not been
    # read for the batches it names.
    if reclaimed and had_store:
        clear_store(base / "store", lock_file(base, workflow))
    remove(status)
    remove(base / "sandbox")
    (base / "target").mkdir(parents=True, exist_ok=True)
    print("Done.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow")
    parser.add_argument(
        "--full",
        action="store_true",
        help="wipe all agent_io state and reclaim this workflow's local batch records",
    )
    args = parser.parse_args()

    root = find_project_root(Path.cwd())
    base = root / "agent_workflow" / args.workflow / "agent_io"
    if not base.exists():
        sys.exit(f"error: {base} not found")

    status = base / ".agent_status.json"

    if args.full:
        store, lock = base / "store", lock_file(base, args.workflow)
        # A store holding only the lock file names no batch.
        had_store = store.is_dir() and list(store.iterdir()) != [lock]
        with held_run_lock(base, args.workflow):
            _full_reset(root, base, args.workflow, status, had_store)
    else:
        print(f"Soft reset: clearing {status} (keeps DB)")
        remove(status)
        print(
            f"Done. Run `agac run -w {args.workflow} -u tools` to re-drive the workflow "
            "(completed records carry forward; use --full to regenerate everything)."
        )


if __name__ == "__main__":
    main()
