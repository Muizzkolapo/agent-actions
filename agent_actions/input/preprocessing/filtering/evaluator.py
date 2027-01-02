"""Unified guard evaluation for batch and online modes."""

import logging
import threading
from dataclasses import dataclass, replace
from typing import Any

from agent_actions.errors import (
    ConfigurationError,
    FunctionNotFoundError,
    GuardNotAppliedError,
    GuardNotEvaluatedError,
    mark_action_fatal,
)
from agent_actions.errors.configuration import ConfigValidationError
from agent_actions.guards.consolidated_guard import (
    _UNSUPPORTED_GUARD_BEHAVIORS as _UNSUPPORTED_BEHAVIORS,
)
from agent_actions.guards.consolidated_guard import (
    GuardBehavior,
)
from agent_actions.input.preprocessing.filtering.guard_filter import (
    DEFAULT_GUARD_TIMEOUT,
    ErrorCategory,
    FilterItemRequest,
    FilterResult,
    GuardFilter,
    get_global_guard_filter,
)
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events.validation_events import (
    GuardEvaluationErrorEvent,
    GuardEvaluationTimeoutEvent,
)
from agent_actions.record.elsewhere import runs_again, until_of
from agent_actions.utils.constants import RUNTIME_BUS_NAMESPACES
from agent_actions.utils.readonly import ReadOnlyError
from agent_actions.utils.safe_format import get_error_chain, safe_format_error
from agent_actions.utils.udf_management.tooling import execute_user_defined_function

logger = logging.getLogger(__name__)


def _record_namespaces(content: dict[str, Any], resolved: dict[str, Any]) -> dict[str, Any]:
    """Record content minus the framework namespaces *resolved* answered with its own.

    A record can carry a copy of one, taken when the record was written and possibly
    older than the pool; the resolved one is the run's current answer and wins. That is
    a namespace shadowing a namespace, so both sides must be one — a *field* whose name
    happens to match is somebody's data and is left alone:

    - a first-stage record's content is the user's staging row, so ``source`` there can
      be a string they staged;
    - a version-merge tool spreads its output flat instead of under its action name, so
      ``version`` or ``source`` can be that tool's own output field;
    - a dependency's ``output_field`` is promoted into the context by name, which puts
      keys there that no resolver produced.

    Taking such a key away leaves the clause reading a missing field, which counts as
    *not matched* — a silent filter rather than an error.

    The *resolved* side of the shape test is defensive: every writer of one of these keys
    into the context writes a namespace or nothing, so today it only restates presence. It
    is what keeps a future writer of a scalar from displacing a record's key silently.
    """
    return {
        key: value
        for key, value in content.items()
        if not (
            key in RUNTIME_BUS_NAMESPACES
            and isinstance(value, dict)
            and isinstance(resolved.get(key), dict)
        )
    }


@dataclass
class GuardResult:
    """Result of guard evaluation."""

    should_execute: bool
    behavior: GuardBehavior | None = None
    error: str | None = None
    matched: bool = True

    @classmethod
    def passed(cls) -> "GuardResult":
        """Guard passed - item should be executed."""
        return cls(should_execute=True, matched=True)

    @classmethod
    def skipped(cls, error: str | None = None) -> "GuardResult":
        """Guard failed with skip behavior - use passthrough."""
        return cls(should_execute=False, behavior=GuardBehavior.SKIP, matched=False, error=error)

    @classmethod
    def filtered(cls, error: str | None = None) -> "GuardResult":
        """Guard failed with filter behavior - exclude entirely."""
        return cls(should_execute=False, behavior=GuardBehavior.FILTER, matched=False, error=error)

    @classmethod
    def warned(cls) -> "GuardResult":
        """Guard failed with warn behavior - proceed but flag for logging."""
        return cls(should_execute=True, behavior=GuardBehavior.WARN, matched=False)

    @classmethod
    def from_filter_result(
        cls, filter_result: FilterResult, behavior: GuardBehavior, passthrough_on_error: bool
    ) -> "GuardResult":
        """Create GuardResult from FilterResult."""
        if not filter_result.success:
            # Semantic errors bypass passthrough_on_error — the condition itself is broken.
            if filter_result.error_category == ErrorCategory.SEMANTIC:
                logger.warning(
                    "Guard: semantic error in condition, applying '%s' behavior: %s",
                    behavior,
                    filter_result.error,
                )
                if behavior == GuardBehavior.WARN:
                    return cls.warned()
                if behavior == GuardBehavior.SKIP:
                    return cls.skipped(error=filter_result.error)
                return cls.filtered(error=filter_result.error)

            # DATA/TIMEOUT errors respect passthrough_on_error (existing behavior)
            if passthrough_on_error:
                logger.debug(
                    "Guard: condition evaluation failed, proceeding "
                    "(passthrough_on_error=True): %s",
                    filter_result.error,
                )
                return cls.passed()
            logger.warning(
                "Guard: condition evaluation failed, applying behavior '%s' "
                "(passthrough_on_error=False): %s",
                behavior,
                filter_result.error,
            )
            if behavior == GuardBehavior.WARN:
                return cls.warned()
            if behavior == GuardBehavior.SKIP:
                return cls.skipped(error=filter_result.error)
            return cls.filtered(error=filter_result.error)

        if not filter_result.matched:
            logger.debug("Guard: condition not matched, behavior='%s'", behavior)
            if behavior == GuardBehavior.WARN:
                return cls.warned()
            if behavior == GuardBehavior.SKIP:
                return cls.skipped()
            return cls.filtered()

        return cls.passed()


# Internal key of a guard: the condition that must hold for the guard to stop a record.
_UNLESS_KEY = "_unless"


def guard_of(agent_config: dict[str, Any]) -> dict[str, Any] | None:
    """The guard of an action, as :meth:`GuardEvaluator.evaluate` takes it.

    The guard of a loop runs a record again unless its ``until`` holds, and ``until`` does
    not hold when the check gave no value for the field that it reads, or did not run.
    """
    guard: dict[str, Any] | None = agent_config.get("guard")
    if not guard or not runs_again(agent_config):
        return guard
    return {**guard, _UNLESS_KEY: until_of(guard["clause"])}


def reclassify_missing_field_error(filter_result: FilterResult, clause: str) -> FilterResult:
    """Reclassify DATA errors for missing fields in namespaced content.

    With namespaced content, guard conditions must use dotted paths
    (e.g., ``validate.pass == false``).  Two cases are handled:

    1. **Flat field with namespace match** — the field exists inside a
       namespace but was referenced without the prefix.  Reclassified as
       SEMANTIC so the guard behavior always applies (bypasses
       ``passthrough_on_error``).
    2. **Genuinely missing field** — the field does not exist anywhere.
       Treated as *condition not matched* so the guard behavior applies
       instead of silently passing.

    This is a standalone function so it can be called from any guard
    evaluation path.
    """
    if (
        filter_result.success
        or filter_result.error_category != ErrorCategory.DATA
        or not filter_result.error
    ):
        return filter_result

    # Only reclassify MissingFieldError-originated errors
    if "does not exist in the data" not in filter_result.error:
        return filter_result

    if "Did you mean:" in filter_result.error:
        # Flat field reference that exists in a namespace → semantic error
        logger.warning(
            "Guard: flat field reference in condition '%s'. "
            "Content is namespaced — use dotted paths (e.g., action_name.field). %s",
            clause,
            filter_result.error,
        )
        return FilterResult(
            success=False,
            error=filter_result.error,
            error_category=ErrorCategory.SEMANTIC,
            execution_time=filter_result.execution_time,
        )

    # Field genuinely missing → treat as condition not matched
    logger.debug(
        "Guard: field not found in condition '%s', treating as not matched: %s",
        clause,
        filter_result.error,
    )
    return FilterResult(
        success=True,
        matched=False,
        error=filter_result.error,
        execution_time=filter_result.execution_time,
    )


def _readonly_bus(context: Any) -> Any:
    """A read-only view of the guard context, still a Bus so the UDF keeps require()."""
    from agent_actions.utils.udf_management.bus import ReadOnlyBus

    return ReadOnlyBus(context) if isinstance(context, dict) else context


def _refused_write(error: Exception) -> ReadOnlyError | None:
    """The view's refusal, if the UDF let it escape or raised while handling it."""
    return next((link for link in get_error_chain(error) if isinstance(link, ReadOnlyError)), None)


def _raised_after(error: Exception, refusal: ReadOnlyError) -> str:
    """What the UDF raised in the refusal's place, so a bug of its own there is not hidden."""
    raised = error.__cause__ or error
    if raised is refusal:
        return ""
    return (
        f" After the refused write it raised {type(raised).__name__}: {safe_format_error(raised)}."
    )


class GuardEvaluator:
    """Unified guard evaluation for batch and online modes."""

    def __init__(self, guard_filter: GuardFilter | None = None):
        """Initialize GuardEvaluator."""
        self._filter = guard_filter or get_global_guard_filter()

    def evaluate(
        self,
        item: Any,
        guard_config: dict[str, Any] | None,
        context: dict[str, Any] | None = None,
        conditional_clause: str | None = None,
        conditional_clause_passthrough_on_error: bool = True,
        record_id: str | None = None,
    ) -> GuardResult:
        """Evaluate guard conditions, optionally with full context.

        When *context* is provided, item content is merged with context data
        (passthrough fields, source data) before evaluation.  When *context*
        is ``None``, evaluation uses the item directly. *record_id* names the
        record in what is reported when its guard cannot be evaluated.
        """
        if context is not None:
            eval_data = self._build_evaluation_context(item, context)
        else:
            eval_data = item

        if conditional_clause:
            result = self._evaluate_conditional_clause(
                eval_data,
                conditional_clause,
                passthrough_on_error=conditional_clause_passthrough_on_error,
            )
            if result is not None:
                return result

        return self._evaluate_guard(eval_data, guard_config, record_id)

    def _evaluate_conditional_clause(
        self, context: Any, conditional_clause: str, passthrough_on_error: bool = True
    ) -> GuardResult | None:
        """Evaluate legacy UDF conditional clause; returns None if passed, GuardResult.skipped() if
        failed."""
        clause = (conditional_clause or "").lower()
        if not clause:
            return None

        # Read-only, since `context` holds the record's own namespaces by reference. Built
        # outside the handler below: that passes a record whose UDF raised, and a record
        # the UDF could not be shown has not been judged by it at all. Fatal to the action
        # unless a caller can fail the one record: taken as one file's failure, the file's
        # records go missing while the action completes.
        try:
            view = _readonly_bus(context)
        except Exception as e:
            raise mark_action_fatal(
                GuardNotAppliedError(
                    f"Guard UDF '{clause}' was not run: its input could not be made read-only "
                    f"({type(e).__name__}: {e}). A record the guard has not judged is not "
                    "passed to the action.",
                    context={
                        "udf_name": clause,
                        "operation": "evaluate_conditional_clause",
                        "failed_field": "guard",
                    },
                    cause=e,
                )
            ) from e

        try:
            if not execute_user_defined_function(clause, view):
                logger.debug("Guard: conditional_clause '%s' evaluated to False, skipping", clause)
                return GuardResult.skipped()
        except FunctionNotFoundError as e:
            # Not an execution error, so passthrough does not apply: the guard named a
            # function that does not exist, and admitting every record on a name the
            # config got wrong is the silent no-op #1188 would otherwise have opened.
            raise ConfigurationError(
                f"Guard UDF '{clause}' is not registered. Name the function as it is "
                "registered, with no module prefix; `agac list-udfs` prints the names.",
                context={
                    "udf_name": clause,
                    "operation": "evaluate_conditional_clause",
                    "failed_field": "guard",
                },
            ) from e
        except Exception as e:
            refusal = _refused_write(e)
            if refusal is not None:
                # Not passed through: the UDF gave no answer, so passing would apply no
                # guard to any record the write recurs on. Fatal, because one file's
                # failure is taken alone and its records go missing from a completed action.
                raise mark_action_fatal(
                    ConfigurationError(
                        f"Guard UDF '{clause}' wrote to its input, so it gave no answer and "
                        f"no record is passed to the action unjudged."
                        f"{_raised_after(e, refusal)} {refusal}",
                        context={
                            "udf_name": clause,
                            "operation": "evaluate_conditional_clause",
                            "failed_field": "guard",
                        },
                        cause=e,
                    )
                ) from e
            if not passthrough_on_error:
                logger.warning(
                    "Guard: conditional_clause '%s' raised %s: %s — skipping record "
                    "(passthrough_on_error=False)",
                    clause,
                    type(e).__name__,
                    e,
                )
                return GuardResult.skipped(error=str(e))
            logger.warning(
                "Guard: conditional_clause '%s' raised %s: %s — passing record "
                "(legacy conditional_clause uses passthrough-on-error semantics)",
                clause,
                type(e).__name__,
                e,
            )

        return None

    def _evaluate_guard(
        self, context: Any, guard_config: dict[str, Any] | None, record_id: str | None = None
    ) -> GuardResult:
        """Evaluate guard condition against context data."""
        if not guard_config:
            return GuardResult.passed()

        unless = guard_config.get(_UNLESS_KEY)
        clause = unless or guard_config.get("clause")
        if not clause:
            return GuardResult.passed()

        behavior_str = guard_config.get("behavior", "filter")
        if behavior_str in _UNSUPPORTED_BEHAVIORS:
            raise ConfigValidationError(
                "behavior",
                f"Guard behavior '{behavior_str}' is not supported in guard evaluation. "
                f"Only 'skip', 'filter', and 'warn' are valid on_false values for guards.",
                context={"behavior": behavior_str},
            )
        behavior = GuardBehavior(behavior_str)
        passthrough_on_error = guard_config.get("passthrough_on_error", True)
        timeout = guard_config.get("timeout") or DEFAULT_GUARD_TIMEOUT

        try:
            eval_context = self._prepare_eval_context(context)

            request = FilterItemRequest(data=eval_context, condition=clause, timeout=timeout)
            filter_result = self._filter.filter_item(request)
            if filter_result.error_category == ErrorCategory.TIMEOUT:
                return _out_of_time(clause, behavior, timeout, record_id)

            filter_result = reclassify_missing_field_error(filter_result, clause)
            if unless and filter_result.success:
                # Not `NOT (...)`: over an action that did not run, that is no more true.
                filter_result = replace(filter_result, matched=not filter_result.matched)

            return GuardResult.from_filter_result(filter_result, behavior, passthrough_on_error)

        except (ValueError, TypeError, KeyError, AttributeError) as e:
            # No value of a record raises here: the filter turned those into a result.
            fire_event(
                GuardEvaluationErrorEvent(guard_clause=clause, error=f"{type(e).__name__}: {e}")
            )
            if passthrough_on_error:
                logger.warning(
                    "Guard evaluation raised %s but passthrough_on_error=True — passing record. "
                    "clause=%s, error=%s",
                    type(e).__name__,
                    clause,
                    e,
                )
                return GuardResult.passed()
            logger.warning("Guard: guard condition evaluation exception: %s", e)
            if behavior == GuardBehavior.WARN:
                return GuardResult.warned()
            if behavior == GuardBehavior.SKIP:
                return GuardResult.skipped(error=str(e))
            return GuardResult.filtered(error=str(e))

    def _prepare_eval_context(self, context: Any) -> dict[str, Any]:
        """Promote content namespaces to top-level keys for guard evaluation.

        With namespaced content, each action's output is a nested dict::

            {"content": {"action_a": {"field": "val"}, "action_b": {...}}}

        After promotion, guard conditions use dotted paths to access fields::

            action_a.field == "val"
        """
        if isinstance(context, dict):
            if "content" in context and isinstance(context["content"], dict):
                result = {k: v for k, v in context.items() if k != "content"}
                result.update(context["content"])
                return result
            return context

        return {"_raw": context}

    def _build_evaluation_context(self, item: Any, context: dict[str, Any]) -> dict[str, Any]:
        """Merge item content with full context for Phase 2 evaluation.

        Namespaced content in ``item["content"]`` is promoted to top-level keys
        so guard conditions can use dotted paths (e.g., ``action.field``).

        An action's own namespace comes from the record, which holds the in-flight
        value. A framework namespace comes from *context* where *context* resolved
        one, and from the record otherwise — see ``_record_namespaces``.
        """
        eval_data = {}

        if context:
            eval_data.update(context)

        if isinstance(item, dict):
            if "content" in item and isinstance(item["content"], dict):
                # Content fields take precedence over top-level fields
                for k, v in item.items():
                    if k != "content":
                        eval_data[k] = v
                eval_data.update(_record_namespaces(item["content"], context))
            else:
                eval_data.update(_record_namespaces(item, context))
        elif item is not None:
            eval_data["_raw"] = item

        return eval_data


def _out_of_time(
    clause: str, behavior: GuardBehavior, timeout: float, record_id: str | None
) -> GuardResult:
    """A guard with no verdict in its time: a warn guard runs the record, any other fails it.

    Not ``passthrough_on_error``: passing or turning the record away would make the same
    record's result depend on the machine's load, with nothing to find it by afterwards.
    """
    fire_event(
        GuardEvaluationTimeoutEvent(
            guard_clause=clause, timeout_seconds=timeout, record_id=record_id or ""
        )
    )
    if behavior == GuardBehavior.WARN:
        return GuardResult.passed()
    raise GuardNotEvaluatedError(
        f"Guard '{clause}' gave no verdict on record {record_id} within {timeout}s, so the "
        "record is failed rather than passed or turned away; `agac retry` runs it again. "
        "If it recurs, give the guard more time with its `timeout:` key.",
        context={
            "guard_clause": clause,
            "timeout_seconds": timeout,
            "record_id": record_id,
            "failed_field": "guard",
        },
    )


# Thread-safe singleton
_GLOBAL_GUARD_EVALUATOR: GuardEvaluator | None = None
_GUARD_EVALUATOR_LOCK = threading.Lock()


def get_guard_evaluator() -> GuardEvaluator:
    """Get the global GuardEvaluator instance (thread-safe)."""
    global _GLOBAL_GUARD_EVALUATOR
    if _GLOBAL_GUARD_EVALUATOR is None:
        with _GUARD_EVALUATOR_LOCK:
            if _GLOBAL_GUARD_EVALUATOR is None:
                _GLOBAL_GUARD_EVALUATOR = GuardEvaluator()
    return _GLOBAL_GUARD_EVALUATOR


def reset_guard_evaluator() -> None:
    """Drop the global evaluator so the next caller rebuilds it.

    The evaluator captures a guard filter at construction, so it must be
    dropped whenever that filter is retired — otherwise it keeps submitting to
    a thread pool that has already been shut down.
    """
    global _GLOBAL_GUARD_EVALUATOR
    with _GUARD_EVALUATOR_LOCK:
        _GLOBAL_GUARD_EVALUATOR = None
