"""Run tracking for the documentation system."""

import functools
import json
import logging
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import portalocker

from agent_actions.config.defaults import LockDefaults
from agent_actions.config.path_config import resolve_project_root
from agent_actions.llm.providers.usage_tracker import USAGE_FIELDS, totals
from agent_actions.utils.atomic_write import atomic_text_write
from agent_actions.utils.constants import DEFAULT_ACTION_KIND

logger = logging.getLogger(__name__)

# The skip_reason of an action a run did not run because an earlier run completed it.
KEPT_FROM_EARLIER_RUN = "already completed"

# The error of a run whose process was killed, or whose machine stopped.
CUT_OFF = "The run was cut off: its process ended before the run did."


def _empty_runs_data(*, extended: bool = False) -> dict[str, Any]:
    """Create empty runs data structure, optionally with workflow_metrics fields."""
    runs: dict[str, Any] = {
        "metadata": {"generated_at": datetime.now(UTC).isoformat(), "total_runs": 0},
        "executions": [],
    }
    if extended:
        runs["metadata"]["schema_version"] = "1.0"
        runs["workflow_metrics"] = {}
    return runs


def retry(
    max_attempts: int = 3,
    backoff: float = 2.0,
    exceptions: tuple[type[Exception], ...] = (Exception,),
):
    """Simple retry decorator for file locking operations."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for attempt in range(max_attempts):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt < max_attempts - 1:
                        time.sleep(backoff * (attempt + 1))
            if last_exception is None:
                raise RuntimeError("retry exhausted without capturing an exception")
            raise last_exception

        return wrapper

    return decorator


@dataclass
class ActionCompleteConfig:
    """Configuration for recording action completion."""

    run_id: str
    action_name: str
    status: str
    duration_seconds: float
    files_processed: int = 0
    skip_reason: str | None = None
    error: str | None = None
    # The kind it runs as, for an action skipped before its start was recorded.
    action_type: str | None = None


@dataclass(frozen=True)
class KeptAction:
    """An action a run keeps from an earlier run, with its runs.json kind and status."""

    action_name: str
    action_type: str
    status: str


# The run counter of each status an action entry ends in; a running action is in none.
_COUNTER_OF_STATUS = {
    "success": "successful_actions",
    "partial": "partial_actions",
    "failed": "failed_actions",
    "skipped": "skipped_actions",
}


def _count_actions(run: dict[str, Any]) -> None:
    """Set the run counters from the status of each action entry.

    Counted again, not added to: an action that runs again in the run (a batch action whose
    input changed while its batch was out) counts once, from its last status.
    """
    counts = dict.fromkeys(_COUNTER_OF_STATUS.values(), 0)
    for entry in run.get("actions", {}).values():
        counter = _COUNTER_OF_STATUS.get(entry.get("status"))
        if counter is not None:
            counts[counter] += 1
    run.update(counts)


def _action_entry(action_type: str | None, action_config: dict[str, Any]) -> dict[str, Any]:
    """A runs.json entry for an action that starts now."""
    entry: dict[str, Any] = {
        "status": "running",
        "started_at": datetime.now(UTC).isoformat(),
        "ended_at": None,
        "duration_seconds": 0,
        "type": action_type,
    }
    if action_type == DEFAULT_ACTION_KIND:
        entry["vendor"] = action_config.get("model_vendor")
        entry["model"] = action_config.get("model_name")
    elif action_type == "tool":
        entry["impl"] = action_config.get("model_name")
    return entry


class RunTracker:
    """Track workflow execution runs for documentation."""

    def __init__(self, artefact_dir: Path | None = None, project_root: Path | None = None):
        """Initialize run tracker."""
        self.artefact_dir = artefact_dir or resolve_project_root(project_root) / "artefact"
        self.runs_file = self.artefact_dir / "runs.json"

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold the history's lock: a file of its own, as each write replaces runs.json."""
        self.artefact_dir.mkdir(parents=True, exist_ok=True)
        give_up = time.monotonic() + LockDefaults.ATOMIC_LOCK_TIMEOUT_SECONDS
        # The end of `with open` frees the lock, also when Ctrl-C or SIGTERM comes the moment
        # it is taken or given back. portalocker.Lock then keeps it, and the end of the run
        # waits for it.
        with open(self.artefact_dir / ".runs.lock", "a", encoding="utf-8") as held:
            while True:
                try:
                    portalocker.lock(held, portalocker.LOCK_EX | portalocker.LOCK_NB)
                    break
                except portalocker.exceptions.LockException:
                    if time.monotonic() >= give_up:
                        raise
                    time.sleep(0.1)
            yield

    def _load(self, *, context: str) -> dict[str, Any]:
        """The run history; an empty one, with a warning that names *context*, when the file
        is gone or holds no JSON. One that cannot be opened raises: its runs may be whole."""
        try:
            data: dict[str, Any] = json.loads(self.runs_file.read_text(encoding="utf-8"))
            return data
        except (FileNotFoundError, ValueError):
            logger.warning("runs.json is empty or corrupted; resetting (%s)", context)
            runs_data = _empty_runs_data(extended=True)
            self._save(runs_data)
            return runs_data

    def _save(self, runs_data: dict[str, Any]) -> None:
        atomic_text_write(self.runs_file, json.dumps(runs_data, indent=2))

    def _calculate_duration(self, started_at: str, ended_at: str) -> float:
        """Calculate duration between timestamps."""
        try:
            start = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            end = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
            return (end - start).total_seconds()
        except (ValueError, AttributeError):
            return 0

    def _end_cut_off_runs(
        self, runs_data: dict[str, Any], workflow_id: str, run_id: str | None
    ) -> None:
        """Fail the workflow's other runs that still read as running: the caller holds the
        workflow's run lock, so the process of each has ended without a word."""
        for run in runs_data["executions"]:
            if (
                run["workflow_id"] != workflow_id
                or run["id"] == run_id
                or run["status"] != "running"
            ):
                continue
            now = datetime.now(UTC).isoformat()
            run.update(status="FAILED", ended_at=now, error_message=CUT_OFF)
            for action in run.get("actions", {}).values():
                if action["status"] == "running":
                    action.update(status="failed", ended_at=now, error=CUT_OFF)
            _count_actions(run)

    def start_workflow_run(
        self,
        *,
        workflow_id: str,
        workflow_name: str,
        actions_total: int,
        label: str | None = None,
    ) -> str:
        """Start tracking a new workflow run with action-level metrics."""
        try:
            with self._locked():
                runs_data = (
                    self._load(context=f"cannot read the runs before this one of {workflow_name}")
                    if self.runs_file.exists()
                    else _empty_runs_data(extended=True)
                )

                if "workflow_metrics" not in runs_data:
                    runs_data["workflow_metrics"] = {}

                run_id = f"run_{workflow_id}_{uuid.uuid4().hex[:8]}"
                self._end_cut_off_runs(runs_data, workflow_id, run_id)

                run_record: dict[str, Any] = {
                    "id": run_id,
                    "workflow_id": workflow_id,
                    "workflow_name": workflow_name,
                    "status": "running",
                    "started_at": datetime.now(UTC).isoformat(),
                    "ended_at": None,
                    "duration_seconds": 0,
                    "total_actions": actions_total,
                    "successful_actions": 0,
                    "partial_actions": 0,
                    "failed_actions": 0,
                    "skipped_actions": 0,
                    "total_tokens": 0,
                    "usage": dict.fromkeys(USAGE_FIELDS, 0),
                    "error_message": None,
                    "actions": {},
                }
                if label is not None:
                    run_record["label"] = label

                runs_data["executions"].insert(0, run_record)
                runs_data["executions"] = runs_data["executions"][:100]

                runs_data["metadata"]["generated_at"] = datetime.now(UTC).isoformat()
                runs_data["metadata"]["total_runs"] = len(runs_data["executions"])

                self._save(runs_data)

        except portalocker.exceptions.LockException:
            logger.warning("Could not acquire lock on %s within timeout", self.runs_file)
            raise

        return run_id

    @retry(max_attempts=3, backoff=2.0, exceptions=(portalocker.exceptions.LockException,))
    def record_action_start(
        self, *, run_id: str, action_name: str, action_type: str, action_config: dict[str, Any]
    ) -> None:
        """Record when an action starts executing."""
        with self._locked():
            runs_data = self._load(context=f"cannot record action start for {action_name}")

            for run in runs_data["executions"]:
                if run["id"] == run_id:
                    run.setdefault("actions", {})[action_name] = _action_entry(
                        action_type, action_config
                    )
                    _count_actions(run)

                    self._save(runs_data)
                    return

            return

    @retry(max_attempts=3, backoff=2.0, exceptions=(portalocker.exceptions.LockException,))
    def record_action_complete(self, *, config: ActionCompleteConfig) -> None:
        """Record when an action completes."""
        with self._locked():
            runs_data = self._load(
                context=f"cannot record action complete for {config.action_name}"
            )

            for run in runs_data["executions"]:
                if run["id"] == config.run_id:
                    self._update_action_entry(run, config)
                    _count_actions(run)

                    self._save(runs_data)
                    return

            return

    def _update_action_entry(self, run: dict[str, Any], config: ActionCompleteConfig) -> None:
        """Update action entry in run data.

        An action skipped before it started (an upstream failure, a guard) gets its entry
        here, so the run lists every action its counters count.
        """
        actions = run.setdefault("actions", {})
        if config.action_name not in actions:
            actions[config.action_name] = _action_entry(config.action_type, {})

        action_entry = actions[config.action_name]
        action_entry["status"] = config.status
        action_entry["ended_at"] = datetime.now(UTC).isoformat()
        action_entry["duration_seconds"] = config.duration_seconds

        if config.files_processed > 0:
            action_entry["files_processed"] = config.files_processed

        if config.skip_reason:
            action_entry["skip_reason"] = config.skip_reason

        if config.error:
            action_entry["error"] = config.error

    @retry(max_attempts=3, backoff=2.0, exceptions=(portalocker.exceptions.LockException,))
    def record_action_usage(
        self,
        *,
        run_id: str,
        action_name: str,
        usage: dict[str, Any],
        tokens: dict[str, int] | None,
    ) -> None:
        """Set what the action's model calls used in the run, and the run's totals from every
        action's.

        *usage* replaces what the run held for the action, so the caller passes the
        action's whole sum each time. ``total_tokens`` and the run's ``usage`` are
        recomputed from the actions rather than added to.
        """
        with self._locked():
            runs_data = self._load(context=f"cannot record the usage of {action_name}")

            for run in runs_data["executions"]:
                if run["id"] != run_id or action_name not in run.get("actions", {}):
                    continue
                action_entry = run["actions"][action_name]
                action_entry["usage"] = usage
                if tokens:
                    action_entry["tokens"] = tokens
                entries = list(run["actions"].values())
                run["usage"] = totals(entry.get("usage") or {} for entry in entries)
                run["total_tokens"] = sum(
                    (entry.get("tokens") or {}).get("total_tokens", 0) for entry in entries
                )

                self._save(runs_data)
                return

    @retry(max_attempts=3, backoff=2.0, exceptions=(portalocker.exceptions.LockException,))
    def record_actions_kept(self, *, run_id: str, entries: Sequence[KeptAction]) -> None:
        """Record, in one write, actions the run keeps because an earlier run completed them.

        Each gets ``skip_reason`` ``KEPT_FROM_EARLIER_RUN`` and the status a run of it records,
        which moves the counters the same way: ``success`` counts in ``successful_actions``,
        ``partial`` (completed with failed records) in ``partial_actions``. An action the run
        already lists keeps its entry. No entry names a model or function: the run called none
        for it.
        """
        if not entries:
            return
        with self._locked():
            runs_data = self._load(context="cannot record kept actions")

            for run in runs_data["executions"]:
                if run["id"] != run_id:
                    continue
                actions = run.setdefault("actions", {})
                now = datetime.now(UTC).isoformat()
                new = [kept for kept in entries if kept.action_name not in actions]
                for kept in new:
                    actions[kept.action_name] = {
                        "status": kept.status,
                        "started_at": now,
                        "ended_at": now,
                        "duration_seconds": 0,
                        "type": kept.action_type,
                        "skip_reason": KEPT_FROM_EARLIER_RUN,
                    }

                if new:
                    _count_actions(run)
                    self._save(runs_data)
                return

    @retry(max_attempts=3, backoff=2.0, exceptions=(portalocker.exceptions.LockException,))
    def finalize_workflow_run(
        self, *, run_id: str, status: str, error_message: str | None = None
    ) -> None:
        """Finalize workflow run when it completes or fails."""
        with self._locked():
            runs_data = self._load(context=f"cannot finalize run {run_id}")

            for run in runs_data["executions"]:
                if run["id"] == run_id:
                    run["status"] = status
                    run["ended_at"] = datetime.now(UTC).isoformat()
                    run["duration_seconds"] = self._calculate_duration(
                        run["started_at"], run["ended_at"]
                    )

                    if error_message:
                        run["error_message"] = error_message

                    runs_data["workflow_metrics"] = self._calculate_workflow_metrics(runs_data)

                    self._save(runs_data)
                    return

            return

    def _calculate_workflow_metrics(self, runs_data: dict[str, Any]) -> dict[str, Any]:
        """Calculate aggregate metrics per workflow."""
        metrics: dict[str, dict[str, Any]] = {}

        for run in runs_data["executions"]:
            wf_id = run["workflow_id"]

            if wf_id not in metrics:
                metrics[wf_id] = {
                    "total_runs": 0,
                    "successful_runs": 0,
                    "failed_runs": 0,
                    "total_duration": 0,
                    "total_tokens": 0,
                }

            metrics[wf_id]["total_runs"] += 1

            status_lower = run["status"].lower() if isinstance(run["status"], str) else ""
            if status_lower == "success":
                metrics[wf_id]["successful_runs"] += 1
            elif status_lower == "failed":
                metrics[wf_id]["failed_runs"] += 1

            metrics[wf_id]["total_duration"] += run.get("duration_seconds", 0)
            metrics[wf_id]["total_tokens"] += run.get("total_tokens", 0)

        for _wf_id, data in metrics.items():
            total_runs = data["total_runs"]
            if total_runs > 0:
                data["success_rate"] = data["successful_runs"] / total_runs
                data["avg_duration_seconds"] = data["total_duration"] / total_runs
            else:
                data["success_rate"] = 0
                data["avg_duration_seconds"] = 0

            del data["total_duration"]

        return metrics
