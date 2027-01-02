"""Single action execution with batch support."""

import asyncio
import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, cast

from rich.console import Console

from agent_actions.config import sandbox
from agent_actions.config.types import ActionConfigDict, RunMode
from agent_actions.errors import (
    AgentActionsError,
    every_file_failed,
    get_error_detail,
    is_submission_refused,
    raised_by_exhaustion_policy,
    raised_by_terminal_failure,
)
from agent_actions.errors.processing import BatchEndedEarlyError, EmptyOutputError
from agent_actions.llm.batch.infrastructure.context import batch_output_name
from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
from agent_actions.llm.config.endpoints import project_endpoint
from agent_actions.llm.config.vendor import effective_run_mode, runs_in_batch
from agent_actions.llm.providers.generation_params import GENERATION_PARAMS
from agent_actions.llm.providers.local_batch_records import release_local_batch_record
from agent_actions.llm.providers.tools.builtin import (
    RETRIEVE,
    builtin_tool,
    first_knowledge_warning,
    knowledge_hash,
    register_corpus,
    retrieve_steps_of,
    runs_udf,
    searches_base,
    step_label,
)
from agent_actions.llm.providers.usage_tracker import (
    UsageLedger,
    accounting,
    prompt_and_completion,
    summarised,
)
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.logging.events import (
    ActionSkipEvent,
    BatchCompleteEvent,
)
from agent_actions.processing.run_counts import RunCounts, counting
from agent_actions.prompt.cache_point import without_cache_points
from agent_actions.record.elsewhere import gathers
from agent_actions.record.reasons import (
    ALL_VERSIONS_FILTERED,
    EVERY_INPUT_FAILED,
    GUARD_FILTERED_ALL,
    HALTED_ON_EXHAUSTED,
    NO_INPUT_FILES,
)
from agent_actions.storage.backend import (
    DISPOSITION_FAILED,
    DISPOSITION_FILTERED,
    DISPOSITION_PASSTHROUGH,
    DISPOSITION_SKIPPED,
    DISPOSITION_SUCCESS,
    DISPOSITION_UNPROCESSED,
    FAILURE_DISPOSITIONS,
    NODE_LEVEL_RECORD_ID,
)
from agent_actions.tooling.docs.run_tracker import ActionCompleteConfig, KeptAction
from agent_actions.utils.constants import DEFAULT_ACTION_KIND
from agent_actions.utils.limits import (
    resolve_file_limit,
    resolve_record_limit,
    slice_observation,
)
from agent_actions.utils.safe_format import get_error_chain
from agent_actions.utils.udf_management.registry import UDF_REGISTRY
from agent_actions.workflow.content import code_stamp, seed_stamp, suite_stamp
from agent_actions.workflow.managers.output import AllVersionsFilteredError
from agent_actions.workflow.managers.state import (
    ANSWERS_UNDER_MORE_THAN_ONE_CONFIG,
    COMPLETED_STATUSES,
    KEPT_ANSWERS_UNDER,
    ActionStatus,
)
from agent_actions.workflow.runner_file_processing import (
    NoInputFilesError,
    StagedInput,
    same_staged_file,
    same_staged_input,
    stored_ancestors,
)

if TYPE_CHECKING:
    from agent_actions.knowledge.action_corpus import CorpusIndex

logger = logging.getLogger(__name__)

# A reader in one of these only checks its batch on the next run, and reads no input.
_WAITING_ON_A_BATCH = frozenset({ActionStatus.BATCH_SUBMITTED, ActionStatus.CHECKING_BATCH})
_RESET_FROM_A_STOPPED_CHECK = frozenset(
    {ActionStatus.PENDING, ActionStatus.INTERRUPTED, ActionStatus.FAILED}
)

# Prefix used in skip_reason for cascade failures.  The renderer checks
# this prefix to distinguish "blocked by upstream" from "guard-filtered".
UPSTREAM_SKIP_PREFIX = "Upstream dependency"

# Reason string for WHERE-clause skip (action skipped, record unchanged).
WHERE_SKIP_REASON = "WHERE clause — action skipped"


def _tracked_kind(action_config: Mapping[str, Any]) -> str:
    """The kind runs.json records for an action: ``tool``, ``hitl`` or the LLM default."""
    kind = action_config.get("kind")
    return kind if kind in ("tool", "hitl") else DEFAULT_ACTION_KIND


def _tracked_status(status: ActionStatus) -> str:
    """The status runs.json records for an action in *status*."""
    if status == ActionStatus.SKIPPED:
        return "skipped"
    if status == ActionStatus.COMPLETED:
        return "success"
    if status == ActionStatus.FAILED:
        return "failed"
    return "partial"


# Keys that change which records an action and its readers receive.
ROUTING_KEYS = ("_sends_elsewhere", "_gathers", "_builtin")


def _compute_action_config_hash(
    action_config: ActionConfigDict,
) -> str:
    """Compute a deterministic hash of semantically-meaningful action config.

    Covers: prompt reference, schema reference, guard clause + behavior, and the
    routing keys (``ROUTING_KEYS``) the action sets (an empty map when it sets none).
    Cosmetic fields (description, tags) are excluded.

    NOT the model: ``_edits_since`` compares ``model_name``/``model_vendor`` against
    the stamps on their own, so a model change is named as a model edit.
    """
    raw_guard: Any = action_config.get("guard") or {}
    guard: dict[str, str] = (
        {"clause": raw_guard, "behavior": "skip"} if isinstance(raw_guard, str) else raw_guard
    )

    config: dict[str, Any] = action_config  # type: ignore[assignment]
    prompt = action_config.get("prompt", "")
    hash_input = {
        # A cache point changes how a request reaches the provider, not the text sent.
        "prompt": without_cache_points(prompt) if isinstance(prompt, str) else prompt,
        "schema": action_config.get("schema", ""),
        "guard_clause": guard.get("clause", ""),
        "guard_behavior": guard.get("behavior", ""),
        "routing": {key: config[key] for key in ROUTING_KEYS if config.get(key)},
    }

    serialized = json.dumps(hash_input, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


# Lists of field references: their order and repeats change nothing an action reads.
_SCOPE_LIST_DIRECTIVES = frozenset({"observe", "passthrough", "drop"})


def _digest(value: Any) -> str:
    serialized = json.dumps(value, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]


def _compute_context_scope_hash(action_config: ActionConfigDict) -> str:
    """A digest of what ``context_scope`` lets the action read.

    Apart from ``config_hash`` so that an edit names which part changed.
    """
    scope: Any = action_config.get("context_scope") or {}
    if not isinstance(scope, dict):
        return _digest(scope)
    return _digest(
        {
            key: sorted({json.dumps(ref, sort_keys=True, default=str) for ref in value})
            if key in _SCOPE_LIST_DIRECTIVES and isinstance(value, list)
            else value
            for key, value in scope.items()
        }
    )


def _compute_dependencies_hash(action_config: ActionConfigDict) -> str:
    """A digest of ``dependencies`` in declared order, the order a fan-in merges them in."""
    dependencies: Any = action_config.get("dependencies") or []
    if isinstance(dependencies, str):
        dependencies = [dependencies]
    return _digest(dependencies)


def _compute_schema_options_hash(action_config: ActionConfigDict) -> str:
    """A digest of a dispatched schema's ``schema_options``; empty for an action with none."""
    options: Any = action_config.get("schema_options")
    return _digest(list(options)) if options else ""


def _compute_generation_hash(action_config: ActionConfigDict) -> str:
    """A digest of the generation settings sent with each request; empty for a non-LLM action.

    A tool or hitl action inherits the workflow's settings without sending them.
    """
    if (action_config.get("kind") or DEFAULT_ACTION_KIND) != DEFAULT_ACTION_KIND:
        return ""
    cfg: dict[str, Any] = action_config  # type: ignore[assignment]
    return _digest({key: cfg[key] for key in GENERATION_PARAMS if cfg.get(key) is not None})


def _compute_udf_source_hash(action_config: ActionConfigDict) -> str | None:
    """A digest of the files its tool and its UDF guard were loaded from; "" with neither.

    None when one of them has not been loaded, so that its code is not compared at all.
    The whole file counts, so an edit to a helper beside the UDF is seen; a module the
    file imports is part of ``code_stamp``.
    """
    cfg: dict[str, Any] = action_config  # type: ignore[assignment]
    names = [cfg.get("conditional_clause")]
    if runs_udf(cfg):
        names.append(cfg.get("model_name"))
    digests: dict[str, str] = {}
    for name in filter(None, names):
        digest = (UDF_REGISTRY.get(str(name).lower()) or {}).get("source_digest")
        if digest is None:
            return None
        digests[str(name)] = digest
    return _digest(digests) if digests else ""


def _compute_output_settings_hash(action_config: ActionConfigDict) -> str:
    """A digest of the settings that shape what an answer is and how it is stored.

    The transport settings (timeout, retry, credential, prompt caching) are left out: they
    change how a request travels, not what it asks for. ``json_mode``, ``output_field`` and
    the run mode only for an LLM action, the only kind that reads them.
    """
    cfg: dict[str, Any] = action_config  # type: ignore[assignment]
    granularity = cfg.get("granularity")
    settings: dict[str, Any] = {
        "granularity": granularity.lower() if isinstance(granularity, str) else granularity,
        "on_empty": cfg.get("on_empty"),
        "expect": cfg.get("expect"),
    }
    if cfg.get("terminal"):
        # Only when set, so the digest of an action from before terminal actions is unchanged.
        settings["terminal"] = True
    if (cfg.get("kind") or DEFAULT_ACTION_KIND) == DEFAULT_ACTION_KIND:
        settings.update(
            json_mode=cfg.get("json_mode"),
            output_field=cfg.get("output_field"),
            run_mode=effective_run_mode(action_config).value,
        )
    return _digest(settings)


def _compute_endpoint_hash(action_config: ActionConfigDict) -> str:
    """A digest of where an LLM action's requests go; empty for any other kind."""
    if (action_config.get("kind") or DEFAULT_ACTION_KIND) != DEFAULT_ACTION_KIND:
        return ""
    endpoint = project_endpoint(str(action_config.get("model_vendor")))
    return _digest(
        {
            "base_url": action_config.get("base_url"),
            "endpoint_url": endpoint.url if endpoint is not None else None,
        }
    )


def _typed(value: Any) -> Any:
    """*value* in a form that JSON encodes the same for equal values and differently for any
    two a tool would tell apart: dict keys keep their type, a set is sorted, and a value JSON
    cannot hold is tagged with its type."""
    if isinstance(value, dict):
        pairs = [(_canonical(key), _typed(item)) for key, item in value.items()]
        return {"dict": sorted(pairs, key=lambda pair: pair[0])}
    if isinstance(value, (list, tuple)):
        return {type(value).__name__: [_typed(item) for item in value]}
    if isinstance(value, (set, frozenset)):
        return {type(value).__name__: sorted(_canonical(item) for item in value)}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return {type(value).__name__: str(value)}


def _canonical(value: Any) -> str:
    return json.dumps(_typed(value), sort_keys=True)


def _compute_args_hash(action_config: ActionConfigDict) -> str:
    """A digest of the keyword arguments a tool action passes its function; empty for none."""
    args = action_config.get("args")
    return _digest(_typed(args)) if args else ""


def _compute_knowledge_hash(action_config: ActionConfigDict) -> str | None:
    """The digest of the knowledge base a retrieve step searches; empty for any other action.

    None outside a run, which alone resolves knowledge bases, so a read-only load does not
    compare it. A step that searches an earlier action's records reports a change of them
    once it runs (``_note_action_corpus_change``), so it stamps nothing here.
    """
    spec = builtin_tool(action_config)  # type: ignore[arg-type]
    if spec is None or spec["tool"] != RETRIEVE or not searches_base(spec):
        return ""
    return knowledge_hash(spec)


KNOWLEDGE_EDIT = "knowledge base"
ARGS_EDIT = "tool arguments"
UDF_EDIT = "tool/guard code"
CODE_EDIT = "a file its code uses"
# Stamps added after stamps were first written: an older stamp lacks them, and an action
# that sets none of what they cover is not edited by that.
_LATER_STAMPS = frozenset({KNOWLEDGE_EDIT, ARGS_EDIT})

# What an action reads and how it is asked, each stamped under its own key and named
# by its label when an edit is logged.
_READS_STAMPS: tuple[tuple[str, str, Callable[[ActionConfigDict], str | None]], ...] = (
    ("context_scope_hash", "context scope", _compute_context_scope_hash),
    ("dependencies_hash", "dependencies", _compute_dependencies_hash),
    ("generation_hash", "generation settings", _compute_generation_hash),
    ("udf_source_hash", UDF_EDIT, _compute_udf_source_hash),
    ("schema_options_hash", "schema options", _compute_schema_options_hash),
    ("output_settings_hash", "output settings", _compute_output_settings_hash),
    ("endpoint_hash", "provider endpoint", _compute_endpoint_hash),
    ("knowledge_hash", KNOWLEDGE_EDIT, _compute_knowledge_hash),
    ("args_hash", ARGS_EDIT, _compute_args_hash),
    ("seed_hash", "seed data", seed_stamp),
    ("code_hash", CODE_EDIT, code_stamp),
    ("suite_hash", "rules of its suite", suite_stamp),
)
# A stamp from before these were written says nothing of the files, so it is no edit.
UNKNOWN_WHEN_MISSING = frozenset({"seed_hash", "code_hash", "suite_hash"})
_LATER_STAMP_KEYS = frozenset(key for key, label, _ in _READS_STAMPS if label in _LATER_STAMPS)


def _stored(stamp: dict[str, Any], key: str) -> Any:
    """*stamp*'s value under *key*. A stamp written before a later stamp existed holds the
    empty digest under it, the digest of an action that set none of what it covers; any
    other missing key reads as not computed (None)."""
    if key in stamp:
        return stamp[key]
    return "" if key in _LATER_STAMP_KEYS else None


def _as_record_count(value: Any) -> int | None:
    """*value* as a count of records, or None if it is not one.

    ``bool`` is not a count: it is an ``int`` to ``isinstance``, and a stamped
    ``True`` would otherwise read as one record processed.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value)


# Keys only a completion writes. An action whose stored details carry none of
# them has never completed, whatever its status reads: `agac retry` resets every
# action it re-runs to pending before the run starts, so a first completion and a
# repeat are indistinguishable by status alone.
_COMPLETION_STAMP_KEYS: frozenset[str] = frozenset(
    {
        "record_limit",
        "file_limit",
        "model_name",
        "model_vendor",
        "config_hash",
        "context_scope_hash",
        "dependencies_hash",
        "generation_hash",
        "udf_source_hash",
        "records_processed",
        "truncated",
        "staged_input",
    }
)

# Recorded beside the status when an action starts work: the config the records it then
# holds are answered under. The completion stamp says so only once it completes, and the
# startup reset needs it for an action that stopped partway.
ANSWERED_UNDER = "answered_under"

# The staged input as the work began. A file added while a run walks is not read by it,
# so the completion stamp takes this rather than what staging holds by then.
INPUT_AT_START = "staged_input_at_start"

# The limits of the run that first walked the input. A retry of an action that never
# completed walks no more of it, so its completion is stamped with these.
LIMITS_AT_START = "limits_at_start"

# Set on a completion that a retry made for an action that never completed. The limits it is
# stamped with may have held nothing back: no run walked all the input and counted it.
COMPLETED_BY_A_RETRY = "completed_by_a_retry"


MODEL_EDIT = "model"
CONFIG_EDIT = "action config (prompt/schema/guard/routing)"


def _edits_since(stamp: dict[str, Any], action_config: ActionConfigDict) -> list[str]:
    """What differs from the config *stamp* recorded, by label; empty when nothing does.

    Every stamp writer records each part, so a part the stamp lacks reads as edited. Of the
    ``_READS_STAMPS`` digests, one that was not or cannot now be computed (None: a tool not
    loaded) is not compared. The model and ``config_hash`` are compared as they are, None too.
    """
    edits: list[str] = []
    if any(
        key not in stamp or stamp[key] != action_config.get(key)
        for key in ("model_name", "model_vendor")
    ):
        edits.append(MODEL_EDIT)
    if "config_hash" not in stamp or stamp["config_hash"] != _compute_action_config_hash(
        action_config
    ):
        edits.append(CONFIG_EDIT)
    for key, label, compute in _READS_STAMPS:
        if key not in stamp:
            if key in UNKNOWN_WHEN_MISSING:
                continue
            if label not in _LATER_STAMPS or compute(action_config) != "":
                edits.append(label)
            continue
        stored, current = stamp[key], compute(action_config)
        if stored is not None and current is not None and stored != current:
            edits.append(label)
    if UDF_EDIT in edits and CODE_EDIT in edits:
        # The file of the tool is among them.
        edits.remove(CODE_EDIT)
    return edits


def _holds_a_completion_stamp(details: dict[str, Any]) -> bool:
    return not _COMPLETION_STAMP_KEYS.isdisjoint(details)


def edits_since_its_work_began(
    details: dict[str, Any], action_config: ActionConfigDict | None
) -> list[str] | None:
    """What differs from the config the action's records were answered under, by label.

    None when that is unknown: nothing was recorded when its work began, or it has no
    config now.
    """
    stamp = details.get(ANSWERED_UNDER)
    if not isinstance(stamp, dict) or stamp.get("config_hash") is None or action_config is None:
        return None
    return _edits_since(stamp, action_config)


def config_in_force(action_config: ActionConfigDict) -> dict[str, Any]:
    """The config *action_config* answers a record under, as ``answered_under`` records it."""
    cfg: dict[str, Any] = action_config  # type: ignore[assignment]
    return {
        "config_hash": _compute_action_config_hash(action_config),
        "model_name": cfg.get("model_name"),
        "model_vendor": cfg.get("model_vendor"),
        **{key: compute(action_config) for key, _, compute in _READS_STAMPS},
    }


def _limit_cannot_reach_the_records(details: dict[str, Any], record_limit: int | None) -> bool:
    """True when the stamp proves *record_limit* leaves the stored record set whole.

    Only an untruncated run proves it: it processed everything available, so a
    limit at or above that count drops nothing either. A stamp that cannot say
    reads as unknown and keeps the coarse behaviour.

    The count is summed across the action's files while the limit applies to
    each file separately, so a limit at or above the total is at or above every
    file's share — erring only towards re-running, never towards skipping.
    """
    if details.get("truncated") is not False:
        return False
    processed = _as_record_count(details.get("records_processed"))
    if processed is None:
        return False
    return record_limit is None or record_limit >= processed


def _lets_more_through(stored: int | None, limit: int | None) -> bool:
    return limit is None or (stored is not None and limit >= stored)


@dataclass
class ExecutorDependencies:
    """Dependencies for ActionExecutor."""

    action_runner: Any
    state_manager: Any
    skip_evaluator: Any
    batch_manager: Any
    output_manager: Any

    def __repr__(self):
        return (
            f"{self.__class__.__name__}("
            f"action_runner={self.action_runner.__class__.__name__}, "
            f"state_manager={self.state_manager.__class__.__name__})"
        )


@dataclass
class ExecutionMetrics:
    """Metrics from action execution."""

    duration: float = 0.0
    tokens: dict[str, int] | None = None
    model_vendor: str | None = None
    model_name: str | None = None
    files_processed: int = 0
    # Number of target records this specific execution wrote (after - before
    # snapshot). Stays at the default 0 for paths that don't write target
    # rows: batch_submitted (job still pending), WHERE-skip (no data written),
    # guard-all-filtered SKIPPED, FAILED, and cached completions discovered
    # by _check_prior_output (this execution didn't run the action).
    record_count: int = 0
    # Of record_count, the rows the action's guard skipped this execution: they
    # are stored as tombstones and counted as rows like any other.
    guard_skipped: int = 0
    # Records this execution shipped carrying a verdict whose overall_pass is false
    # (on_exhausted: return_last, repair: none). Stored as successes.
    checks_failed: int = 0
    # A built-in router's rows per case this execution.
    cases: dict[str, int] | None = None


@dataclass
class ActionRunParams:
    """Parameters for action execution."""

    action_name: str
    action_idx: int
    action_config: ActionConfigDict
    is_last_action: bool
    start_time: datetime


def _elapsed(params: ActionRunParams) -> float:
    return (datetime.now() - params.start_time).total_seconds()


@dataclass
class ActionExecutionResult:
    """Result of action execution."""

    success: bool
    output_folder: str | None = None
    status: ActionStatus = ActionStatus.COMPLETED
    error: Exception | None = None
    metrics: ExecutionMetrics = field(default_factory=ExecutionMetrics)

    def __post_init__(self) -> None:
        # Defensive: coerce None back to default if a caller passes metrics=None
        if self.metrics is None:  # type: ignore[comparison-overlap]  # defensive
            object.__setattr__(self, "metrics", ExecutionMetrics())  # type: ignore[unreachable]

    # Backward compatibility properties
    @property
    def duration(self) -> float:
        """Return duration from metrics."""
        return self.metrics.duration

    @property
    def tokens(self) -> dict[str, int] | None:
        """Return tokens from metrics."""
        return self.metrics.tokens

    @property
    def model_vendor(self) -> str | None:
        """Return model_vendor from metrics."""
        return self.metrics.model_vendor

    @property
    def model_name(self) -> str | None:
        """Return model_name from metrics."""
        return self.metrics.model_name

    @property
    def files_processed(self) -> int:
        """Return files_processed from metrics."""
        return self.metrics.files_processed

    # NOTE: no record_count property.  Callers must use result.metrics.record_count
    # directly — a property here added a second access path with no production
    # caller and obscured the source of truth.

    def __repr__(self):
        return (
            f"ActionExecutionResult(success={self.success}, "
            f"status={self.status}, duration={self.metrics.duration:.2f})"
        )


def _halt_marker(error: Exception) -> str | None:
    """HALTED_ON_EXHAUSTED if an ``on_exhausted: raise`` policy produced *error*.

    Every exhaustion site tags its exception with the policy; the chain is
    searched because file processing wraps it before it reaches here.
    """
    return HALTED_ON_EXHAUSTED if raised_by_exhaustion_policy(error) else None


def _failure_marker(error: Exception) -> str | None:
    """The node-level failure's detail: a halt, or a pass that failed every input file.

    Nothing for any other error, which may have stopped the action partway.
    """
    halt = _halt_marker(error)
    if halt is None and every_file_failed(error):
        return EVERY_INPUT_FAILED
    return halt


def _failed_as(storage_backend: Any, action_name: str, marker: str) -> bool:
    """True if *action_name*'s node-level failure carries *marker* as its detail."""
    if storage_backend is None:
        return False
    try:
        rows = storage_backend.get_disposition(
            action_name,
            record_id=NODE_LEVEL_RECORD_ID,
            disposition=DISPOSITION_FAILED,
            snapshots=False,
        )
    except Exception as read_err:
        logger.warning("Could not read how %s failed: %s", action_name, read_err)
        return False
    return any(row.get("detail") == marker for row in rows)


def action_is_halted(storage_backend: Any, action_name: str) -> bool:
    """True if *action_name* failed because an ``on_exhausted: raise`` policy fired."""
    return _failed_as(storage_backend, action_name, HALTED_ON_EXHAUSTED)


def action_failed_every_input(storage_backend: Any, action_name: str) -> bool:
    """True if *action_name* failed after reaching all of its input.

    Any other failure may have stopped it partway.
    """
    return _failed_as(storage_backend, action_name, EVERY_INPUT_FAILED)


def completed_output_stands(storage_backend: Any, action_name: str) -> bool:
    """Whether a completed action still holds its output, or made none on purpose.

    No output and no node-level disposition saying why means its stored output is gone.
    """
    if storage_backend.list_target_files(action_name):
        return True
    # Guard-filtered every record, WHERE-skipped and the like; FAILED and SKIPPED
    # are not a completion.
    for disp in (
        DISPOSITION_FILTERED,
        DISPOSITION_PASSTHROUGH,
        DISPOSITION_SUCCESS,
        DISPOSITION_UNPROCESSED,
    ):
        if storage_backend.has_disposition(action_name, disp, record_id=NODE_LEVEL_RECORD_ID):
            logger.info("Action %s has no output but node-level %s — made none", action_name, disp)
            return True
    return False


def _stored_rows(storage_backend: Any, action_name: str) -> list[dict[str, Any]]:
    """Every stored row of *action_name*, as stored: before the downstream reset."""
    rows: list[dict[str, Any]] = []
    for relative_path in storage_backend.list_target_files(action_name):
        try:
            rows.extend(storage_backend.read_target_for_rewrite(action_name, relative_path))
        except FileNotFoundError:
            logger.debug("Listed target file is gone: %s/%s", action_name, relative_path)
    return rows


def _raised_by_on_empty_error(error: Exception) -> bool:
    """True if *error*, or anything it chains to, is the halt `on_empty: error` asks for."""
    return any(isinstance(link, EmptyOutputError) for link in get_error_chain(error))


class ActionExecutor:
    """Executes individual actions with full lifecycle management."""

    def __init__(self, deps: ExecutorDependencies, *, console: Console | None = None):
        """Initialize action executor."""
        self.deps = deps
        self.console = console or Console()
        self.run_tracker: Any | None = None
        self.run_id: str | None = None
        self._usage: dict[str, UsageLedger] = {}

    def _ledger(self, action_name: str) -> UsageLedger:
        """What the action's model calls used in this run, over every execution of it."""
        ledger = self._usage.get(action_name)
        if ledger is None:
            ledger = self._usage[action_name] = UsageLedger(
                action_name,
                self.run_id,
                getattr(self.deps.action_runner, "storage_backend", None),
            )
        return ledger

    @contextmanager
    def _counted(self, action_name: str) -> Iterator[RunCounts]:
        """Count what one execution of the action collects and what its model calls use.

        The usage is stored and put in the run history as the block ends, however it
        ends: a failed or interrupted action has still paid for its calls.
        """
        ledger = self._ledger(action_name)
        try:
            with counting() as counts, accounting(ledger):
                yield counts
        finally:
            self._save_usage(ledger)

    def _save_usage(self, ledger: UsageLedger) -> None:
        ledger.save()
        rows = ledger.rows()
        if not rows or self.run_tracker is None or self.run_id is None:
            return
        try:
            self.run_tracker.record_action_usage(
                run_id=self.run_id,
                action_name=ledger.action_name,
                usage=summarised(rows),
                tokens=prompt_and_completion(rows),
            )
        except Exception as error:
            logger.warning(
                "Could not add the token usage of %s to the run history: %s",
                ledger.action_name,
                error,
            )

    def _tokens_used(self, action_name: str) -> dict[str, int] | None:
        return prompt_and_completion(self._ledger(action_name).rows())

    def __eq__(self, other):
        if not isinstance(other, ActionExecutor):
            return False
        return self.deps == other.deps

    def _repair_is_keeping_an_earlier_stamp(self, action_name: str) -> bool:
        """Whether a repair of *action_name* has an earlier completion to preserve.

        A first completion has nothing to preserve, and preserving nothing writes
        the limit a full uncapped run writes — the cap it ran under is then
        unreadable.
        """
        if not getattr(self.deps.action_runner, "retried_records", ()):
            return False
        return _holds_a_completion_stamp(self.deps.state_manager.get_status_details(action_name))

    def _stamped(self, action_name: str, key: str, in_force: Any) -> Any:
        """*in_force*, unless a repair is keeping an earlier completion's stamp.

        A retry says nothing about how much work the action represents, so the
        limit it happened to run under must not replace the stored one — the
        next ordinary run would read a change, clear the action's dispositions
        and re-run it.
        """
        details = self.deps.state_manager.get_status_details(action_name)
        if self._repair_is_keeping_an_earlier_stamp(action_name):
            return details.get(key)
        if getattr(self.deps.action_runner, "retried_records", ()):
            return (details.get(LIMITS_AT_START) or {}).get(key, in_force)
        return in_force

    def _held_to_earlier_answers(self, action_name: str, key: str, in_force: Any) -> Any:
        """*in_force*, unless this run answers beside records answered under another config.

        A repair answers beside the records of the completion stamp it keeps or, for an
        action that never completed, of what its last run recorded as it started. An action
        that stopped partway and resumes under an edit answers beside the records it kept
        (``KEPT_ANSWERS_UNDER``). Held to that, each later run still names the edit, until
        ``--rerun`` answers every record under it.
        """
        details = self.deps.state_manager.get_status_details(action_name)
        if self._repair_is_keeping_an_earlier_stamp(action_name):
            return _stored(details, key)
        if getattr(self.deps.action_runner, "retried_records", ()):
            earlier = details.get(ANSWERED_UNDER)
            if isinstance(earlier, dict) and earlier.get("config_hash") is not None:
                return _stored(earlier, key)
        kept = details.get(KEPT_ANSWERS_UNDER)
        if isinstance(kept, dict):
            return _stored(kept, key)
        return in_force

    def _answered_under(self, action_name: str, action_config: ActionConfigDict) -> dict[str, Any]:
        """The config the work this run starts is answered under, for a later run to compare."""
        return {
            key: self._held_to_earlier_answers(action_name, key, value)
            for key, value in config_in_force(action_config).items()
        }

    def _stamped_slice_outcome(self, action_name: str) -> tuple[int | None, bool | None]:
        """What the slices admitted, unless this run is only repairing records.

        A repair processes the records it names and no others, so its count is
        not what the action represents: the next run would read a limit above
        that number as one which cannot truncate, skipping an action that limit
        would in fact cut down.
        """
        # Suppressed on a first completion too, unlike the stored limit: these
        # numbers come from the limit's own slice, which a repair narrows again.
        # Stamping them records an untruncated run that wrote one row of eight —
        # what a later limit reads as proof it cannot truncate.
        if getattr(self.deps.action_runner, "retried_records", ()):
            details = self.deps.state_manager.get_status_details(action_name)
            stored = _as_record_count(details.get("records_processed"))
            return (stored, details.get("truncated"))

        observed = slice_observation(
            getattr(self.deps.action_runner, "storage_backend", None), action_name
        )
        return observed if observed is not None else (None, None)

    def _completion_metadata(
        self, action_name: str, action_config: ActionConfigDict, keep_stored: bool = False
    ) -> dict[str, Any]:
        """What an action records about the run that did its work.

        Written when a batch is submitted as well as when an action completes:
        the run that walks the files is the one that can describe them, and a
        batch is collected by a later, separate run.

        *keep_stored* is that collecting run. Its own config describes a
        different run — other limits, another prompt, another model — so every
        key the submission wrote stands, and it writes none of its own.
        """
        cfg: dict[str, Any] = action_config  # type: ignore[assignment]
        records_processed, truncated = self._stamped_slice_outcome(action_name)
        did_the_work = {
            "record_limit": self._stamped(
                action_name, "record_limit", resolve_record_limit(action_config)[0]
            ),
            "file_limit": self._stamped(
                action_name, "file_limit", resolve_file_limit(action_config)[0]
            ),
            "model_name": self._held_to_earlier_answers(
                action_name, "model_name", cfg.get("model_name")
            ),
            "model_vendor": self._held_to_earlier_answers(
                action_name, "model_vendor", cfg.get("model_vendor")
            ),
            "config_hash": self._held_to_earlier_answers(
                action_name, "config_hash", _compute_action_config_hash(action_config)
            ),
            **{
                key: self._held_to_earlier_answers(action_name, key, compute(action_config))
                for key, _, compute in _READS_STAMPS
            },
            # What the run did, not what it was asked for: the limit alone
            # cannot tell one that truncated from one too large to have bitten.
            "records_processed": records_processed,
            "truncated": truncated,
            "staged_input": self._stamped(
                action_name, "staged_input", self._input_read(action_name, action_config)
            ),
        }
        details = self.deps.state_manager.get_status_details(action_name)
        if not self._repair_is_keeping_an_earlier_stamp(action_name):
            by_retry = bool(getattr(self.deps.action_runner, "retried_records", ()))
            if by_retry or COMPLETED_BY_A_RETRY in details:
                did_the_work[COMPLETED_BY_A_RETRY] = by_retry
        if not keep_stored:
            # Held to an earlier config while this run answered under another one.
            held = {key: did_the_work[key] for key in config_in_force(action_config)}
            if _edits_since(held, action_config):
                did_the_work[ANSWERS_UNDER_MORE_THAN_ONE_CONFIG] = True
            return did_the_work
        return {key: details[key] for key in did_the_work if key in details}

    def _staged_input(
        self, action_name: str, action_config: ActionConfigDict
    ) -> StagedInput | None:
        fingerprint: StagedInput | None = self.deps.action_runner.staged_input_fingerprint(
            action_name, action_config
        )
        return fingerprint

    def _input_read(self, action_name: str, action_config: ActionConfigDict) -> StagedInput | None:
        details = self.deps.state_manager.get_status_details(action_name)
        if INPUT_AT_START in details:
            read: StagedInput | None = details[INPUT_AT_START]
            return read
        return self._staged_input(action_name, action_config)

    def _maybe_invalidate_completed_status(
        self, action_name: str, action_config: ActionConfigDict, current_status: ActionStatus
    ) -> ActionStatus:
        """Reset to pending if its limits or a cap it ran under changed.

        A config edit resets nothing: the answers the action holds stand, and a warning
        names the edit until ``--rerun`` answers every record under it. Nor does a change
        to its staged input: it and its readers run again, keeping their answers, to
        answer the records added or changed.
        """
        repairing = bool(getattr(self.deps.action_runner, "retried_records", ()))
        if not repairing and self._waits_on_a_batch(action_name, current_status):
            self._note_a_staged_change_while_it_waits(action_name, action_config)
        if current_status not in COMPLETED_STATUSES and not repairing:
            return current_status
        details = self.deps.state_manager.get_status_details(action_name)
        # A repair of an action that never completed has no stamp to compare.
        edits = _edits_since(details, action_config) if _holds_a_completion_stamp(details) else []

        # A retry asks for named records, not for other work at actions it never started
        # from. A reset here clears every other record's disposition, here and at whatever
        # reads this action, with nothing run to replace it. The stamp stays as it is.
        if repairing:
            if edits:
                logger.warning(
                    "%s was edited since it completed (%s). A retry answers only the records "
                    "it names and leaves the rest as they are: run again with --rerun %s to "
                    "answer every record under the edit",
                    action_name,
                    ", ".join(edits),
                    action_name,
                )
            return current_status

        # The limit in force, not the one the config asked for: stamping the
        # config serves a run truncated elsewhere as a finished one, forever.
        # Still coarse for file_limit: the walk counts files, but nothing
        # reports that count to the stamp, so there is nothing here to read.
        record_limit, _ = resolve_record_limit(action_config)
        file_limit, _ = resolve_file_limit(action_config)
        stored_limit = details.get("record_limit")
        record_limit_changed = (
            stored_limit != record_limit
            and not _limit_cannot_reach_the_records(details, record_limit)
        )
        limits_changed = record_limit_changed or details.get("file_limit") != file_limit
        if getattr(self.deps.action_runner, "answers_stand_under_any_limit", False) is True:
            limits_changed = False
        stored_input = details.get("staged_input")
        # An action that gained a dependency reads that action now, not the staged files:
        # the edit check names the change, so there is no staged input left to compare.
        if action_config.get("dependencies"):
            stored_input = None
        current_input = (
            self._staged_input(action_name, action_config) if stored_input is not None else None
        )
        input_changed = stored_input is not None and not same_staged_input(
            stored_input, current_input
        )
        if input_changed:
            current_input = current_input or {}
            added = sorted(set(current_input) - set(stored_input))
            removed = sorted(set(stored_input) - set(current_input))
            changed = sorted(
                k
                for k in set(current_input) & set(stored_input)
                if not same_staged_file(stored_input[k], current_input[k])
            )
            logger.warning(
                "The input files of %s changed since it completed (added: %s; removed: %s; "
                "changed: %s). %s",
                action_name,
                ", ".join(added) or "none",
                ", ".join(removed) or "none",
                ", ".join(changed) or "none",
                "It and every action reading it run again over all input"
                if limits_changed
                else "Records the change left alone keep their answers, here and at every "
                "action reading it; records added or changed are answered, and records no "
                f"longer staged are forgotten. Run again with --rerun {action_name} to answer "
                "every record",
            )

        if limits_changed and (
            details.get(COMPLETED_BY_A_RETRY)
            and _lets_more_through(stored_limit, record_limit)
            and _lets_more_through(details.get("file_limit"), file_limit)
        ):
            logger.info("%s: a wider limit, sending what the first run held back", action_name)
            self._reopen_keeping_answers(action_name)
            return ActionStatus.PENDING
        if input_changed and not limits_changed:
            self._reopen_keeping_answers(action_name)
            return ActionStatus.PENDING
        if limits_changed:
            logger.info("limit config changed for %s, resetting to pending", action_name)
            mixed_before = bool(edits) or bool(details.get(ANSWERS_UNDER_MORE_THAN_ONE_CONFIG))
            if edits:
                self._warn_of_output_beyond_a_file_limit(
                    action_name, action_config, f"an edit ({', '.join(edits)})"
                )
            self.reopen_with_readers(action_name)
            if mixed_before and file_limit is not None:
                # The files the walk does not reach keep the answers of the other config.
                self.deps.state_manager.mark_mixed_answers([action_name])
            return ActionStatus.PENDING
        if edits:
            self._warn_of_an_edit(action_name, edits)
        elif details.get(ANSWERS_UNDER_MORE_THAN_ONE_CONFIG):
            logger.warning(
                "%s may hold answers given under more than one config. Run again with --rerun "
                "%s to answer every record under the config in force",
                action_name,
                action_name,
            )
        return current_status

    def _warn_of_an_edit(self, action_name: str, edits: list[str]) -> None:
        """Name the edit, and every action whose input is the output the edit left standing."""
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        spec = builtin_tool(configs.get(action_name))
        if KNOWLEDGE_EDIT in edits and spec is not None and spec["tool"] == RETRIEVE:
            # A run with --wait makes several passes; it warns on the first.
            if first_knowledge_warning(action_name):
                logger.warning(
                    "%s: knowledge base '%s' changed since it answered; run again with --rerun %s",
                    step_label(spec, action_name),
                    spec["base"],
                    action_name,
                )
            edits = [edit for edit in edits if edit != KNOWLEDGE_EDIT]
            if not edits:
                return
        readers = self.readers_of(action_name)
        logger.warning(
            "%s was edited since it completed (%s): its answers stand, and only records "
            "it has not answered use the edit.%s Run again with --rerun %s to answer every "
            "record under the edit%s",
            action_name,
            ", ".join(edits),
            f" What reads it was answered from its output before the edit: {', '.join(readers)}."
            if readers
            else "",
            action_name,
            ", there and at what reads it" if readers else "",
        )

    def rerun(self, action_names: Iterable[str]) -> list[str]:
        """Answer every record of *action_names* and of what reads them again (``--rerun``).

        Returns the names put back, each once.
        """
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        names = list(action_names)
        # An action's retrieve steps answer again with it: their matches feed its answers.
        names = list(
            dict.fromkeys(step for n in names for step in [*retrieve_steps_of(configs, n), n])
        )
        mixed_before = set()
        for name in [*names, *(r for n in names for r in self._stale_readers(n))]:
            details = self.deps.state_manager.get_status_details(name)
            if name in configs and (
                (_holds_a_completion_stamp(details) and _edits_since(details, configs[name]))
                or details.get(ANSWERS_UNDER_MORE_THAN_ONE_CONFIG)
            ):
                mixed_before.add(name)
        reopened: list[str] = []
        for name in names:
            reopened += self.reopen_with_readers(name)
        reopened = list(dict.fromkeys(reopened))
        still_mixed = []
        for name in reopened:
            if name in configs:
                self._warn_of_output_beyond_a_file_limit(name, configs[name], "--rerun")
                if name in mixed_before and resolve_file_limit(configs[name])[0] is not None:
                    still_mixed.append(name)
        if still_mixed:
            # The files the walk does not reach keep the answers of the other config.
            self.deps.state_manager.mark_mixed_answers(still_mixed)
        return reopened

    @staticmethod
    def _warn_of_output_beyond_a_file_limit(
        action_name: str, action_config: ActionConfigDict, why: str
    ) -> None:
        """Warn that a reset under a file limit leaves older output in the files it skips.

        A record limit rewrites every file it walks; a file limit stops the walk, and a
        file it never opens keeps what an earlier run put there while the action reads
        as complete.
        """
        file_limit, _ = resolve_file_limit(action_config)
        if file_limit is None:
            return
        logger.warning(
            "%s is re-running under a file limit of %d after %s: files the walk does not "
            "reach keep output produced by an earlier run, and the action will still be "
            "recorded as complete. Use --fresh for an output that comes from one "
            "configuration throughout",
            action_name,
            file_limit,
            why,
        )

    def _waits_on_a_batch(self, action_name: str, status: ActionStatus) -> bool:
        """Whether *action_name* has a batch out, also once a stopped check left it pending.

        A check that stops with its batch out (an interrupt, a crash, a provider error)
        leaves the action to be reset to pending at the next run's start.
        """
        if status in _WAITING_ON_A_BATCH:
            return True
        if status not in _RESET_FROM_A_STOPPED_CHECK:
            return False
        backend = getattr(self.deps.action_runner, "storage_backend", None)
        if backend is None:
            return False
        try:
            return bool(BatchRegistryManager.uncollected_batch_ids(backend, action_name))
        except Exception as e:
            logger.debug("Could not read the batches of %s: %s", action_name, e)
            return False

    def _note_a_staged_change_while_it_waits(
        self, action_name: str, action_config: ActionConfigDict
    ) -> None:
        """Mark a first stage waiting on a batch whose staged input changed since it sent it."""
        state = self.deps.state_manager
        stored_input = state.get_status_details(action_name).get("staged_input")
        if (
            stored_input is None
            or action_config.get("dependencies")
            or state.input_changed_while_it_waited(action_name)
            or same_staged_input(stored_input, self._staged_input(action_name, action_config))
        ):
            return
        logger.warning(
            "The input files of %s changed while its batch is out. It collects the batch, "
            "then runs again, keeping its answers, to answer the change",
            action_name,
        )
        state.mark_input_changed_while_it_waited([action_name])

    def _answer_a_change_made_while_it_waited(self, action_name: str) -> bool:
        """Reopen an action whose input changed while it waited, now its batch is collected.

        Not reopened while it waits: a file whose batch is out is not sent again, so a
        record changed or added in it would never be answered.
        """
        state = self.deps.state_manager
        if state.get_status(action_name) not in COMPLETED_STATUSES:
            return False
        if not state.input_changed_while_it_waited(action_name):
            return False
        logger.info(
            "%s collected its batch and runs again to answer its changed input", action_name
        )
        self._forget_records_that_left_while_it_waited(action_name)
        self._reopen_keeping_answers(action_name)
        return True

    def _forget_records_that_left_while_it_waited(self, action_name: str) -> None:
        """Forget the staged records that the batch answered and no first stage holds now.

        They were forgotten here before the batch wrote their outcomes.
        """
        backend = getattr(self.deps.action_runner, "storage_backend", None)
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        first = [
            name
            for name, config in configs.items()
            if not config.get("dependencies") and action_name in self.readers_of(name)
        ]
        if backend is None or not first:
            return
        try:
            answered, *held = (
                {row["record_id"] for row in backend.get_disposition(name, snapshots=False)}
                for name in [action_name, *first]
            )
            gone = backend.source_guids_among(answered.difference(*held))
            if gone:
                backend.clear_dispositions_batch(action_name, gone)
                backend.clear_checkpoint_records(action_name, source_guids=gone)
        except Exception as e:
            logger.warning(
                "Could not forget the records no longer staged for %s: %s", action_name, e
            )

    def _reopen_keeping_answers(self, action_name: str) -> None:
        """Put *action_name* and what reads it back to pending, keeping every answer held.

        The completed ones. A reader waiting on a batch is marked instead, and reopened once
        its batch is collected (``_answer_a_change_made_while_it_waited``). Any other runs
        anyway. One edited since it completed answers beside answers given before the edit,
        so its stamps stay held to that config and each later run names the edit, until
        ``--rerun``.
        """
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        readers = self._stale_readers(action_name)
        state = self.deps.state_manager
        waiting = [
            name for name in readers if self._waits_on_a_batch(name, state.get_status(name))
        ]
        if waiting:
            self.deps.state_manager.mark_input_changed_while_it_waited(waiting)
        names = [
            name
            for name in [*readers, action_name]
            if self.deps.state_manager.get_status(name) in COMPLETED_STATUSES
        ]
        held: dict[str, dict[str, Any]] = {}
        mixed = []
        for name in names:
            details = self.deps.state_manager.get_status_details(name)
            if details.get(ANSWERS_UNDER_MORE_THAN_ONE_CONFIG):
                mixed.append(name)
            edits = _edits_since(details, configs[name]) if name in configs else []
            if edits:
                self._warn_of_an_edit(name, edits)
                held[name] = {key: _stored(details, key) for key in config_in_force(configs[name])}
        self.deps.state_manager.reopen(names)
        for name, stamp in held.items():
            self.deps.state_manager.update_status(
                name, ActionStatus.PENDING, **{KEPT_ANSWERS_UNDER: stamp}
            )
        if mixed:
            self.deps.state_manager.mark_mixed_answers(mixed)

    def _forget_records_no_longer_staged(
        self, action_name: str, action_config: ActionConfigDict
    ) -> None:
        """Forget, here and at every action reading it, the records no staged file holds.

        Their dispositions, checkpoints and sandbox attempt counts go; the answers of
        every other record stand.
        Only after a walk that read every staged file, counted by its slices: a file lost
        or left unread under a file limit may still hold a record the walk did not see.
        Not under a repair, and only for a record some run staged.
        """
        runner = self.deps.action_runner
        backend = getattr(runner, "storage_backend", None)
        if backend is None or getattr(runner, "retried_records", None):
            return
        staged = backend.records_staged_this_run(action_name)
        if (
            not isinstance(staged, set)
            or slice_observation(backend, action_name) is None
            or resolve_file_limit(action_config)[0] is not None
        ):
            return
        try:
            held = {
                row["record_id"] for row in backend.get_disposition(action_name, snapshots=False)
            }
            gone = backend.source_guids_among(held - staged)
            if not gone:
                return
            readers = self.readers_of(action_name)
            left = self.readers_left_out_of_the_workflow(action_name)
            for name in [action_name, *readers, *left]:
                backend.clear_dispositions_batch(name, gone)
                backend.clear_checkpoint_records(name, source_guids=gone)
                sandbox.forget_attempts(backend, name, records=gone)
        except Exception as e:
            logger.warning(
                "Could not forget the records no longer staged for %s: %s", action_name, e
            )
            return
        logger.info(
            "%d record(s) of %s are no longer staged: forgot them there%s",
            len(gone),
            action_name,
            f" and at {', '.join(readers)}" if readers else "",
        )

    def reopen_with_readers(self, action_name: str) -> list[str]:
        """Forget what *action_name* and everything reading it hold, and put them all back
        to pending, about to answer everything again. Returns the names put back."""
        reopened = [*self._reset_readers(action_name), action_name]
        self.forget_what_it_did(action_name)
        # No answer is left for the stamp to describe: a repair would keep it, and say that
        # the records a limit holds back now were answered.
        self.deps.state_manager.reopen(reopened, forgetting=_COMPLETION_STAMP_KEYS)
        return reopened

    def forget_what_it_did(self, action_name: str) -> None:
        """Clear what an action about to run again called done. Its status is not touched."""
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return
        # A completed action has collected every batch it had: none is given up.
        if self.deps.state_manager.get_status(action_name) not in COMPLETED_STATUSES:
            given_up = BatchRegistryManager.uncollected_batch_ids(storage_backend, action_name)
            if given_up:
                logger.warning(
                    "%s is running again from scratch: giving up %s, sent before it was reset",
                    action_name,
                    ", ".join(given_up),
                )
        for batch_id in BatchRegistryManager.batch_ids(storage_backend, action_name):
            if not release_local_batch_record(batch_id):
                logger.warning(
                    "The provider's local record of batch %s (%s) would not go and is left "
                    "on disk; the registry naming it is cleared with the reset",
                    batch_id,
                    action_name,
                )
        storage_backend.clear_disposition(action_name)
        storage_backend.clear_checkpoint_records(action_name)
        sandbox.forget_attempts(storage_backend, action_name)
        # The traces of the run being replaced stay as history: readers show the current
        # traces by default, and retention removes old ones.
        # The batch this reset replaces left a registry entry, recovery state and
        # a context map the next submission must not read as its own.
        storage_backend.clear_batch_state(action_name)

    def _stale_readers(self, action_name: str) -> list[str]:
        """The actions to reset with *action_name*, which is about to replace its output.

        Whatever state they were left in, what they hold was computed from that output:
        the answers of a completed one, the batch of one still out, the records an
        interrupted or halted one had finished. None under a repair, which answers only
        the records it named: clearing the rest loses their failures with nothing run
        to replace them.
        """
        if getattr(self.deps.action_runner, "retried_records", ()):
            return []
        return self.readers_of(action_name)

    def _reset_readers(self, action_name: str) -> list[str]:
        """Forget what reads *action_name*, saying so once; returns the readers."""
        readers = self._stale_readers(action_name)
        if readers:
            logger.info(
                "%s is running again: resetting what reads it (%s)",
                action_name,
                ", ".join(readers),
            )
        repairing = getattr(self.deps.action_runner, "retried_records", ())
        left = [] if repairing else self.readers_left_out_of_the_workflow(action_name)
        for name in [*readers, *left]:
            self.forget_what_it_did(name)
        if left:
            # No run of this workflow would end a status put back to pending.
            self.deps.state_manager.forget(left)
        return readers

    def readers_left_out_of_the_workflow(self, action_name: str) -> list[str]:
        """The actions that read *action_name* until an edit took them out of the workflow, or
        switched them off (``is_operational: false``).

        They hold their rows, and serve them again once they are back.
        """
        runner = self.deps.action_runner
        graph = stored_ancestors(getattr(runner, "storage_backend", None)) or {}
        configs = getattr(runner, "action_configs", None) or {}
        return [
            name
            for name, above in graph.items()
            if action_name in above
            and not (name in configs and configs[name].get("is_operational", True))
        ]

    def answer_what_changed_while_it_was_out(self, action_names: Iterable[str]) -> None:
        """Walk these actions again: an edit put them back in the workflow, and what they read
        can hold other records now. What they answered stands."""
        state = self.deps.state_manager
        for name in action_names:
            if self._waits_on_a_batch(name, state.get_status(name)):
                state.mark_input_changed_while_it_waited([name])
            elif state.get_status(name) in COMPLETED_STATUSES:
                self._reopen_keeping_answers(name)

    def wait_on_a_batch_the_store_holds(self, action_name: str) -> None:
        """Mark an action whose status is lost as waiting on its batch, stamped as one that this
        run sent: a later run compares its input, limits and config with that."""
        config = self.deps.action_runner.action_configs[action_name]
        self.deps.state_manager.update_status(
            action_name,
            ActionStatus.BATCH_SUBMITTED,
            **self._completion_metadata(action_name, config),
        )

    def has_an_input_file_never_sent(self, action_name: str) -> bool:
        """Whether an input file of a batch action has no batch, no stored file and no outcome:
        the run that sent the others stopped before it, or it was staged later. Not a file
        that the walk leaves out for a file limit."""
        runner = self.deps.action_runner
        backend, configs = runner.storage_backend, runner.action_configs
        config = configs[action_name]
        if config.get("dependencies"):
            names = {
                file
                for source in self._collect_upstream_deps(action_name, config)
                for file in backend.list_target_files(source)
            }
        else:
            # Each key starts with the name of the folder that is read.
            names = {
                key.split("/", 1)[-1] for key in self._staged_input(action_name, config) or ()
            }
        reached = {
            *BatchRegistryManager(backend, action_name).get_all_jobs(),
            *backend.list_target_files(action_name),
            *(
                row["relative_path"]
                for row in backend.get_disposition(action_name, snapshots=False)
                if row.get("relative_path")
            ),
        }
        limit, _ = resolve_file_limit(config)
        walked = sorted(names, key=PurePath)[:limit]
        return not {batch_output_name(name) for name in walked} <= {
            batch_output_name(name) for name in reached
        }

    def readers_of(self, action_name: str) -> list[str]:
        """Every action that reads, directly or through others, what *action_name* writes."""
        configs = {
            name: config
            for name, config in (
                getattr(self.deps.action_runner, "action_configs", None) or {}
            ).items()
            if config.get("is_operational", True)
        }
        reads = {
            name: self._reads(name, config, list(configs)) for name, config in configs.items()
        }
        stale = {action_name}
        # To a fixed point rather than in one pass, so nothing rests on the order the
        # configs happen to be held in.
        grew = True
        while grew:
            grew = False
            for name, sources in reads.items():
                if name not in stale and not stale.isdisjoint(sources):
                    stale.add(name)
                    grew = True
        return [name for name in configs if name in stale and name != action_name]

    def _reads(
        self, action_name: str, action_config: ActionConfigDict, workflow_actions: list[str]
    ) -> set[str]:
        """The actions whose output *action_name* is handed.

        Its inputs, and the ones it only names in its context scope or prompt: those
        reach it through the record all the same, and the execution order counts them.
        """
        from agent_actions.prompt.context.scope_inference import infer_dependencies

        sources = set(self._collect_upstream_deps(action_name, action_config))
        try:
            inputs, context = infer_dependencies(
                dict(action_config), workflow_actions, action_name, validate=False
            )
        except Exception as e:
            logger.warning(
                "Could not infer what %s reads beyond its dependencies: %s",
                action_name,
                e,
                exc_info=True,
            )
            return sources
        return sources | set(inputs) | set(context)

    def verify_completion_status(self, action_name: str) -> bool:
        """Return True if the action has valid output and should be skipped.

        Resets to 'pending' (and returns False) if the action is marked
        completed but has no output in the storage backend.  Called from
        the level executor before filtering pending actions so that stale
        'completed' upstreams are re-run before their dependents need them.

        The config check lives here rather than in the callers because this is
        the only thing a run loop calls for a completed action — a caller that
        checked output first would make it unreachable, which is what happened.
        """
        if not self._still_matches_its_config(action_name):
            return False
        should_skip, _ = self._verify_completion_status(action_name)
        return should_skip

    def _still_matches_its_config(self, action_name: str) -> bool:
        """False if a limit or its staged input changed since it completed (and resets it)."""
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        action_config = configs.get(action_name)
        if action_config is None:
            return True
        current = self.deps.state_manager.get_status(action_name)
        return (
            self._maybe_invalidate_completed_status(action_name, action_config, current)
            in COMPLETED_STATUSES
        )

    def _verify_completion_status(
        self, action_name: str
    ) -> tuple[bool, ActionExecutionResult | None]:
        """Verify a completed action has actual output in storage.

        Returns (should_skip, result). If should_skip is False, action is re-run.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            logger.warning(
                "No storage backend available verifying %s — returning record_count=0",
                action_name,
            )
            return (
                True,
                ActionExecutionResult(
                    success=True,
                    status=ActionStatus.COMPLETED,
                    metrics=ExecutionMetrics(duration=0.0, record_count=0),
                ),
            )

        try:
            should_skip, result = self._check_prior_output(storage_backend, action_name)
        except Exception as e:
            logger.warning(
                "Could not put %s back to pending over its node-level failure: %s",
                action_name,
                e,
                exc_info=True,
            )
            self.deps.state_manager.update_status(action_name, ActionStatus.PENDING)
            return (False, None)
        if should_skip:
            self._settle_lost_dispositions(storage_backend, action_name)
        if (
            not should_skip
            and self.deps.state_manager.get_status(action_name) in COMPLETED_STATUSES
        ):
            # Its output is gone, the one route that leaves it completed here, so it will
            # answer everything again. Outside the try: a failure part-way through the
            # reset is not a failure to verify.
            readers = self._reset_readers(action_name)
            self.deps.state_manager.reopen(
                [*readers, action_name], forgetting=_COMPLETION_STAMP_KEYS
            )
        return (should_skip, result)

    def _settle_lost_dispositions(self, storage_backend: Any, action_name: str) -> None:
        """Write the dispositions a collect pass stored rows for but could not record.

        Those records kept ``deferred``, which no run or retry acts on (``lost_dispositions``).
        One settled as a failure leaves the action completed with failures, as it would
        have been. A store that refuses again leaves them ``deferred``, with a warning.
        """
        from agent_actions.workflow.managers.batch import (
            lost_dispositions,
            settle_lost_dispositions,
        )

        try:
            settled = lost_dispositions(storage_backend, action_name)
            if not settled:
                return
            settle_lost_dispositions(storage_backend, settled)
        except Exception as e:
            logger.warning(
                "Could not settle the records %s holds as deferred after its batch was "
                "collected; they stay deferred: %s",
                action_name,
                e,
                exc_info=True,
            )
            return
        logger.info(
            "Action '%s': wrote the disposition of %d record(s) its collected batch left "
            "deferred, from the rows stored for them",
            action_name,
            len(settled),
        )
        if any(row[2] in FAILURE_DISPOSITIONS for row in settled) and (
            self.deps.state_manager.get_status(action_name) == ActionStatus.COMPLETED
        ):
            self.deps.state_manager.update_status(
                action_name, ActionStatus.COMPLETED_WITH_FAILURES
            )

    def _check_prior_output(
        self, storage_backend: Any, action_name: str
    ) -> tuple[bool, ActionExecutionResult | None]:
        """Check if prior run left valid output or a blocking disposition.

        A store that cannot be read leaves the action completed. One failed read is no
        evidence its output changed, and run again it would answer the records it failed,
        which no plain run of a completed action does, adding rows nothing reading it sees.
        """

        # The cached-completion path discovered an action that already
        # finished in a prior run.  This execution did NOT run the action,
        # so the per-execution record_count is 0 by definition — the
        # ExecutionMetrics default is correct.  (Previously this called
        # _count_output_records on every pending action's cold-start path,
        # which both ran a whole-DB stats query per discarded result AND
        # reported the cumulative SUM instead of the per-execution delta.)
        def _completed_result() -> tuple[bool, ActionExecutionResult]:
            return (
                True,
                ActionExecutionResult(
                    success=True,
                    status=ActionStatus.COMPLETED,
                    metrics=ExecutionMetrics(duration=0.0, record_count=0),
                ),
            )

        try:
            # Disposition is authoritative — a failed/skipped action must re-run
            # even if partial output exists.
            blocking: str | None = None
            for disp in (DISPOSITION_FAILED, DISPOSITION_SKIPPED):
                if storage_backend.has_disposition(
                    action_name, disp, record_id=NODE_LEVEL_RECORD_ID
                ):
                    blocking = disp
                    break
            stands = blocking is None and completed_output_stands(storage_backend, action_name)
        except Exception as e:
            logger.warning(
                "Could not read whether %s still holds its output, so it stays completed: %s",
                action_name,
                e,
                exc_info=True,
            )
            return _completed_result()

        if blocking is not None:
            logger.info("Action %s has %s from prior run — re-running", action_name, blocking)
            storage_backend.clear_disposition(
                action_name, blocking, record_id=NODE_LEVEL_RECORD_ID
            )
            self.deps.state_manager.update_status(action_name, ActionStatus.PENDING)
            return (False, None)
        if stands:
            return _completed_result()

        logger.info("Action %s completed but no output in storage — re-running", action_name)
        return (False, None)

    def _handle_action_skip(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        start_time: datetime,
    ) -> ActionExecutionResult:
        """Handle action skip due to WHERE clause condition.

        With the additive content model, skip means "add nothing to the
        record."  The record already carries all upstream namespaces, so
        there is no data to copy forward and no disposition to write —
        the action simply completes with status COMPLETED.
        """
        # No disposition written: the record is unchanged, downstream
        # proceeds normally reading existing namespaces.
        self.deps.state_manager.update_status(
            action_name,
            ActionStatus.COMPLETED,
            **self._completion_metadata(action_name, action_config),
        )

        duration = (datetime.now() - start_time).total_seconds()
        total_actions = (
            len(self.deps.action_runner.execution_order)
            if hasattr(self.deps.action_runner, "execution_order")
            else 0
        )
        fire_event(
            ActionSkipEvent(
                action_name=action_name,
                action_index=action_idx,
                total_actions=total_actions,
                skip_reason=WHERE_SKIP_REASON,
                mode=effective_run_mode(action_config),
            )
        )

        if self.run_tracker is not None and self.run_id is not None:
            config = ActionCompleteConfig(
                run_id=self.run_id,
                action_name=action_name,
                status="success",
                duration_seconds=duration,
                skip_reason=WHERE_SKIP_REASON,
                action_type=self._tracked_type(action_name),
            )
            self.run_tracker.record_action_complete(config=config)

        return ActionExecutionResult(
            success=True,
            status=ActionStatus.COMPLETED,
            metrics=ExecutionMetrics(duration=duration),
        )

    def _config_of(self, action_name: str) -> dict[str, Any]:
        configs = getattr(self.deps.action_runner, "action_configs", None) or {}
        return configs.get(action_name) or {}

    def _tracked_type(self, action_name: str) -> str:
        return _tracked_kind(self._config_of(action_name))

    def _track_action_start(self, params: ActionRunParams) -> None:
        """Track action start if run_tracker is available."""
        if self.run_tracker is not None and self.run_id is not None:
            self.run_tracker.record_action_start(
                run_id=self.run_id,
                action_name=params.action_name,
                action_type=_tracked_kind(params.action_config),
                action_config=params.action_config,
            )

    def track_kept(self, *action_names: str) -> None:
        """Record in runs.json, in one write, actions this run keeps from an earlier run."""
        if self.run_tracker is None or self.run_id is None:
            return
        state = self.deps.state_manager
        self.run_tracker.record_actions_kept(
            run_id=self.run_id,
            entries=[
                KeptAction(
                    action_name=name,
                    action_type=self._tracked_type(name),
                    status=_tracked_status(state.get_status(name)),
                )
                for name in action_names
            ],
        )

    def _handle_run_success(
        self,
        params: ActionRunParams,
        output_folder: str,
        duration: float,
        batch_status: str | None,
        pre_run_count: int,
        counts: RunCounts | None = None,
    ) -> ActionExecutionResult:
        """Handle successful action run result.

        ``pre_run_count`` is the backend's ``rows_collected`` tally for this action
        captured BEFORE the runner executed.  The change against the post-run
        reading is what this execution produced — the stored row total would
        read 0 for a run that replaces rows already stored. ``counts`` holds what
        this execution's collections found.
        """
        counts = counts or RunCounts()
        if batch_status == "batch_submitted":
            self.deps.state_manager.update_status(
                params.action_name,
                ActionStatus.BATCH_SUBMITTED,
                batch_submitted_at=datetime.now().isoformat(),
                **self._completion_metadata(params.action_name, params.action_config),
            )
            return ActionExecutionResult(
                success=True,
                status=ActionStatus.BATCH_SUBMITTED,
                metrics=ExecutionMetrics(duration=duration),
            )

        final_status = self._resolve_completion_status(params.action_name)

        execution_mode = "batch" if runs_in_batch(params.action_config) else None

        if final_status == ActionStatus.SKIPPED:
            return self._handle_guard_all_filtered(
                params.action_name,
                params.action_idx,
                params.action_config,
                output_folder,
                duration,
                execution_mode=execution_mode,
            )

        if final_status == ActionStatus.FAILED:
            return self._finalize_total_failure(
                params.action_name,
                duration,
                output_folder,
                execution_mode=execution_mode,
                reached_every_input=params.action_name
                not in self.deps.action_runner.input_left_unreached,
            )

        record_count = self._count_after_the_run(params.action_name, duration, pre_run_count)
        guard_skipped = counts.guard_skipped
        checks_failed = counts.checks_failed

        if batch_status == "passthrough":
            self.deps.state_manager.update_status(
                params.action_name,
                final_status,
                **self._completion_metadata(params.action_name, params.action_config),
            )
            logger.info(
                "Action completed (passthrough)",
                extra={"action_name": params.action_name, "duration": duration},
            )
            return ActionExecutionResult(
                success=True,
                output_folder=output_folder,
                status=final_status,
                metrics=ExecutionMetrics(
                    duration=duration,
                    record_count=record_count,
                    guard_skipped=guard_skipped,
                    checks_failed=checks_failed,
                ),
            )

        self.deps.state_manager.update_status(
            params.action_name,
            final_status,
            execution_time=duration,
            **self._completion_metadata(params.action_name, params.action_config),
        )
        self._track_action_complete(params.action_name, duration, final_status)

        return ActionExecutionResult(
            success=True,
            output_folder=output_folder,
            status=final_status,
            metrics=ExecutionMetrics(
                duration=duration,
                tokens=self._tokens_used(params.action_name),
                model_vendor=params.action_config.get("model_vendor"),
                model_name=params.action_config.get("model_name"),
                files_processed=0,
                record_count=record_count,
                guard_skipped=guard_skipped,
                checks_failed=checks_failed,
                cases=counts.cases,
            ),
        )

    def _count_records_for_action(self, action_name: str) -> int:
        """Return the rows the storage backend has credited to ``action_name`` so far.

        Called immediately before and after running an action, so the difference is
        what this execution produced. The stored row count cannot say: a run that
        replaces stored rows leaves it where it was.

        Raises ``RuntimeError`` if the action runner has no storage backend.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            raise RuntimeError(
                f"Cannot count records for {action_name!r}: no storage backend on action_runner"
            )
        collected: int = storage_backend.rows_collected(action_name)
        return collected

    def _records_written_this_run(self, action_name: str, pre_run_count: int) -> int:
        """Rows this execution produced: the rows credited since *pre_run_count*."""
        return self._count_records_for_action(action_name) - pre_run_count

    def _handle_guard_all_filtered(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        output_folder: str | None,
        duration: float,
        *,
        execution_mode: str | None = None,
    ) -> ActionExecutionResult:
        """Handle the case where all records were guard-filtered (action resolves as SKIPPED)."""
        status_kwargs: dict[str, Any] = {
            "execution_time": duration,
            "skip_reason": GUARD_FILTERED_ALL,
        }
        if execution_mode is not None:
            status_kwargs["execution_mode"] = execution_mode
        self.deps.state_manager.update_status(
            action_name,
            ActionStatus.SKIPPED,
            **status_kwargs,
        )
        total_actions = (
            len(self.deps.action_runner.execution_order)
            if hasattr(self.deps.action_runner, "execution_order")
            else 0
        )
        fire_event(
            ActionSkipEvent(
                action_name=action_name,
                action_index=action_idx,
                total_actions=total_actions,
                skip_reason=GUARD_FILTERED_ALL,
                mode=effective_run_mode(action_config),
            )
        )
        self._track_action_complete(
            action_name, duration, ActionStatus.SKIPPED, skip_reason=GUARD_FILTERED_ALL
        )
        return ActionExecutionResult(
            success=True,
            output_folder=output_folder,
            status=ActionStatus.SKIPPED,
            metrics=ExecutionMetrics(duration=duration),
        )

    def _handle_all_versions_filtered(
        self, params: ActionRunParams, avf: AllVersionsFilteredError
    ) -> ActionExecutionResult:
        """Cascade-skip a version-consumption action whose every branch was filtered.

        All version sources produced no output, so there is nothing to merge.
        Resolve the action as SKIPPED with reason=all_versions_filtered and let
        the pipeline continue instead of crashing.
        """
        # The raise is the proof: no version source holds a row.
        result = self._skip_holding_nothing(
            params,
            ALL_VERSIONS_FILTERED,
            because=f"no version source holds a row ({avf.version_sources})",
            detail=f"All version sources filtered: {avf.version_sources}",
        )
        logger.warning(
            "All version sources filtered for '%s' (%s) — cascade-skipping; no output produced.",
            params.action_name,
            avf.version_sources,
        )
        return result

    def _handle_no_input(
        self, params: ActionRunParams, nothing: NoInputFilesError
    ) -> ActionExecutionResult:
        """Skip an action whose walk found no input file, so its readers skip under it."""
        logger.warning(
            "'%s' found no input file in %s, so it is skipped and any output it stored "
            "before is deleted, with its readers'. Restore the input and run again to "
            "rebuild them.",
            params.action_name,
            nothing.upstream_data_dirs,
        )
        return self._skip_holding_nothing(
            params, NO_INPUT_FILES, because="its input holds no file", detail=str(nothing)
        )

    def _skip_holding_nothing(
        self, params: ActionRunParams, skip_reason: str, *, because: str, detail: str
    ) -> ActionExecutionResult:
        """Skip an action that had nothing to read, deleting the rows it stored before."""
        duration = (datetime.now() - params.start_time).total_seconds()
        self.deps.state_manager.update_status(
            params.action_name,
            ActionStatus.SKIPPED,
            execution_time=duration,
            skip_reason=skip_reason,
        )
        self._forget_stored_rows(params.action_name, because)
        self._write_skipped_disposition(params.action_name, skip_reason, detail=detail)
        total_actions = (
            len(self.deps.action_runner.execution_order)
            if hasattr(self.deps.action_runner, "execution_order")
            else 0
        )
        fire_event(
            ActionSkipEvent(
                action_name=params.action_name,
                action_index=params.action_idx,
                total_actions=total_actions,
                skip_reason=skip_reason,
                mode=effective_run_mode(params.action_config),
            )
        )
        self._track_action_complete(
            params.action_name, duration, ActionStatus.SKIPPED, skip_reason=skip_reason
        )
        return ActionExecutionResult(
            success=True,
            status=ActionStatus.SKIPPED,
            metrics=ExecutionMetrics(duration=duration),
        )

    def _track_action_complete(
        self,
        action_name: str,
        duration: float,
        status: ActionStatus,
        *,
        skip_reason: str | None = None,
    ) -> None:
        """Record action completion in run_tracker if available."""
        if self.run_tracker is None or self.run_id is None:
            return
        config = ActionCompleteConfig(
            run_id=self.run_id,
            action_name=action_name,
            status=_tracked_status(status),
            duration_seconds=duration,
            skip_reason=skip_reason,
            files_processed=0,
            action_type=self._tracked_type(action_name),
        )
        self.run_tracker.record_action_complete(config=config)

    def _finalize_total_failure(
        self,
        action_name: str,
        duration: float,
        output_folder: str | None = None,
        *,
        execution_mode: str | None = None,
        reached_every_input: bool = True,
    ) -> ActionExecutionResult:
        """Handle total item-level failure: update state, write disposition, track, return result.

        Every record it holds failed, which says it failed all of its input only if the
        walk lost no file partway.
        """
        reason = f"Action '{action_name}' failed: all records produced errors"
        status_kwargs: dict[str, Any] = {
            "execution_time": duration,
            "error_message": reason,
        }
        if execution_mode is not None:
            status_kwargs["execution_mode"] = execution_mode
        self.deps.state_manager.update_status(action_name, ActionStatus.FAILED, **status_kwargs)
        self._write_failed_disposition(
            action_name, reason, detail=EVERY_INPUT_FAILED if reached_every_input else None
        )
        self._track_action_complete(action_name, duration, ActionStatus.FAILED)
        return ActionExecutionResult(
            success=False,
            output_folder=output_folder,
            status=ActionStatus.FAILED,
            error=RuntimeError(reason),
            metrics=ExecutionMetrics(duration=duration),
        )

    def _write_failed_disposition(
        self, action_name: str, reason: str, *, detail: str | None = None
    ) -> None:
        """Write DISPOSITION_FAILED to storage so downstream and future runs detect the failure."""
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is not None:
            try:
                storage_backend.set_disposition(
                    action_name=action_name,
                    record_id=NODE_LEVEL_RECORD_ID,
                    disposition=DISPOSITION_FAILED,
                    reason=reason[:500],
                    detail=detail,
                )
            except Exception as disp_err:
                logger.warning(
                    "Failed to write DISPOSITION_FAILED for %s: %s",
                    action_name,
                    disp_err,
                )

    def _write_skipped_disposition(
        self, action_name: str, reason: str, *, detail: str | None = None
    ) -> None:
        """Write DISPOSITION_SKIPPED to storage so downstream and future runs detect the skip."""
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is not None:
            try:
                storage_backend.set_disposition(
                    action_name=action_name,
                    record_id=NODE_LEVEL_RECORD_ID,
                    disposition=DISPOSITION_SKIPPED,
                    reason=reason[:500],
                    detail=detail[:500] if detail is not None else None,
                )
            except Exception as disp_err:
                logger.warning(
                    "Failed to write DISPOSITION_SKIPPED for %s: %s",
                    action_name,
                    disp_err,
                )

    def _resolve_completion_status(self, action_name: str) -> ActionStatus:
        """Classify action outcome: FAILED (all items failed), SKIPPED (guard-filtered, holding no
        record), COMPLETED_WITH_FAILURES (partial), or COMPLETED."""
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return ActionStatus.COMPLETED
        if storage_backend.has_disposition(
            action_name, DISPOSITION_SKIPPED, record_id=NODE_LEVEL_RECORD_ID
        ):
            # Clear-on-execute guarantees this row is current-round. The writer
            # whose row survives here is result_collector.write_node_level_disposition,
            # which fires for each input file whose every record was filtered, so
            # the row is the action's skip only while the action holds no record.
            # (_handle_dependency_skip and _skip_holding_nothing, which skips an
            # action with no version source or no input file, also write
            # SKIPPED@NODE_LEVEL but return before this resolver runs.)
            if not storage_backend.has_target_rows(action_name):
                logger.info(
                    "Action '%s' had all records guard-filtered — marking as skipped",
                    action_name,
                    extra=DIAGNOSTIC,
                )
                return ActionStatus.SKIPPED
            # Left in place, the row reads as a skip to `agac dispositions`, to the
            # action's readers and to the next run, which would run it again.
            storage_backend.clear_disposition(
                action_name, DISPOSITION_SKIPPED, record_id=NODE_LEVEL_RECORD_ID
            )
            logger.info(
                "Action '%s' had every record of an input file guard-filtered but holds "
                "rows from another — not marking it skipped",
                action_name,
                extra=DIAGNOSTIC,
            )
        if storage_backend.has_disposition(
            action_name, DISPOSITION_PASSTHROUGH, record_id=NODE_LEVEL_RECORD_ID
        ):
            if not storage_backend.has_target_rows(action_name):
                # Batch's spelling of the row above: it returns at the fork in
                # workflow/pipeline.py before the SKIPPED@NODE_LEVEL writer. The row
                # is read, never rewritten — it is the resume path's only marker.
                logger.info(
                    "Action '%s' produced no records behind a node-level passthrough "
                    "— marking as skipped",
                    action_name,
                )
                return ActionStatus.SKIPPED
            # One file had nothing to send; the action holds rows from another, and
            # the row would print as the action's own state.
            storage_backend.clear_disposition(
                action_name, DISPOSITION_PASSTHROUGH, record_id=NODE_LEVEL_RECORD_ID
            )
        item_failures = storage_backend.get_failed_items(action_name)
        if item_failures:
            if not storage_backend.has_successful_items(action_name):
                logger.error(
                    "Action '%s' failed: 0 successful outputs out of %d records. "
                    "Halting workflow — all downstream actions will be skipped.",
                    action_name,
                    len(item_failures),
                )
                self._log_failure_details(item_failures)
                return ActionStatus.FAILED
            logger.warning(
                "Action '%s' completed with %d item-level failure(s)",
                action_name,
                len(item_failures),
            )
            self._log_failure_details(item_failures)
            return ActionStatus.COMPLETED_WITH_FAILURES
        return ActionStatus.COMPLETED

    def _log_failure_details(self, item_failures: list[dict]) -> None:
        for failure in item_failures[:3]:
            record_id = failure.get("record_id", "unknown")[:8]
            reason = failure.get("reason")
            reason = "unknown" if reason is None else reason[:100]
            logger.warning("  record_id: %s  reason: %s", record_id, reason)
        if len(item_failures) > 3:
            logger.warning("  ... and %d more failure(s)", len(item_failures) - 3)

    def _handle_halted_action(
        self, action_name: str, start_time: datetime
    ) -> ActionExecutionResult:
        """Refuse to re-run an action that halted on purpose.

        Leaving the status FAILED is not enough on its own — there is no FAILED
        branch above it, so the action would run again and reach the same halt at
        the same cost.  Status and dispositions are left untouched: they are the
        evidence the halt exists to preserve.
        """
        duration = (datetime.now() - start_time).total_seconds()
        logger.error(
            "Action '%s' halted on an 'on_exhausted: raise' policy and was not re-run. "
            "The failure is deterministic — inspect it with 'agac dispositions', then "
            "resume with 'agac retry' or start over with 'agac run --fresh'.",
            action_name,
        )
        return ActionExecutionResult(
            success=False,
            status=ActionStatus.FAILED,
            error=AgentActionsError(
                f"Action '{action_name}' is halted by on_exhausted: raise — "
                f"resume with 'agac retry' or 'agac run --fresh'",
                context={"action": action_name, "halted": True},
            ),
            metrics=ExecutionMetrics(duration=duration),
        )

    def _handle_run_failure(
        self, params: ActionRunParams, error: Exception
    ) -> ActionExecutionResult:
        """Handle action run failure."""
        duration = (datetime.now() - params.start_time).total_seconds()
        self.deps.state_manager.update_status(
            params.action_name,
            ActionStatus.FAILED,
            execution_time=duration,
            error_message=str(error),
        )
        if is_submission_refused(error):
            self._warn_of_held_batches(params.action_name)
        self._write_failed_disposition(
            params.action_name, str(error), detail=_failure_marker(error)
        )

        if self.run_tracker is not None and self.run_id is not None:
            config = ActionCompleteConfig(
                run_id=self.run_id,
                action_name=params.action_name,
                status="failed",
                duration_seconds=duration,
                error=get_error_detail(error),
            )
            self.run_tracker.record_action_complete(config=config)

        return ActionExecutionResult(
            success=False,
            status=ActionStatus.FAILED,
            error=error,
            metrics=ExecutionMetrics(duration=duration),
        )

    def _warn_of_held_batches(self, action_name: str) -> None:
        """Name the files whose batches a refusal leaves out.

        Only a run that reaches batch_submitted collects, and an action a refusal
        fails never does: while the provider keeps refusing one file, the batches
        of the others wait, and the error names only the refused file.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return
        try:
            jobs = BatchRegistryManager(storage_backend, action_name).get_all_jobs()
        except Exception as read_err:
            logger.debug("Could not read batch registry for %s: %s", action_name, read_err)
            return
        held = sorted(
            {
                entry.parent_file_name or name
                for name, entry in jobs.items()
                if entry.is_in_flight or entry.awaits_collection
            }
        )
        if held:
            logger.warning(
                "Action '%s': the batches already out for %s wait, uncollected, while the "
                "provider refuses a file of the action; they are collected once a run gets "
                "every file sent. If the refusal persists, fix the file it names or take "
                "it out of the input.",
                action_name,
                ", ".join(held),
            )

    def _check_upstream_health(
        self, action_name: str, action_config: ActionConfigDict
    ) -> str | None:
        """Return the name of a failed/skipped upstream dependency, or None if healthy.

        Checks explicit dependencies and version sources (for merge/reduce actions). The
        join of a router and the result of a loop run without a branch that a guard left
        without a record: the other branches hold the other records.
        """
        deps_to_check = self._collect_upstream_deps(action_name, action_config)
        if not deps_to_check:
            return None

        if gathers(action_config):
            left = [dep for dep in deps_to_check if not self._was_left_empty(dep)]
            deps_to_check = left or deps_to_check

        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        for dep in deps_to_check:
            if self.deps.state_manager.is_failed(dep) or self.deps.state_manager.is_skipped(dep):
                return dep
            if storage_backend and self._has_blocking_disposition(
                storage_backend, dep, action_name
            ):
                return dep
        return None

    def _was_left_empty(self, action_name: str) -> bool:
        """Whether *action_name* was skipped because no record came to it or stayed in it, and
        not because an action above it failed."""
        state = self.deps.state_manager
        if not state.is_skipped(action_name):
            return False
        configs: dict[str, Any] = getattr(self.deps.action_runner, "action_configs", None) or {}
        seen: set[str] = set()
        above = [action_name]
        while above:
            name = above.pop()
            if name in seen:
                continue
            seen.add(name)
            if state.is_failed(name):
                return False
            above += self._collect_upstream_deps(name, configs.get(name, {}))
        return True

    def _collect_upstream_deps(
        self, action_name: str, action_config: ActionConfigDict
    ) -> list[str]:
        """Build list of upstream dependencies including version sources."""
        deps: list[str] = list(action_config.get("dependencies", []))

        # Version sources: {base}_{N} agents for merge/reduce actions
        vc_config = action_config.get("version_consumption_config")
        if vc_config and isinstance(vc_config, dict):
            source_base = vc_config.get("source")
            if source_base:
                prefix = f"{source_base}_"
                for action in self.deps.state_manager.execution_order:
                    if (
                        action.startswith(prefix)
                        and action[len(prefix) :].isdigit()
                        and action != action_name
                    ):
                        deps.append(action)
        return deps

    def _has_blocking_disposition(self, storage_backend: Any, dep: str, action_name: str) -> bool:
        """Check if dep has a blocking disposition (FAILED/SKIPPED without output).

        Stale dispositions (disposition set but output exists) are cleared as a
        defense-in-depth measure for reruns with lingering pre-Phase-5 state.
        """
        for disposition in (DISPOSITION_FAILED, DISPOSITION_SKIPPED):
            if not storage_backend.has_disposition(
                dep, disposition, record_id=NODE_LEVEL_RECORD_ID
            ):
                continue
            target_files = storage_backend.list_target_files(dep)
            if not target_files:
                return True
            # Stale: disposition exists but output also exists — clear it
            storage_backend.clear_disposition(dep, disposition, record_id=NODE_LEVEL_RECORD_ID)
            logger.warning(
                "Stale upstream %s disposition on '%s' — upstream has %d target file(s). "
                "Clearing; downstream '%s' will proceed.",
                disposition,
                dep,
                len(target_files),
                action_name,
            )
        return False

    def _drop_rows_read_from_nothing(
        self, action_name: str, action_config: ActionConfigDict
    ) -> None:
        """Forget a circuit-broken action's stored rows when an upstream it waits on holds none.

        A skip never rewrites stored output, so rows from before stay unless
        removed here. While every upstream still holds rows (a refused run carries
        them) they stand. Only the upstreams the circuit breaker judges: an action
        runs past a source it names only in its context scope, so rows it built
        while that source held nothing are not made stale by it holding nothing.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return
        workflow_actions = list(getattr(self.deps.state_manager, "execution_order", None) or [])
        upstreams = set(self._collect_upstream_deps(action_name, action_config))
        # Concrete actions only: `dependencies` may name a version base, which holds nothing.
        empty = next(
            (
                name
                for name in workflow_actions
                if name in upstreams
                and name != action_name
                and not self._holds_rows(storage_backend, name)
            ),
            None,
        )
        if empty is not None:
            self._forget_stored_rows(action_name, f"upstream '{empty}' holds no rows")

    def _forget_stored_rows(self, action_name: str, because: str) -> None:
        """Delete a skipped action's rows and what called them done; a failure only warns.

        Not under a repair, which touches only the records it names.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return
        if getattr(self.deps.action_runner, "retried_records", ()):
            return
        try:
            # Dispositions and checkpoints first: with the rows gone, carry-forward
            # falls back to checkpoint records and would serve them again.
            self.forget_what_it_did(action_name)
            deleted = storage_backend.delete_target(action_name)
        except Exception as e:
            logger.warning(
                "Could not delete stored rows of skipped '%s' (%s): %s", action_name, because, e
            )
            return
        if deleted:
            logger.info(
                "Deleted %d stored file(s) of skipped '%s': %s, so they were made from "
                "input that no longer exists",
                deleted,
                action_name,
                because,
            )

    @staticmethod
    def _holds_rows(storage_backend: Any, action_name: str) -> bool:
        """has_target_rows, read as True when the store cannot say: a wrong True only keeps
        rows."""
        try:
            return bool(storage_backend.has_target_rows(action_name))
        except Exception as e:
            logger.warning("Could not tell whether '%s' holds rows: %s", action_name, e)
            return True

    def _handle_dependency_skip(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        start_time: datetime,
        failed_dependency: str,
    ) -> ActionExecutionResult:
        """Handle action skip due to upstream dependency failure.

        State is set to ``"skipped"`` so transitive dependents also skip via
        ``is_skipped``.  ``success=True`` keeps independent branches alive.
        """
        dep_status = (
            "skipped" if self.deps.state_manager.is_skipped(failed_dependency) else "failed"
        )
        reason = f"{UPSTREAM_SKIP_PREFIX} '{failed_dependency}' {dep_status}"
        duration = (datetime.now() - start_time).total_seconds()
        self.deps.state_manager.update_status(
            action_name, ActionStatus.SKIPPED, skip_reason=reason, execution_time=duration
        )
        self._drop_rows_read_from_nothing(action_name, action_config)
        self._write_skipped_disposition(action_name, reason)
        total_actions = (
            len(self.deps.action_runner.execution_order)
            if hasattr(self.deps.action_runner, "execution_order")
            else 0
        )
        fire_event(
            ActionSkipEvent(
                action_name=action_name,
                action_index=action_idx,
                total_actions=total_actions,
                skip_reason=reason,
                mode=effective_run_mode(action_config),
            )
        )

        if self.run_tracker is not None and self.run_id is not None:
            config = ActionCompleteConfig(
                run_id=self.run_id,
                action_name=action_name,
                status="skipped",
                duration_seconds=duration,
                skip_reason=reason,
                action_type=self._tracked_type(action_name),
            )
            self.run_tracker.record_action_complete(config=config)

        return ActionExecutionResult(
            success=True, status=ActionStatus.SKIPPED, metrics=ExecutionMetrics(duration=duration)
        )

    def execute_action_sync(
        self,
        action_name: str,
        *,
        action_idx: int,
        action_config: ActionConfigDict,
        is_last_action: bool,
    ) -> ActionExecutionResult:
        """Execute a single action synchronously."""
        start_time = datetime.now()
        current_status = self.deps.state_manager.get_status(action_name)

        logger.debug(
            "Action execution starting",
            extra={
                "operation": "execute_action_start",
                "action_name": action_name,
                "action_idx": action_idx,
                "current_status": current_status,
                "is_last_action": is_last_action,
            },
        )

        current_status = self._maybe_invalidate_completed_status(
            action_name, action_config, current_status
        )

        if current_status in COMPLETED_STATUSES:
            should_skip, result = self._verify_completion_status(action_name)
            if should_skip:
                if result is None:
                    raise RuntimeError(
                        f"Action '{action_name}' marked completed but "
                        "_verify_completion_status returned no result"
                    )
                return result
            current_status = self.deps.state_manager.get_status(action_name)

        if current_status == ActionStatus.BATCH_SUBMITTED:
            checked = self._handle_batch_check(action_name, action_idx, action_config, start_time)
            if not self._answer_a_change_made_while_it_waited(action_name):
                return checked

        # A deliberate halt is not a failure to retry: refuse before any work.
        if action_is_halted(
            getattr(self.deps.action_runner, "storage_backend", None), action_name
        ):
            return self._handle_halted_action(action_name, start_time)

        # Circuit breaker: skip if any upstream dependency has failed.
        # Must run before any upstream output is read, to avoid reading corrupt data.
        failed_dep = self._check_upstream_health(action_name, action_config)
        if failed_dep is not None:
            return self._handle_dependency_skip(
                action_name, action_idx, action_config, start_time, failed_dep
            )

        skip = self.deps.skip_evaluator
        if skip.needs_previous_outputs() and skip.should_skip_action(
            action_config, self.deps.output_manager.get_previous_outputs(action_idx)
        ):
            return self._handle_action_skip(action_name, action_idx, action_config, start_time)

        return self._execute_action_run(
            ActionRunParams(
                action_name=action_name,
                action_idx=action_idx,
                action_config=action_config,
                is_last_action=is_last_action,
                start_time=start_time,
            )
        )

    async def execute_action_async(
        self,
        action_name: str,
        *,
        action_idx: int,
        action_config: ActionConfigDict,
        is_last_action: bool,
    ) -> ActionExecutionResult:
        """Execute a single action asynchronously."""
        start_time = datetime.now()
        current_status = self.deps.state_manager.get_status(action_name)

        logger.debug(
            "Action execution starting",
            extra={
                "operation": "execute_action_start",
                "action_name": action_name,
                "action_idx": action_idx,
                "current_status": current_status,
                "is_last_action": is_last_action,
            },
        )

        current_status = self._maybe_invalidate_completed_status(
            action_name, action_config, current_status
        )

        if current_status in COMPLETED_STATUSES:
            should_skip, result = self._verify_completion_status(action_name)
            if should_skip:
                if result is None:
                    raise RuntimeError(
                        f"Action '{action_name}' marked completed but "
                        "_verify_completion_status returned no result"
                    )
                return result
            current_status = self.deps.state_manager.get_status(action_name)

        if current_status == ActionStatus.BATCH_SUBMITTED:
            checked = await self._handle_batch_check_async(
                action_name, action_idx, action_config, start_time
            )
            if not self._answer_a_change_made_while_it_waited(action_name):
                return checked

        # A deliberate halt is not a failure to retry: refuse before any work.
        if action_is_halted(
            getattr(self.deps.action_runner, "storage_backend", None), action_name
        ):
            return self._handle_halted_action(action_name, start_time)

        # Circuit breaker: skip if any upstream dependency has failed.
        failed_dep = self._check_upstream_health(action_name, action_config)
        if failed_dep is not None:
            return self._handle_dependency_skip(
                action_name, action_idx, action_config, start_time, failed_dep
            )

        skip = self.deps.skip_evaluator
        if skip.needs_previous_outputs() and skip.should_skip_action(
            action_config, self.deps.output_manager.get_previous_outputs(action_idx)
        ):
            return self._handle_action_skip(action_name, action_idx, action_config, start_time)

        return await self._execute_action_run_async(
            ActionRunParams(
                action_name=action_name,
                action_idx=action_idx,
                action_config=action_config,
                is_last_action=is_last_action,
                start_time=start_time,
            )
        )

    def _compute_batch_wall_clock(self, action_name: str, fallback: float) -> float:
        """Compute wall-clock time from batch submission to now.

        Falls back to *fallback* when no readable ``batch_submitted_at`` is recorded.
        """
        details = self.deps.state_manager.get_status_details(action_name)
        submitted_at = details.get("batch_submitted_at")
        if submitted_at:
            try:
                submitted_dt = datetime.fromisoformat(submitted_at)
                return (datetime.now() - submitted_dt).total_seconds()
            except (ValueError, TypeError) as e:
                logger.debug("Could not parse submitted_at %r: %s", submitted_at, e)
        return fallback

    def _handle_batch_exception(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        start_time: datetime,
        error: Exception,
    ) -> ActionExecutionResult:
        """Record a halt raised while checking a batch; re-raise anything else.

        Only a halt is converted: `on_exhausted: raise`, `on_empty: error`, or a
        `terminal_failure`, or a batch its provider ended early, each raised once the
        file is written. An ordinary
        error keeps CHECKING_BATCH here and is raised, so the next run re-polls the
        existing job, but it leaves the node-level failed row every other action
        failure leaves: the workflow handler fails the action, and `agac retry`
        finds failures only in the disposition table.
        """
        if not (
            raised_by_exhaustion_policy(error)
            or _raised_by_on_empty_error(error)
            or raised_by_terminal_failure(error)
            or any(isinstance(link, BatchEndedEarlyError) for link in get_error_chain(error))
        ):
            self._write_failed_disposition(action_name, str(error))
            self._track_failure(action_name, (datetime.now() - start_time).total_seconds(), error)
            raise error
        return self._handle_run_failure(
            ActionRunParams(
                action_name=action_name,
                action_idx=action_idx,
                action_config=action_config,
                is_last_action=False,
                start_time=start_time,
            ),
            error,
        )

    def _handle_batch_check(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        start_time: datetime,
    ) -> ActionExecutionResult:
        """Handle batch job status checking (synchronous)."""
        self.deps.state_manager.update_status(action_name, ActionStatus.CHECKING_BATCH)
        output_directory = self._batch_output_directory(action_name)

        params = ActionRunParams(
            action_name=action_name,
            action_idx=action_idx,
            action_config=action_config,
            is_last_action=False,
            start_time=start_time,
        )
        pre_run_count = self._count_before_the_check(params)
        try:
            with self._counted(action_name) as counts:
                output_folder, batch_status = self.deps.batch_manager.handle_batch_agent(
                    action_name,
                    output_directory,
                    action_config,
                    workflow_metadata=self.deps.action_runner.workflow_metadata,
                )
        except Exception as e:
            return self._handle_batch_exception(
                action_name, action_idx, action_config, start_time, e
            )

        duration = (datetime.now() - start_time).total_seconds()
        return self._resolve_batch_outcome(
            action_name,
            action_idx,
            action_config,
            output_folder,
            batch_status,
            duration,
            pre_run_count,
            counts,
        )

    async def _handle_batch_check_async(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        start_time: datetime,
    ) -> ActionExecutionResult:
        """Handle batch job status checking (asynchronous)."""
        self.deps.state_manager.update_status(action_name, ActionStatus.CHECKING_BATCH)
        output_directory = self._batch_output_directory(action_name)

        params = ActionRunParams(
            action_name=action_name,
            action_idx=action_idx,
            action_config=action_config,
            is_last_action=False,
            start_time=start_time,
        )
        pre_run_count = self._count_before_the_check(params)
        try:
            with self._counted(action_name) as counts:
                output_folder, batch_status = await asyncio.to_thread(
                    self.deps.batch_manager.handle_batch_agent,
                    action_name,
                    output_directory,
                    action_config,
                    workflow_metadata=self.deps.action_runner.workflow_metadata,
                )
        except Exception as e:
            return self._handle_batch_exception(
                action_name, action_idx, action_config, start_time, e
            )

        duration = (datetime.now() - start_time).total_seconds()
        return self._resolve_batch_outcome(
            action_name,
            action_idx,
            action_config,
            output_folder,
            batch_status,
            duration,
            pre_run_count,
            counts,
        )

    def _count_before_the_check(self, params: ActionRunParams) -> int:
        """Track the check's start and return the action's row count before it, as ``_begin`` does.

        An error here ends the run (see ``_record_store_failure``).
        """
        try:
            self._track_action_start(params)
            return self._count_records_for_action(params.action_name)
        except Exception as error:
            self._record_store_failure(params.action_name, _elapsed(params), error, start=params)
            raise

    def _batch_output_directory(self, action_name: str) -> str:
        """Resolve the target output directory for a batch action."""
        workflow_name = self.deps.action_runner.workflow_name
        agent_io_path = Path(self.deps.action_runner.get_action_folder(workflow_name))
        return str(sandbox.run_dir(agent_io_path) / "target" / action_name)

    def _failed_batch_jobs(self, action_name: str) -> list[tuple[str, int]]:
        """This action's not-completed batch jobs, one per input file.

        action_config carries no batch_id — nothing in production writes one —
        so the registry is the only place the real ids and counts live. Entries
        without a usable record count are left out rather than reported with a
        guessed one: a fabricated count cannot be told from a real one, and
        this is the number someone reads to size an outage.

        Recovery entries are excluded — they re-submit a subset of a parent's
        records, so reporting them alongside the parent counts those records
        twice. Completed entries are excluded because this is the failure path.

        An unreadable registry warns and yields nothing, matching
        ``_write_failed_disposition`` rather than ``_count_records_for_action``:
        losing this event costs a detail, and ActionFailedEvent still reports
        the failure, so it is not worth failing the run over.
        """
        from agent_actions.llm.batch.core.batch_models import BatchStatus
        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            logger.warning("Cannot read batch registry for %s: no storage backend", action_name)
            return []
        try:
            jobs = BatchRegistryManager(storage_backend, action_name).get_all_jobs()
        except Exception as read_err:
            logger.warning("Could not read batch registry for %s: %s", action_name, read_err)
            return []

        return [
            (entry.batch_id, entry.record_count)
            for entry in jobs.values()
            if entry.parent_file_name is None
            and entry.record_count
            and entry.status != BatchStatus.COMPLETED
        ]

    def _resolve_batch_outcome(
        self,
        action_name: str,
        action_idx: int,
        action_config: ActionConfigDict,
        output_folder: str | None,
        batch_status: str,
        duration: float,
        pre_run_count: int,
        counts: RunCounts | None = None,
    ) -> ActionExecutionResult:
        """Map batch_manager result to status, events, and ActionExecutionResult.

        ``pre_run_count`` is the backend's ``rows_collected`` tally captured BEFORE
        the batch result was processed.  Used for the per-execution delta —
        see ``_handle_run_success`` for the rationale. ``counts`` holds what this
        check's collections found.
        """
        counts = counts or RunCounts()
        if batch_status == "completed":
            wall_clock = self._compute_batch_wall_clock(action_name, duration)
            final_status = self._resolve_completion_status(action_name)

            if final_status == ActionStatus.FAILED:
                # No BatchCompleteEvent here: _process_batch_results ran on this
                # same condition and finalize_batch_output fired one with the
                # real batch_id and counts. (The no_batches passthrough branch
                # reaches "completed" without it, and fires BatchPassthroughEvent.)
                return self._finalize_total_failure(
                    action_name, wall_clock, output_folder, execution_mode="batch"
                )

            if final_status == ActionStatus.SKIPPED:
                return self._handle_guard_all_filtered(
                    action_name,
                    action_idx,
                    action_config,
                    output_folder,
                    wall_clock,
                    execution_mode="batch",
                )

            record_count = self._count_after_the_run(action_name, wall_clock, pre_run_count)
            guard_skipped = counts.guard_skipped
            checks_failed = counts.checks_failed
            self.deps.state_manager.update_status(
                action_name,
                final_status,
                execution_time=wall_clock,
                execution_mode="batch",
                **self._completion_metadata(action_name, action_config, keep_stored=True),
            )
            # No BatchCompleteEvent here either: finalize_batch_output fired one
            # per input file with the real ids and counts. The no_batches
            # passthrough branch reaches "completed" without it and is covered
            # by BatchPassthroughEvent and ActionCompleteEvent.
            self._track_action_complete(action_name, wall_clock, final_status)
            return ActionExecutionResult(
                success=True,
                output_folder=output_folder,
                status=final_status,
                metrics=ExecutionMetrics(
                    duration=wall_clock,
                    tokens=self._tokens_used(action_name),
                    record_count=record_count,
                    guard_skipped=guard_skipped,
                    checks_failed=checks_failed,
                ),
            )

        if batch_status == "in_progress":
            # No BatchSubmittedEvent: this poll found the job still running and
            # submitted nothing. Reporting a submission here contradicts the
            # no-resubmit-on-resume behaviour.
            self.deps.state_manager.update_status(action_name, ActionStatus.BATCH_SUBMITTED)
            return ActionExecutionResult(
                success=True,
                status=ActionStatus.BATCH_SUBMITTED,
                metrics=ExecutionMetrics(duration=duration),
            )

        # Failed
        self.deps.state_manager.update_status(action_name, ActionStatus.FAILED)
        self._write_failed_disposition(action_name, f"Batch job for {action_name} failed")
        self._track_action_complete(action_name, duration, ActionStatus.FAILED)
        # One event per job, matching the success path: finalize_batch_output
        # fires per input file, so an action with several files reports each of
        # them by id. Aggregating into one event would leave batch_id blank for
        # exactly those actions — the symptom this branch exists to remove.
        failed_jobs = self._failed_batch_jobs(action_name)
        if not failed_jobs:
            # ActionFailedEvent already reports the failure, so saying nothing
            # here loses no signal — and the registry has no count to report
            # that would not be guesswork.
            # The specific cause, when it is a read failure, is logged above.
            logger.warning(
                "No BatchCompleteEvent for %s: batch registry lists no incomplete "
                "job with a record count",
                action_name,
            )
        wall_clock = self._compute_batch_wall_clock(action_name, duration)
        for batch_id, record_count in failed_jobs:
            fire_event(
                BatchCompleteEvent(
                    batch_id=batch_id,
                    action_name=action_name,
                    total=record_count,
                    completed=0,
                    failed=record_count,
                    elapsed_time=wall_clock,
                )
            )
        return ActionExecutionResult(
            success=False,
            status=ActionStatus.FAILED,
            error=Exception(f"Batch job for {action_name} failed"),
            metrics=ExecutionMetrics(duration=duration),
        )

    def _clear_stale_node_disposition(self, action_name: str) -> None:
        """Delete every NODE_LEVEL disposition row for the action (all types, not just SKIPPED).

        Anything present here is prior-round and by definition stale — the
        current round has not yet stamped anything. Storage errors propagate:
        swallowing them would let a stale row survive and
        ``_resolve_completion_status`` would misclassify a successful run as
        SKIPPED. Per-record dispositions are keyed on their real ``source_guid``
        and are unaffected.
        """
        storage_backend = getattr(self.deps.action_runner, "storage_backend", None)
        if storage_backend is None:
            return
        storage_backend.clear_disposition(
            action_name=action_name,
            record_id=NODE_LEVEL_RECORD_ID,
        )

    def _start_work(self, params: ActionRunParams) -> None:
        """Set the action running, recording what the work it starts is answered under."""
        self._clear_stale_node_disposition(params.action_name)
        answered_under = self._answered_under(params.action_name, params.action_config)
        details = self.deps.state_manager.get_status_details(params.action_name)
        # Resuming beside answers kept from another config: what this run answers mixes in.
        mixed = isinstance(details.get(KEPT_ANSWERS_UNDER), dict) and bool(
            _edits_since(answered_under, params.action_config)
        )
        staged = self._staged_input(params.action_name, params.action_config)
        limits = {
            "record_limit": resolve_record_limit(params.action_config)[0],
            "file_limit": resolve_file_limit(params.action_config)[0],
        }
        if getattr(self.deps.action_runner, "retried_records", ()):
            # A retry walks none of the input that came, or was held back, since that run.
            staged = details.get(INPUT_AT_START, staged)
            limits = details.get(LIMITS_AT_START, limits)
        self.deps.state_manager.update_status(
            params.action_name,
            ActionStatus.RUNNING,
            **{
                ANSWERED_UNDER: answered_under,
                INPUT_AT_START: staged,
                LIMITS_AT_START: limits,
                **({ANSWERS_UNDER_MORE_THAN_ONE_CONFIG: True} if mixed else {}),
            },
        )
        self._track_action_start(params)

    def _begin(self, params: ActionRunParams) -> int:
        """Start the action's work and return its row count before it runs.

        An error here ends the run, since the store is not answering (see
        ``_record_store_failure``).
        """
        try:
            self._start_work(params)
        except Exception as error:
            self._record_store_failure(params.action_name, _elapsed(params), error, start=params)
            raise
        try:
            count = self._count_records_for_action(params.action_name)
        except Exception as error:
            self._record_store_failure(params.action_name, _elapsed(params), error)
            raise
        return count

    def _count_after_the_run(self, action_name: str, duration: float, pre_run_count: int) -> int:
        """Rows this execution produced, counted before the action is marked complete.

        An error here ends the run (see ``_record_store_failure``). Counted after the
        action was marked complete, it left the action complete with its readers
        never run, and nothing for ``agac retry`` to repair.
        """
        try:
            return self._records_written_this_run(action_name, pre_run_count)
        except Exception as error:
            self._record_store_failure(action_name, duration, error)
            raise

    def _record_store_failure(
        self,
        action_name: str,
        duration: float,
        error: Exception,
        *,
        start: ActionRunParams | None = None,
    ) -> None:
        """Mark the action failed with a store *error* that ends the run outside its handler.

        The store cannot be asked to hold a failure row, so the status and the run
        history say why, and ``agac retry`` re-runs the action as a failure of its own.
        Recording never replaces *error* with an error of its own. *start* is given
        when the action's start was never tracked, so the run history has an entry.
        """
        try:
            self.deps.state_manager.update_status(
                action_name,
                ActionStatus.FAILED,
                execution_time=duration,
                error_message=str(error),
            )
        except Exception as unrecorded:
            logger.warning(
                "Could not record %s as failed (%s); the run still ends on: %s",
                action_name,
                unrecorded,
                error,
            )
        self._track_failure(action_name, duration, error, start=start)

    def _track_failure(
        self,
        action_name: str,
        duration: float,
        error: Exception,
        *,
        start: ActionRunParams | None = None,
    ) -> None:
        """Add the action's failure to the run history, never replacing *error* with another."""
        if self.run_tracker is None or self.run_id is None:
            return
        try:
            if start is not None:
                self._track_action_start(start)
            self.run_tracker.record_action_complete(
                config=ActionCompleteConfig(
                    run_id=self.run_id,
                    action_name=action_name,
                    status="failed",
                    duration_seconds=duration,
                    error=get_error_detail(error),
                )
            )
        except Exception as unrecorded:
            logger.warning(
                "Could not add %s's failure to the run history (%s); the run still ends on: %s",
                action_name,
                unrecorded,
                error,
            )

    def _execute_action_run(self, params: ActionRunParams) -> ActionExecutionResult:
        """Execute action run (synchronous)."""
        # Snapshot must surface storage errors loudly (no silent 0 fallback).
        # Both pre-run and post-run snapshots are intentionally OUTSIDE the
        # except clause below: only failures of the action's own work (reading
        # its input, a version merge's correlation included, and running it)
        # are funneled through _handle_run_failure. A store error in either
        # ends the run with the action failed (_record_store_failure).
        pre_run_count = self._begin(params)

        try:
            corpus = self._index_action_corpus(params)
            correlated_input = self.deps.output_manager.resolve_correlated_input(
                params.action_idx,
                repairing=bool(getattr(self.deps.action_runner, "retried_records", ())),
            )
            with self._counted(params.action_name) as counts:
                output_folder = self.deps.action_runner.run_action(
                    params.action_config,
                    params.action_name,
                    None,
                    params.action_idx,
                    correlated_input=correlated_input,
                )
        except AllVersionsFilteredError as avf:
            return self._handle_all_versions_filtered(params, avf)
        except NoInputFilesError as nothing:
            return self._handle_no_input(params, nothing)
        except Exception as e:
            return self._handle_run_failure(params, e)

        self._forget_records_no_longer_staged(params.action_name, params.action_config)
        self._note_action_corpus_change(params, corpus)
        duration = (datetime.now() - params.start_time).total_seconds()
        batch_status = self._check_batch_submission(
            params.action_name,
            params.action_idx,
            configured_run_mode=effective_run_mode(params.action_config),
        )
        return self._handle_run_success(
            params, output_folder, duration, batch_status, pre_run_count, counts
        )

    async def _execute_action_run_async(self, params: ActionRunParams) -> ActionExecutionResult:
        """Execute action run (asynchronous)."""
        # See sync counterpart for the rationale on snapshot placement.
        pre_run_count = self._begin(params)

        try:
            corpus = await asyncio.to_thread(self._index_action_corpus, params)
            correlated_input = self.deps.output_manager.resolve_correlated_input(
                params.action_idx,
                repairing=bool(getattr(self.deps.action_runner, "retried_records", ())),
            )
            with self._counted(params.action_name) as counts:
                output_folder = await asyncio.to_thread(
                    self.deps.action_runner.run_action,
                    params.action_config,
                    params.action_name,
                    None,
                    params.action_idx,
                    correlated_input=correlated_input,
                )
        except AllVersionsFilteredError as avf:
            return self._handle_all_versions_filtered(params, avf)
        except NoInputFilesError as nothing:
            return self._handle_no_input(params, nothing)
        except Exception as e:
            return self._handle_run_failure(params, e)

        self._forget_records_no_longer_staged(params.action_name, params.action_config)
        self._note_action_corpus_change(params, corpus)
        duration = (datetime.now() - params.start_time).total_seconds()
        batch_status = self._check_batch_submission(
            params.action_name,
            params.action_idx,
            configured_run_mode=effective_run_mode(params.action_config),
        )
        return self._handle_run_success(
            params, output_folder, duration, batch_status, pre_run_count, counts
        )

    def _index_action_corpus(self, params: ActionRunParams) -> "CorpusIndex | None":
        """Index the records a retrieve step's ``from:`` action processed, before the step runs.

        Every record of the step then searches this one index. None for any other action.
        """
        spec = builtin_tool(params.action_config)  # type: ignore[arg-type]
        if spec is None or spec["tool"] != RETRIEVE or searches_base(spec):
            return None
        from agent_actions.knowledge.api import index_action_corpus

        index = index_action_corpus(
            self._corpus_folder(params.action_name),
            spec["corpus"],
            spec["methods"],
            _stored_rows(self.deps.action_runner.storage_backend, spec["corpus"]["action"]),
            label=step_label(spec, params.action_name),
        )
        register_corpus(params.action_name, index)
        return index

    def _note_action_corpus_change(
        self, params: ActionRunParams, index: "CorpusIndex | None"
    ) -> None:
        """Say once per run how the corpus differs from what the step's kept answers searched.

        Read once the step ran: an answer it gave again in this run searched *index*.
        """
        if index is None:
            return
        from agent_actions.knowledge.api import action_corpus_change

        step = params.action_name
        answers = [
            (row["source_guid"], answer["index"])
            for row in _stored_rows(self.deps.action_runner.storage_backend, step)
            if isinstance(row.get("source_guid"), str)
            and isinstance(answer := (row.get("content") or {}).get(step), dict)
            and isinstance(answer.get("index"), str)
        ]
        try:
            change = action_corpus_change(self._corpus_folder(step), index, answers)
        except (OSError, sqlite3.Error) as error:
            logger.warning("%s: could not compare the records with older answers: %s", step, error)
            return
        spec = builtin_tool(params.action_config)  # type: ignore[arg-type]
        note = change.message(step, step_label(spec or {}, step))
        # A run with --wait makes several passes; it says so on the first.
        if note is not None and first_knowledge_warning(step):
            logger.log(*note)

    def _corpus_folder(self, step: str) -> Path:
        from agent_actions.knowledge.action_corpus import corpus_folder

        runner = self.deps.action_runner
        io_dir = Path(runner.get_action_folder(runner.workflow_name))
        return corpus_folder(sandbox.run_dir(io_dir), step)

    def __repr__(self):
        return f"ActionExecutor(deps={self.deps})"

    def _check_batch_submission(
        self,
        action_name: str,
        action_idx: int,
        configured_run_mode: RunMode | None = None,
    ) -> str | None:
        """Check if batch jobs were submitted."""
        workflow_name = self.deps.action_runner.workflow_name
        agent_io_path = Path(self.deps.action_runner.get_action_folder(workflow_name))
        return cast(
            str | None,
            self.deps.batch_manager.check_batch_submission(
                action_name, action_idx, agent_io_path, configured_run_mode=configured_run_mode
            ),
        )
