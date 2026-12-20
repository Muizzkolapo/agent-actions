"""Data-oriented scan functions: prompts, schemas, workflow DBs, runs, logs."""

import json
import logging
import re
import sqlite3
from collections import deque
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from agent_actions.config.defaults import DocsDefaults
from agent_actions.config.sandbox import is_sandbox_store
from agent_actions.errors import ConfigValidationError, SchemaValidationError
from agent_actions.errors.configuration import StoreFormatError
from agent_actions.output.response.loader import SchemaLoader
from agent_actions.prompt.handler import PromptLoader
from agent_actions.utils.file_handler import find_project_dirs

from ..parser import extract_fields_for_docs

logger = logging.getLogger(__name__)

EVENT_TAIL_LIMIT = DocsDefaults.EVENT_TAIL_LIMIT
EVENT_PROBLEM_LIMIT = DocsDefaults.EVENT_PROBLEM_LIMIT
PROBLEM_LEVELS = ("warn", "error")


def scan_prompts(project_root: Path) -> dict[str, Any]:
    """Scan project directory for prompt files in prompt_store/."""
    prompts: dict[str, Any] = {}

    # Pattern to match {prompt name} ... {end_prompt} — unified with prompt.handler.PROMPT_PATTERN
    prompt_pattern = re.compile(r"\{prompt\s+([\w.]+)\}(.*?)\{end_prompt\}", re.DOTALL)

    for md_file in PromptLoader.discover_prompt_files(project_root):
        try:
            content = md_file.read_text()
        except (OSError, UnicodeDecodeError) as e:
            logger.warning("Skipping unreadable prompt file %s: %s", md_file, e)
            continue

        # Find all prompts in this file
        for match in prompt_pattern.finditer(content):
            prompt_name = match.group(1)
            prompt_content = match.group(2).strip()

            # Calculate line numbers
            content_before = content[: match.start()]
            line_start = content_before.count("\n") + 1
            line_end = line_start + prompt_content.count("\n")

            prompts[prompt_name] = {
                "id": prompt_name,
                "name": prompt_name,
                "content": prompt_content,
                "source_file": str(md_file),
                "source_file_name": md_file.name,
                "line_start": line_start,
                "line_end": line_end,
                "length": len(prompt_content),
            }

    return prompts


def scan_schemas(project_root: Path) -> dict[str, Any]:
    """Scan project directory for schema YAML files."""
    schemas: dict[str, Any] = {}
    try:
        all_schema_files = SchemaLoader.discover_schema_files(project_root)
    except (ConfigValidationError, OSError):
        return schemas  # No schema_path configured — no schemas to scan

    for schema_name, yml_file in all_schema_files.items():
        try:
            raw_schema = SchemaLoader.load_schema(schema_name, project_root=project_root)
        except SchemaValidationError as e:
            # Ambiguous name — docs cannot know which file the user means.
            logger.warning("Skipping ambiguous schema name '%s': %s", schema_name, e)
            continue
        except (FileNotFoundError, OSError, UnicodeDecodeError) as e:
            logger.warning("Skipping unreadable schema file %s: %s", yml_file, e)
            continue

        fields = extract_fields_for_docs(raw_schema)
        schema_type = raw_schema.get("type", "object")
        if "fields" in raw_schema:
            schema_type = "object"  # Unified format

        schemas[schema_name] = {
            "id": schema_name,
            "name": raw_schema.get("name", schema_name),
            "type": schema_type,
            "source_file": str(yml_file),
            "source_file_name": yml_file.name,
            "fields": fields,
            "field_count": len(fields),
        }

    return schemas


def scan_workflow_data(project_root: Path) -> dict[str, Any]:
    """Scan project for SQLite target databases and export preview data."""
    from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

    workflow_data = {}
    artefact_dir = project_root / "artefact"

    for agent_io_dir in sorted(
        find_project_dirs(project_root, lambda n: n.startswith("agent_io")),
        key=lambda p: p.name,
    ):
        if not agent_io_dir.is_dir() or not agent_io_dir.name.startswith("agent_io"):
            continue
        if artefact_dir in agent_io_dir.parents or agent_io_dir == artefact_dir:
            continue

        store_dir = agent_io_dir / "store"
        if not store_dir.exists():
            continue

        for db_file in store_dir.glob("*.db"):
            if is_sandbox_store(db_file):
                continue
            workflow_name = db_file.stem

            try:
                backend = SQLiteBackend.create_readonly(db_file)
                try:
                    data = backend.scan_data()
                    if data is not None:
                        workflow_data[workflow_name] = data
                finally:
                    backend.close()
            except (OSError, sqlite3.Error, StoreFormatError) as e:
                logger.warning("Failed to scan workflow DB %s: %s", db_file, e, exc_info=True)

    return workflow_data


def scan_runs(project_root: Path) -> dict[str, Any]:
    """Scan project directory for workflow run data and execution metrics."""
    import json

    runs_data = {}

    # Find all agent_io directories
    for agent_io_dir in sorted(
        find_project_dirs(project_root, lambda n: n.startswith("agent_io")),
        key=lambda p: p.name,
    ):
        if not agent_io_dir.is_dir() or not agent_io_dir.name.startswith("agent_io"):
            continue
        # Skip if inside artefact directory
        artefact_dir = project_root / "artefact"
        if artefact_dir in agent_io_dir.parents or agent_io_dir == artefact_dir:
            continue

        # Extract workflow name from path (parent of agent_io is workflow dir)
        workflow_dir = agent_io_dir.parent
        # Get the workflow name from agent_config if possible
        agent_config_dir = workflow_dir / "agent_config"
        workflow_name = None
        if agent_config_dir.exists():
            yml_files = list(agent_config_dir.glob("*.yml"))
            if yml_files:
                workflow_name = yml_files[0].stem

        is_workflow = workflow_name is not None
        if not workflow_name:
            workflow_name = workflow_dir.name

        logs_dir = agent_io_dir / "logs"
        target_dir = agent_io_dir / "target"

        # Load run_results.json for latest run metadata
        run_results_path = logs_dir / "run_results.json"
        if not run_results_path.exists():
            run_results_path = target_dir / "run_results.json"
        latest_run = None
        if run_results_path.exists():
            try:
                with open(run_results_path, encoding="utf-8") as f:
                    latest_run = json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.debug("Failed to load run_results %s: %s", run_results_path, e)

        # Load events.json for detailed execution data
        events_path = logs_dir / "events.json"
        # A run killed before its first flush leaves the logs it rotated, but no events.json.
        earlier = _rotated_event_logs(events_path)
        if not events_path.exists() and not earlier:
            events_path = target_dir / "events.json"
        action_metrics: dict[str, Any] = {}
        runtime_warnings: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        level_counts: dict[str, int] = {}
        if events_path.exists() or earlier:
            try:
                run_events = extract_run_events(events_path, earlier)
                action_metrics = run_events.action_metrics
                runtime_warnings = run_events.runtime_warnings
                events = run_events.events
                level_counts = run_events.level_counts
            except (OSError, ValueError, KeyError) as e:
                logger.warning(
                    "Failed to extract run events from %s: %s",
                    events_path,
                    e,
                    exc_info=True,
                )

        # Load .manifest.json for execution plan and per-action status
        manifest_path = logs_dir / ".manifest.json"
        if not manifest_path.exists():
            manifest_path = target_dir / ".manifest.json"
        manifest_data = None
        if manifest_path.exists():
            try:
                with open(manifest_path, encoding="utf-8") as f:
                    manifest_data = json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.debug("Failed to load manifest %s: %s", manifest_path, e)

        runs_data[workflow_name] = {
            "workflow_name": workflow_name,
            "latest_run": latest_run,
            "action_metrics": action_metrics,
            "runtime_warnings": runtime_warnings,
            "events": events,
            "level_counts": level_counts,
            "manifest": manifest_data,
            "run_results_path": str(run_results_path) if run_results_path.exists() else None,
            "events_path": str(events_path) if events_path.exists() else None,
            "manifest_path": str(manifest_path) if manifest_path.exists() else None,
            "is_workflow": is_workflow,
        }

    return runs_data


def _is_usable(event: Any) -> bool:
    """A row whose meta or data is not an object crashes every reader of it."""
    return (
        isinstance(event, dict)
        and isinstance(event.get("meta", {}), dict)
        and isinstance(event.get("data", {}), dict)
    )


def _problem_windows() -> dict[str, deque[dict[str, Any]]]:
    """A budget per problem level, never one shared between them.

    Warnings outrun errors by roughly 780:1 in a real log, so a shared budget is
    spent by warnings and the errors the page exists to show fall off the back
    of it.
    """
    return {level: deque(maxlen=EVENT_PROBLEM_LIMIT) for level in PROBLEM_LEVELS}


def _collect_window(
    tail: deque[dict[str, Any]],
    problems: dict[str, deque[dict[str, Any]]],
    levels: dict[str, int],
    seq: int,
    event: dict[str, Any],
) -> None:
    """Fold one row into the recency window, its problem window and the totals."""
    row = {**event, "seq": seq}
    tail.append(row)
    level = event.get("level")
    if isinstance(level, str):
        levels[level] = levels.get(level, 0) + 1
        if level in problems:
            problems[level].append(row)


def _window(
    tail: deque[dict[str, Any]], problems: dict[str, deque[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Every window in one list, in file order, each row once."""
    by_seq = {row["seq"]: row for rows in problems.values() for row in rows}
    by_seq.update({row["seq"]: row for row in tail})
    return [by_seq[seq] for seq in sorted(by_seq)]


def _rotated_event_logs(events_path: Path) -> list[Path]:
    """The logs of earlier runs beside *events_path* (``events.1.json``, ...), oldest first."""
    pattern = re.compile(rf"{re.escape(events_path.stem)}\.(\d+)\.json")
    slots = []
    for path in events_path.parent.glob(f"{events_path.stem}.*.json"):
        match = pattern.fullmatch(path.name)
        if match:
            slots.append((int(match.group(1)), path))
    return [path for _, path in sorted(slots, reverse=True)]


def _collect_earlier_windows(
    paths: Sequence[Path],
    tail: deque[dict[str, Any]],
    problems: dict[str, deque[dict[str, Any]]],
    levels: dict[str, int],
) -> None:
    """Fold the logs of earlier runs, oldest first, into the windows and the totals.

    Their rows are numbered below zero, counting back from the first row of the
    current log, so the current log's rows keep the seq they would have alone.
    Each carries ``earlier_run: True``: the page shows it in Logs, but counts it
    in no workflow's or action's issues, which describe the latest run.
    """
    count = 0
    for path in paths:
        try:
            for event in _iter_events(path):
                _collect_window(tail, problems, levels, count, event)
                count += 1
        except OSError as e:
            logger.debug("Could not read earlier run events from %s: %s", path, e)
    for row in _window(tail, problems):
        row["seq"] -= count
        row["earlier_run"] = True


def _iter_events(path: Path) -> Iterator[dict[str, Any]]:
    """Yield parsed JSON objects from a JSONL file, skipping every other line.

    A line that parses to a list or a scalar is as malformed here as one that does
    not parse at all, and letting it through crashes the caller instead.
    """
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if _is_usable(event):
                yield event


def scan_logs(project_root: Path) -> dict[str, Any]:
    """Scan project directory for global CLI and validation logs."""
    logs_data: dict[str, Any] = {
        "events_path": None,
        "recent_invocations": [],
        "validation_errors": [],
        "validation_warnings": [],
        "events": [],
        "level_counts": {},
    }

    logs_dir = project_root / "logs"
    if not logs_dir.exists():
        return logs_data

    events_path = logs_dir / "events.json"
    if not events_path.exists():
        return logs_data

    logs_data["events_path"] = str(events_path)

    invocations: dict[str, dict[str, Any]] = {}
    tail: deque[dict[str, Any]] = deque(maxlen=EVENT_TAIL_LIMIT)
    problems = _problem_windows()
    levels: dict[str, int] = {}

    try:
        for seq, event in enumerate(_iter_events(events_path)):
            _collect_window(tail, problems, levels, seq, event)
            event_type = event.get("event_type")
            meta = event.get("meta", {})
            data = event.get("data", {})

            # Track invocations
            invocation_id = meta.get("invocation_id")
            if invocation_id and invocation_id not in invocations:
                invocations[invocation_id] = {
                    "invocation_id": invocation_id,
                    "timestamp": meta.get("timestamp"),
                    "workflow_name": meta.get("workflow_name"),
                    "command": None,
                }

            # Extract CLI command
            if event_type == "CLIArgumentParsingEvent":
                if invocation_id and invocation_id in invocations:
                    invocations[invocation_id]["command"] = data.get("command")

            # Collect validation errors
            if event_type == "ValidationErrorEvent":
                logs_data["validation_errors"].append(
                    {
                        "target": data.get("target"),
                        "error": data.get("error"),
                        "field": data.get("field"),
                        "timestamp": meta.get("timestamp"),
                    }
                )

            # Collect validation warnings
            if event_type == "ValidationWarningEvent":
                logs_data["validation_warnings"].append(
                    {
                        "target": data.get("target"),
                        "warning": data.get("warning"),
                        "field": data.get("field"),
                        "timestamp": meta.get("timestamp"),
                    }
                )

    except OSError as e:
        logger.debug("Could not read events log from %s: %s", events_path, e)

    # Outside the read: a log that fails partway has still told us about every
    # row it did yield, and discarding those leaves the page emptier than the
    # truth. Every projection, or the claim only holds for some of them.
    logs_data["events"] = _window(tail, problems)
    logs_data["level_counts"] = levels
    logs_data["recent_invocations"] = list(invocations.values())[-10:]

    return logs_data


class RunEvents(NamedTuple):
    """Projections read from one events.json in a single pass."""

    action_metrics: dict[str, Any]
    runtime_warnings: list[dict[str, Any]]
    events: list[dict[str, Any]]
    level_counts: dict[str, int]


def _collect_runtime_warning(event: dict[str, Any], warnings: list[dict[str, Any]]) -> None:
    """Append *event* to *warnings* when it is a warn/error-level LogEvent.

    These are operational warnings emitted during workflow execution
    (e.g., "All N records filtered by guard") that the docs site should
    surface alongside static validation events. Events describing framework
    internals are skipped: this page serves the same reader as the console.
    """
    level = event.get("level")
    if level not in ("warn", "error"):
        return

    if event.get("diagnostic"):
        return

    meta = event.get("meta", {})
    warnings.append(
        {
            "level": level,
            "message": event.get("message", ""),
            "action_name": meta.get("action_name"),
            "timestamp": meta.get("timestamp"),
            "event_type": event.get("event_type"),
            "code": event.get("code"),
        }
    )


def _collect_action_metrics(event: dict[str, Any], action_metrics: dict[str, Any]) -> None:
    """Fold one event into the per-action metrics accumulator."""
    event_type = event.get("event_type")
    meta = event.get("meta", {})
    data = event.get("data", {})
    agent_name = meta.get("action_name") or data.get("action_name")

    if not agent_name:
        return

    if agent_name not in action_metrics:
        action_metrics[agent_name] = {
            "execution_time": None,
            "tokens": {},
            "record_count": 0,
            "success_count": 0,
            "failed_count": 0,
            "filtered_count": 0,
            "skipped_count": 0,
            "exhausted_count": 0,
            "latency_ms": 0.0,
            "llm_request_count": 0,
            "provider": None,
            "model": None,
            "cache_miss_count": 0,
            # Per-file counts, keyed by the file each event names -- summed into
            # the *_count fields and dropped once folding ends (extract_run_events).
            "_by_file": {},
        }

    # Extract from ActionCompleteEvent
    if event_type == "ActionCompleteEvent":
        action_metrics[agent_name]["execution_time"] = data.get("execution_time")
        action_metrics[agent_name]["record_count"] = data.get("record_count", 0)
        if data.get("tokens"):
            action_metrics[agent_name]["tokens"] = data["tokens"]

    # Extract from ResultCollectionCompleteEvent
    elif event_type == "ResultCollectionCompleteEvent":
        file_key = data.get("target_relative_path") or ""
        action_metrics[agent_name]["_by_file"][file_key] = {
            "success_count": data.get("total_success", 0),
            "failed_count": data.get("total_failed", 0),
            "filtered_count": data.get("total_filtered", 0),
            # A batch guard skip is collected as unprocessed, not skipped; count
            # it as skipped either way, kept apart from any other unprocessed
            # reason by its own field.
            "skipped_count": data.get("total_skipped", 0) + data.get("total_guard_skipped", 0),
            "exhausted_count": data.get("total_exhausted", 0),
        }

    # Extract from LLMResponseEvent for token counts, latency, provider
    elif event_type == "LLMResponseEvent":
        tokens = action_metrics[agent_name]["tokens"]
        tokens["prompt_tokens"] = tokens.get("prompt_tokens", 0) + data.get("prompt_tokens", 0)
        tokens["completion_tokens"] = tokens.get("completion_tokens", 0) + data.get(
            "completion_tokens", 0
        )
        # Accumulate latency for averaging later
        action_metrics[agent_name]["latency_ms"] += data.get("latency_ms", 0.0)
        action_metrics[agent_name]["llm_request_count"] += 1
        # Capture provider/model from first LLM event
        if action_metrics[agent_name]["provider"] is None:
            action_metrics[agent_name]["provider"] = data.get("provider") or None
            action_metrics[agent_name]["model"] = data.get("model") or None

    # Extract from CacheMissEvent
    elif event_type == "CacheMissEvent":
        action_metrics[agent_name]["cache_miss_count"] += 1


def extract_run_events(events_path: Path, earlier: Sequence[Path] = ()) -> RunEvents:
    """Read an events.json once, returning every projection the docs site needs.

    Event logs grow to hundreds of megabytes on an active project, so all three
    projections are folded from a single pass rather than a read each. Rows keep
    their `seq` — the position of the event among the parsed lines of the file —
    so a permalink to one event survives later appends, which a row index within
    the returned tail would not.

    *earlier* are the logs of earlier runs, oldest first. They add to the event
    window and the level totals, under the same budgets, so the errors of a failed
    run outlive the next run; their rows carry ``earlier_run: True``. Metrics and
    runtime warnings stay those of *events_path*, which may be missing.
    """
    action_metrics: dict[str, Any] = {}
    runtime_warnings: list[dict[str, Any]] = []
    tail: deque[dict[str, Any]] = deque(maxlen=EVENT_TAIL_LIMIT)
    problems = _problem_windows()
    levels: dict[str, int] = {}

    _collect_earlier_windows(earlier, tail, problems, levels)
    try:
        for seq, event in enumerate(_iter_events(events_path)):
            _collect_runtime_warning(event, runtime_warnings)
            _collect_action_metrics(event, action_metrics)
            _collect_window(tail, problems, levels, seq, event)
    except OSError as e:
        logger.debug("Could not read run events from %s: %s", events_path, e)

    # Post-process: convert accumulated latency to average per LLM request, and
    # sum each action's per-file ResultCollectionCompleteEvent counts now that
    # every event has been folded and the latest one for each file has won.
    for metrics in action_metrics.values():
        req_count = metrics.pop("llm_request_count", 0)
        if req_count > 0:
            metrics["latency_ms"] = round(metrics["latency_ms"] / req_count, 1)
        by_file = metrics.pop("_by_file", {})
        for file_counts in by_file.values():
            for key, value in file_counts.items():
                metrics[key] += value

    return RunEvents(action_metrics, runtime_warnings, _window(tail, problems), levels)
