"""Side calls: the model requests an action makes besides its main one.

A requester (an ``llm_judge`` rule is one) turns what it needs into a `SideCall`
and the replies back into its own result. An executor runs the call the way the
action's run mode says: `OnlineSideCalls` now, `HeldSideCalls` held back, for a
batch run to send with the step's other held calls as a batch of their own. The
requester is handed an executor and does not know which.
"""

from __future__ import annotations

import contextvars
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

from agent_actions.llm.config.endpoints import project_endpoint
from agent_actions.llm.providers.usage_tracker import counted_as
from agent_actions.output.response.response_builder import ResponseBuilder


def without_seed(agent_config: Mapping[str, Any]) -> dict[str, Any]:
    """*agent_config* for a call that asks one prompt again to get another answer."""
    config = {**agent_config, "seed": None}
    vendor_params = config.get("vendor_params")
    if isinstance(vendor_params, dict):
        vendor_params = {key: value for key, value in vendor_params.items() if key != "seed"}
        # Ollama takes the seed as an option. What extra_body holds joins the request body.
        for place in ("options", "extra_body"):
            inner = vendor_params.get(place)
            if isinstance(inner, dict):
                vendor_params[place] = {k: v for k, v in inner.items() if k != "seed"}
        config["vendor_params"] = vendor_params
    return config


def for_model(agent_config: Mapping[str, Any], model: str) -> dict[str, Any]:
    """*agent_config* for another *model* of its vendor.

    A level of ``reasoning`` is for the action's model, and the other one may refuse it. ``off``
    stays where that model has it: the action's temperature may need it.
    """
    from agent_actions.llm.providers.capabilities import reasoning_words

    config = {**agent_config, "model_name": model}
    vendor = str(config.get("model_vendor") or "").lower()
    if config.get("reasoning") != "off" or "off" not in reasoning_words(vendor, config):
        config["reasoning"] = None
    return config


@dataclass(frozen=True)
class SideCall:
    """One request a requester of *kind* makes, and how many independent copies of it to run.

    ``key`` names what the call decides and is stable across passes: a batch run
    hands the replies back under it. ``model`` None is the action's own model.
    ``schema`` is the shape of the reply, for a vendor that runs structured output only.
    """

    kind: str
    key: str
    prompt: str
    model: str | None = None
    copies: int = 1
    schema: dict[str, Any] | None = None

    def request_config(self, agent_config: dict[str, Any]) -> dict[str, Any]:
        """The action's config as each copy is sent under it, online or in a batch."""
        from agent_actions.prompt.cache_scope import REQUEST_VARIES_PER_RECORD_KEY

        # json_mode False: the requester reads the model's own text, not a best-effort
        # parse. The prompt is this call's alone, so it gets no prompt-cache mark. With one
        # seed, the copies would be one answer.
        config = {
            **without_seed(agent_config),
            "json_mode": False,
            REQUEST_VARIES_PER_RECORD_KEY: True,
        }
        return config if self.model is None else for_model(config, self.model)


@dataclass(frozen=True)
class SideReplies:
    """What the copies of one side call answered, in order.

    A reply is the text the model wrote, or what the provider parsed of it; None
    is a copy that answered nothing. ``error`` is set, and ``replies`` empty, when
    a batch could not answer the call; online, the failure is raised instead.
    """

    replies: tuple[Any, ...] = ()
    error: str | None = None


class SideCallExecutor(Protocol):
    """Runs a side call the way the action's run mode says."""

    def run(self, call: SideCall) -> SideReplies | None:
        """The call's replies, or None when it is held for a batch that answers it on a later
        pass."""


class OnlineSideCalls:
    """Runs each side call now, its copies in parallel."""

    def __init__(self, agent_config: dict[str, Any], action_name: str = "unknown") -> None:
        self._agent_config = agent_config
        self._action_name = action_name

    def run(self, call: SideCall) -> SideReplies:
        """Raises whatever `ClientInvocationService.invoke_client` raises for any copy."""
        # The copies' usage is counted under the call's kind, not as the action's main call.
        with counted_as(call.kind):
            if call.copies <= 1:
                return SideReplies((self._one_copy(call),))
            # Each copy runs in a copy of this context, so its model call is logged
            # against the action that asked for it.
            with ThreadPoolExecutor(max_workers=call.copies) as pool:
                futures = [
                    pool.submit(contextvars.copy_context().run, self._one_copy, call)
                    for _ in range(call.copies)
                ]
                return SideReplies(tuple(future.result() for future in futures))

    def _one_copy(self, call: SideCall) -> Any:
        from agent_actions.llm.realtime.services.invocation import ClientInvocationService

        model_vendor = self._agent_config.get("model_vendor")
        if not model_vendor:
            raise ValueError(
                f"agent_config missing required 'model_vendor' for {call.kind} LLM call"
            )
        config = call.request_config(self._agent_config)
        schema = None
        if call.schema and project_endpoint(model_vendor) is not None:
            # A declared endpoint refuses a text call, so the reply is asked for as JSON.
            from agent_actions.output.response.schema import ResponseSchemaCompiler

            config = {**config, "json_mode": True, "schema": call.schema, "schema_name": ""}
            schema, _ = ResponseSchemaCompiler().compile(config, model_vendor, "")
        result = ClientInvocationService.invoke_client(
            model_vendor=model_vendor,
            agent_config=config,
            prompt_config=call.prompt,
            context_data="",
            schema=schema,  # type: ignore[arg-type]
            granularity="record",
            action_name=f"{self._action_name}_{call.kind}",
        )
        return ResponseBuilder.unwrap(result, config) if result else None


class HeldSideCalls:
    """Holds each side call back, by key, for a batch run to send."""

    def __init__(self) -> None:
        self.pending: dict[str, SideCall] = {}

    def run(self, call: SideCall) -> None:
        self.pending[call.key] = call
        return None
