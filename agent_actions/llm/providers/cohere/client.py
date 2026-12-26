"""
Cohere client for agent-actions LLM invocation.

Provides implementation of call_json() and call_non_json() methods
for Cohere API integration.

SDK errors are wrapped into unified agent-actions error types to enable
consistent retry handling across all providers.
"""

import logging
import time
import uuid
from typing import Any, ClassVar

import cohere
from cohere.core import api_error as cohere_errors

from agent_actions.errors import ConfigurationError, NetworkError, RateLimitError, VendorAPIError
from agent_actions.llm.providers import capabilities
from agent_actions.llm.providers.client_base import BaseClient
from agent_actions.llm.providers.error_wrapper import (
    TRANSPORT_ERRORS,
    VendorErrorMapping,
    empty_response_error,
    unfinished_parse_error,
    wrap_vendor_error,
)
from agent_actions.llm.providers.generation_params import (
    ALWAYS_RESERVED,
    VendorParamSpec,
    extract_generation_params,
    left_out_beside,
    reasoning_params,
    request_timeout_kwargs,
    sdk_keyword_params,
)
from agent_actions.llm.providers.mixins import (
    GenericErrorHandlerMixin,
    JSONResponseMixin,
)
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events import (
    LLMErrorEvent,
    LLMRequestEvent,
)
from agent_actions.output.response.response_builder import ResponseBuilder
from agent_actions.prompt.message_builder import MessageBuilder
from agent_actions.utils.constants import MODEL_NAME_KEY

logger = logging.getLogger(__name__)


_ERROR_MAPPING = VendorErrorMapping(
    vendor_name="cohere",
    status_code_error_types=(cohere_errors.ApiError,),
    supports_retry_after=False,
)


def _answer_text(response: Any) -> str | None:
    """The first text item of the reply; a thinking item, which has no text, can come first."""
    message = getattr(response, "message", None)
    for item in getattr(message, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return text
    return None


def _request_params(agent_config: dict[str, Any]) -> dict[str, Any]:
    """The action's generation settings, without those that Cohere would refuse."""
    params = extract_generation_params(
        agent_config,
        capabilities.COHERE["request_keys"],
        stop_as_list=True,
        ranges=capabilities.COHERE["request_ranges"],
    )
    _kept, left_out = left_out_beside(agent_config, capabilities.COHERE) or ("", [])
    for key in left_out:
        del params[capabilities.COHERE["request_keys"][key]]
    return {**params, **reasoning_params("cohere", agent_config)}


class CohereClient(BaseClient, JSONResponseMixin, GenericErrorHandlerMixin):
    """Cohere API client for JSON and non-JSON LLM invocations."""

    CAPABILITIES: ClassVar[dict[str, Any]] = capabilities.COHERE
    VENDOR_PARAMS: ClassVar[VendorParamSpec] = VendorParamSpec(
        accepted=sdk_keyword_params(cohere.ClientV2.chat),
        reserved=ALWAYS_RESERVED | {"request_options"},
        request_type=cohere.ClientV2.chat,
    )

    @staticmethod
    def call_json(api_key, agent_config, prompt_config, context_data, schema):
        model_name = agent_config[MODEL_NAME_KEY]

        # Generate request ID for correlation
        request_id = str(uuid.uuid4())

        # Validate schema before firing LLMRequestEvent
        # so a validation error doesn't orphan the request event in the log.
        if schema is not None:
            if not schema:
                raise ConfigurationError("Schema must not be empty")
            if "properties" not in schema:
                if schema.get("type") == "object":
                    raise ConfigurationError(
                        "Schema is a JSON Schema object but missing 'properties' key "
                        f"(got: {list(schema.keys())})"
                    )
                if not all(isinstance(v, dict) for v in schema.values()):
                    raise ConfigurationError(
                        f"Schema is neither a JSON Schema nor a valid field dict "
                        f"(keys: {list(schema.keys())})"
                    )

        # Fire LLM request event
        fire_event(
            LLMRequestEvent(
                provider="cohere",
                model=model_name,
                request_id=request_id,
            )
        )

        start_time = time.perf_counter()
        try:
            co = cohere.ClientV2(api_key=api_key, **request_timeout_kwargs(agent_config))
            envelope = MessageBuilder.build(
                "cohere",
                prompt_config,
                context_data,
                schema=schema,
                json_mode=True,
                context_window=agent_config.get("context_window"),
            )
            messages = envelope.to_dicts()
            chat_kwargs = {
                "model": model_name,
                "messages": messages,
                "response_format": (
                    {"type": "json_object", "json_schema": schema}
                    if schema
                    else {"type": "json_object"}
                ),
                **_request_params(agent_config),
            }
            response = co.chat(**CohereClient.VENDOR_PARAMS.apply(chat_kwargs, agent_config))
        except (RateLimitError, NetworkError, VendorAPIError):
            raise
        except cohere_errors.ApiError as e:
            raise wrap_vendor_error(e, model_name, _ERROR_MAPPING, request_id) from e
        except TRANSPORT_ERRORS as e:
            raise wrap_vendor_error(e, model_name, _ERROR_MAPPING, request_id) from e
        except Exception as e:
            fire_event(
                LLMErrorEvent(
                    provider="cohere",
                    model=model_name,
                    error_type=type(e).__name__,
                    error_message=str(e),
                    request_id=request_id,
                )
            )
            CohereClient.handle_generic_error(e, "Cohere", "call_json", model_name)

        latency_ms = (time.perf_counter() - start_time) * 1000

        ResponseBuilder.record_usage_and_event(
            response, "cohere", model_name, latency_ms, request_id
        )

        answer = _answer_text(response)
        if answer is None:
            raise empty_response_error(
                "Cohere",
                getattr(response, "finish_reason", None),
                model_name=model_name,
                vendor="cohere",
                operation="chat",
            )
        finish_reason = getattr(response, "finish_reason", None)
        parse_error = unfinished_parse_error(finish_reason)
        if parse_error:
            logger.warning("%s (model=%s)", parse_error, model_name)
            return [{"raw_response": answer, "_parse_error": parse_error}]
        result = CohereClient.parse_json_response(
            response_content=answer,
            vendor_name="Cohere",
            operation="call_json",
            model_name=model_name,
        )
        return result if isinstance(result, list) else [result]

    @staticmethod
    def call_non_json(api_key, agent_config, prompt_config, context_data):
        model_name = agent_config[MODEL_NAME_KEY]

        # Generate request ID for correlation
        request_id = str(uuid.uuid4())

        # Fire LLM request event
        fire_event(
            LLMRequestEvent(
                provider="cohere",
                model=model_name,
                request_id=request_id,
            )
        )

        start_time = time.perf_counter()
        try:
            co = cohere.ClientV2(api_key=api_key, **request_timeout_kwargs(agent_config))
            envelope = MessageBuilder.build(
                "cohere",
                prompt_config,
                context_data,
                json_mode=False,
                context_window=agent_config.get("context_window"),
            )
            messages = envelope.to_dicts()
            non_json_kwargs = {
                "model": model_name,
                "messages": messages,
                **_request_params(agent_config),
            }
            response = co.chat(**CohereClient.VENDOR_PARAMS.apply(non_json_kwargs, agent_config))
        except (RateLimitError, NetworkError, VendorAPIError):
            raise
        except cohere_errors.ApiError as e:
            raise wrap_vendor_error(e, model_name, _ERROR_MAPPING, request_id) from e
        except TRANSPORT_ERRORS as e:
            raise wrap_vendor_error(e, model_name, _ERROR_MAPPING, request_id) from e
        except Exception as e:
            fire_event(
                LLMErrorEvent(
                    provider="cohere",
                    model=model_name,
                    error_type=type(e).__name__,
                    error_message=str(e),
                    request_id=request_id,
                )
            )
            logger.exception(
                "Cohere non-JSON API call failed",
                extra={
                    "operation": "cohere_call_non_json",
                    "model": model_name,
                    "error": str(e),
                    "error_type": type(e).__name__,
                    "request_id": request_id,
                },
            )
            raise VendorAPIError(
                f"Cohere non-JSON API call failed: {e}",
                vendor="cohere",
                cause=e,
            ) from e

        latency_ms = (time.perf_counter() - start_time) * 1000

        ResponseBuilder.record_usage_and_event(
            response, "cohere", model_name, latency_ms, request_id
        )

        answer = _answer_text(response)
        if answer is None:
            raise empty_response_error(
                "Cohere",
                getattr(response, "finish_reason", None),
                model_name=model_name,
                vendor="cohere",
                operation="chat",
            )
        logger.debug(
            "Cohere non-JSON response retrieved successfully",
            extra={
                "operation": "cohere_call_non_json",
                "model": model_name,
                "response_length": len(answer),
                "request_id": request_id,
            },
        )
        return ResponseBuilder.wrap_non_json(answer, agent_config)
