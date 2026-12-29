"""Online (synchronous) invocation strategy with retry and expectation recovery."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from agent_actions.llm.providers.usage_tracker import MAIN, REPAIR, counted_as
from agent_actions.processing.invocation.result import InvocationResult
from agent_actions.processing.invocation.strategy import InvocationStrategy
from agent_actions.processing.prepared_task import PreparedTask
from agent_actions.processing.task_preparer import write_trace_row
from agent_actions.processing.types import (
    ExpectationsMetadata,
    RecoveryMetadata,
    RetryMetadata,
)
from agent_actions.utils import deep_json
from agent_actions.utils.json_safety import whole_characters

if TYPE_CHECKING:
    from agent_actions.expectations.service import ExpectationService
    from agent_actions.processing.recovery.retry import RetryResult, RetryService
    from agent_actions.processing.types import ProcessingContext

logger = logging.getLogger(__name__)


class OnlineStrategy(InvocationStrategy):
    """Synchronous LLM invocation with retry and expectation recovery."""

    def __init__(
        self,
        retry_service: RetryService | None = None,
        expectation_service: ExpectationService | None = None,
    ):
        self._retry_service = retry_service
        self._expectation_service = expectation_service

    def invoke(
        self,
        task: PreparedTask,
        context: ProcessingContext,
    ) -> InvocationResult:
        """Execute LLM synchronously with optional retry and expectation recovery."""
        if not task.should_execute:
            if task.is_passthrough:
                return InvocationResult.skipped(
                    passthrough_data=task.original_content,
                    passthrough_fields=task.passthrough_fields,
                )
            return InvocationResult.filtered()

        recovery_metadata = RecoveryMetadata()
        retry_service = self._retry_service
        # Chosen once: every retry and repair call of this record writes the same schema.
        dispatched = self._dispatched_schema(task, context)
        attempts = 0
        # The attempt whose response a repair loop ships: the last that answered. A
        # repair call that fails leaves it on the attempt before.
        answered: int | None = None

        def generate(prompt: str) -> tuple[Any, bool]:
            nonlocal attempts, answered
            attempt, attempts = attempts, attempts + 1
            # Under an expectation repair loop this runs once per iteration. Each
            # repair prompt gets its own trace row; prepare stored the first.
            if attempt:
                write_trace_row(
                    context,
                    record_id=task.target_id,
                    source_guid=task.source_guid,
                    prompt=prompt,
                    llm_context=task.llm_context,
                    attempt=attempt,
                )
            # Shipped metadata must describe the generation that ships, not a
            # discarded earlier one.
            recovery_metadata.retry = None
            with counted_as(REPAIR if attempt else MAIN):
                if retry_service:
                    response, executed, _ = self._invoke_with_retry(
                        task, context, recovery_metadata, retry_service, prompt, dispatched
                    )
                else:
                    response, executed = self._call_llm(task, context, prompt, dispatched)
            # On this attempt's row, so a response the loop discards is kept beside
            # the prompt that drew it.
            if executed and response is not None:
                answered = attempt
                if context.storage_backend is not None:
                    context.storage_backend.update_prompt_trace_response(
                        action_name=context.agent_name,
                        record_id=task.target_id,
                        response_text=whole_characters(
                            deep_json.dumps(response, ensure_ascii=False, default=str)
                        ),
                        attempt=attempt,
                    )
            return response, executed

        if self._expectation_service:
            run = self._expectation_service.execute(
                generate,
                task.formatted_prompt,
                context=f"action={context.agent_name}",
                llm_context=task.llm_context,
            )
            response, executed = run.response, run.executed
            # Annotatable on the same terms the service validated on: the
            # response has to hold records, one per verdict.
            verdicts = run.suite_results or []
            # Annotatable only where a verdict can actually be attached: every
            # element must be a mapping, one per verdict. A malformed element
            # still gets a verdict from the service, but nothing to hold it.
            annotatable = bool(verdicts) and (
                (isinstance(response, dict) and len(verdicts) == 1)
                or (
                    isinstance(response, list)
                    and len(response) == len(verdicts)
                    and all(isinstance(record, dict) for record in response)
                )
            )
            if run.exhausted and (not executed or not annotatable):
                # Exhaustion with nothing annotatable (fail mode, or return_last
                # ending on a non-record) routes to the tombstone channel.
                response, executed = None, False
                recovery_metadata.expectations = ExpectationsMetadata(
                    attempts=run.iterations,
                    failed=(
                        [o.id for o in run.suite_result.failed if o.severity == "error"]
                        if run.suite_result
                        else []
                    ),
                )
            elif run.suite_results:
                from agent_actions.expectations.service import attach_verdict

                if isinstance(response, dict):
                    response = attach_verdict(response, verdicts[0])
                elif annotatable and isinstance(response, list):
                    # An expansion carries one record per element; each gets the
                    # verdict for its own content, not the combined one.
                    response = [
                        attach_verdict(record, verdict)
                        for record, verdict in zip(response, verdicts, strict=True)
                    ]
        else:
            response, executed = generate(task.formatted_prompt)

        return InvocationResult.immediate(
            response=response,
            executed=executed,
            passthrough_fields=task.passthrough_fields,
            recovery=recovery_metadata if not recovery_metadata.is_empty() else None,
            output_schema=dispatched[2],
            trace_attempt=answered,
        )

    @staticmethod
    def _dispatched_schema(
        task: PreparedTask, context: ProcessingContext
    ) -> tuple[dict[str, Any], dict[str, Any], str | None]:
        from agent_actions.processing.helpers import _choose_dispatched_schema
        from agent_actions.utils.tools_resolver import resolve_tools_path

        agent_config = cast(dict[str, Any], context.agent_config)
        llm_data = task.llm_context if task.llm_context is not None else task.original_content
        return _choose_dispatched_schema(agent_config, llm_data, resolve_tools_path(agent_config))

    def supports_recovery(self) -> bool:
        """OnlineStrategy supports retry and expectation recovery."""
        return True

    def _call_llm(
        self,
        task: PreparedTask,
        context: ProcessingContext,
        prompt: str,
        dispatched: tuple[dict[str, Any], dict[str, Any], str | None] | None = None,
    ) -> tuple[Any, bool]:
        """Execute a single LLM call, returning (response, executed)."""
        from agent_actions.processing.helpers import run_dynamic_agent
        from agent_actions.utils.tools_resolver import resolve_tools_path

        agent_config = cast(dict[str, Any], context.agent_config)
        tools_path = resolve_tools_path(agent_config)
        return run_dynamic_agent(
            agent_config,
            context.agent_name,
            task.original_content,
            prompt,
            tools_path=tools_path,
            llm_context=task.llm_context,
            dispatched=dispatched,
            rendered_prompt=task.formatted_prompt,
            cache_points=task.cache_points,
            record_id=task.target_id,
            source_guid=task.source_guid,
        )

    def _track_retry_metadata(
        self,
        retry_result: RetryResult,
        recovery_metadata: RecoveryMetadata,
    ) -> None:
        """Update recovery_metadata with retry attempt info from retry_result."""
        if retry_result.needed_retry:
            succeeded = not retry_result.exhausted
            failures = retry_result.attempts - 1 if succeeded else retry_result.attempts
            recovery_metadata.retry = RetryMetadata(
                attempts=retry_result.attempts,
                failures=failures,
                succeeded=succeeded,
                reason=retry_result.reason or "NOT_SET",
                timestamp=datetime.now(UTC).isoformat(),
                last_error=None if succeeded else retry_result.last_error,
            )

    def _invoke_with_retry(
        self,
        task: PreparedTask,
        context: ProcessingContext,
        recovery_metadata: RecoveryMetadata,
        retry_service: RetryService,
        prompt: str | None = None,
        dispatched: tuple[dict[str, Any], dict[str, Any], str | None] | None = None,
    ) -> tuple[Any, bool, RecoveryMetadata]:
        """LLM call with retry protection."""
        retry_result = retry_service.execute(
            lambda: self._call_llm(task, context, prompt or task.formatted_prompt, dispatched),
            context=f"action={context.agent_name}",
        )

        self._track_retry_metadata(retry_result, recovery_metadata)

        if retry_result.exhausted:
            logger.warning(
                "Retry exhausted for action %s after %d attempts: %s",
                context.agent_name,
                retry_result.attempts,
                retry_result.last_error,
            )
            return None, False, recovery_metadata

        if retry_result.response is not None:
            response, executed = retry_result.response
        else:
            response, executed = None, False

        return response, executed, recovery_metadata
