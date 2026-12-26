"""
Shared helper for extracting generation parameters from agent config.

Eliminates repetitive `if agent_config.get("param") is not None` blocks
across all LLM provider clients by centralising the extraction logic
with each vendor's own names and stop-sequence normalisation.
"""

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from agent_actions.config.defaults import LLMDefaults
from agent_actions.llm.providers.capabilities import SHARED_KEYS, reasoning_words

VENDOR_PARAMS_KEY = "vendor_params"
REASONING_KEY = "reasoning"

# Every generation setting a client sends, under its canonical name.
GENERATION_PARAMS = (*SHARED_KEYS, REASONING_KEY, VENDOR_PARAMS_KEY)

# Set by agac on every vendor: the model, the prompt, the schema, streaming and the timeout.
ALWAYS_RESERVED = frozenset({"model", "messages", "tools", "system", "stream", "timeout"})


def sdk_keyword_params(fn: Callable[..., Any]) -> frozenset[str]:
    """The named parameters *fn* takes, without ``self`` and ``*args``/``**kwargs``."""
    return frozenset(
        name
        for name, param in inspect.signature(fn).parameters.items()
        if name != "self"
        and param.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    )


@dataclass(frozen=True)
class VendorParamSpec:
    """Which ``vendor_params`` keys a vendor's request takes, and how they join it.

    *accepted* is every keyword of the SDK request (``None``: any key). *reserved* are
    the keys agac sets itself. A key in *merged* whose value is a dict is merged into
    the dict agac built under that key, the workflow's entries winning; every other
    key replaces agac's value. *request_type* is the SDK's type of the request, a
    TypedDict, a model or a typed function, that ``value_defects`` checks the values
    against (``None``: no check).
    """

    accepted: frozenset[str] | None
    reserved: frozenset[str] = ALWAYS_RESERVED
    merged: frozenset[str] = frozenset()
    request_type: Any = None

    def allowed(self) -> list[str] | None:
        """The keys a workflow may set, sorted; ``None`` when any key passes."""
        if self.accepted is None:
            return None
        return sorted(self.accepted - self.reserved)

    def defects(self, vendor_params: Mapping[str, Any]) -> list[str]:
        """One message for each key the vendor does not take or agac sets itself."""
        problems: list[str] = []
        allowed = self.allowed()
        for key in vendor_params:
            if key in self.reserved:
                problems.append(f"'{key}' is set by agac and cannot be passed through")
            elif allowed is not None and key not in allowed:
                problems.append(
                    f"'{key}' is not a request parameter; valid keys: {', '.join(allowed)}"
                )
        return problems

    def fit(self, request: dict[str, Any]) -> dict[str, Any]:
        """*request* with each key the installed SDK's request does not take moved to
        ``extra_body``.

        A setting agac builds, such as ``temperature`` on anthropic 1.x (whose ``create``
        dropped it), still reaches the API, which accepts or refuses it, rather than the
        SDK raising before anything is sent.
        """
        if self.accepted is None:
            return request
        unknown = {key: request.pop(key) for key in list(request) if key not in self.accepted}
        if unknown:
            request["extra_body"] = {**unknown, **(request.get("extra_body") or {})}
        return request

    def apply(self, request: dict[str, Any], agent_config: Mapping[str, Any]) -> dict[str, Any]:
        """*request* with the action's ``vendor_params`` joined in."""
        return self._join(request, agent_config.get(VENDOR_PARAMS_KEY) or {})

    def apply_to_body(
        self, body: dict[str, Any], vendor_params: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """A batch request *body* with *vendor_params* joined in.

        A batch line is the request's JSON body: ``extra_body`` joins it at the top, and
        ``extra_headers`` and ``extra_query`` have nowhere to go.
        """
        params = dict(vendor_params or {})
        extra_body = params.pop("extra_body", None)
        params.pop("extra_headers", None)
        params.pop("extra_query", None)
        if isinstance(extra_body, dict):
            params = {**extra_body, **params}
        return self._join(body, params)

    def _join(self, request: dict[str, Any], vendor_params: Mapping[str, Any]) -> dict[str, Any]:
        for key, value in vendor_params.items():
            if key in self.reserved:
                continue
            current = request.get(key)
            if key in self.merged and isinstance(current, dict) and isinstance(value, dict):
                request[key] = {**current, **value}
            else:
                request[key] = value
        return request


def sdk_refusals(spec: VendorParamSpec, request: Mapping[str, Any]) -> list[str]:
    """Why the installed SDK raises on *request* before it sends anything."""
    from agent_actions.llm.providers.vendor_param_values import value_defects

    unknown = [name for name in request if spec.accepted is not None and name not in spec.accepted]
    if unknown:
        return [f"its request takes no {name}" for name in unknown]
    if isinstance(spec.request_type, type) and issubclass(spec.request_type, BaseModel):
        try:
            spec.request_type.model_validate(dict(request))
        except ValidationError as exc:
            return [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        return []
    # Ollama's SDK validates each value; Cohere's sends any.
    return value_defects(spec, request)


def extract_generation_params(
    agent_config: Mapping[str, Any],
    request_keys: Mapping[str, str],
    *,
    stop_as_list: bool = False,
    ranges: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    """The settings of *agent_config* that *request_keys* names, under the vendor's names.

    An unset or null setting is left out, and one outside its range in *ranges*. *stop_as_list*
    wraps a lone ``stop`` string, for a vendor that takes only a list.
    """
    result: dict[str, Any] = {}
    for key, name in request_keys.items():
        value = agent_config.get(key)
        if value is None:
            continue
        bounds = (ranges or {}).get(key)
        if bounds and not in_range(value, bounds):
            continue
        if stop_as_list and key == "stop" and isinstance(value, str):
            value = [value]
        result[name] = value
    return result


def left_out_beside(
    agent_config: Mapping[str, Any], capabilities: Mapping[str, Any]
) -> tuple[str, list[str]] | None:
    """The ``one_of`` setting that a request keeps, and the others that stay out of it.

    One in ``vendor_params`` is kept, then the first that is not 0. None when no setting stays out.
    """
    ranges = capabilities.get("request_ranges", {})
    params = agent_config.get(VENDOR_PARAMS_KEY) or {}
    names = capabilities.get("one_of", ())
    written = [key for key in names if params.get(key) is not None]
    taken = [
        key for key in names if key not in params and in_range(agent_config.get(key), ranges[key])
    ]
    if not taken or len(written) + len(taken) < 2:
        return None
    kept = written[0] if written else next((k for k in taken if agent_config[k]), taken[0])
    return kept, [key for key in taken if key != kept]


def reasoning_params(vendor: str, agent_config: Mapping[str, Any]) -> dict[str, Any]:
    """What the action's ``reasoning`` adds to a request to *vendor*, under the vendor's names."""
    word = agent_config.get(REASONING_KEY)
    # Preflight has refused a word that the model cannot do.
    return {} if word is None else dict(reasoning_words(vendor, agent_config)[word])


def in_range(value: Any, bounds: tuple[float, float]) -> bool:
    """Whether *value* is a number within *bounds*."""
    lowest, highest = bounds
    # In default_agent_config, a quoted number is still text here, and false is no number.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return bool(lowest <= value <= highest)


def request_timeout_seconds(agent_config: dict[str, Any]) -> float:
    """The action's ``request_timeout``, or the default when it is unset or null.

    Never ``None``: every provider SDK reads that as no timeout at all, so one
    stalled request would hold the run forever.
    """
    timeout = agent_config.get("request_timeout")
    return LLMDefaults.REQUEST_TIMEOUT_SECONDS if timeout is None else timeout


def request_timeout_kwargs(agent_config: dict[str, Any]) -> dict[str, Any]:
    """The action's request timeout as an SDK's ``timeout`` kwarg."""
    return {"timeout": request_timeout_seconds(agent_config)}


def connect_limited_timeout(seconds: float, sdk: ModuleType) -> Any:
    """*seconds* for the request, with the short connect limit the openai-style SDKs keep.

    Built with *sdk*'s own ``Timeout``: an SDK on httpx2 (anthropic 1.x, openai 3.x)
    refuses httpx's. A bare number would set the connect timeout to *seconds* as well.
    """
    timeout_class = getattr(sdk, "Timeout", None) or httpx.Timeout
    return timeout_class(seconds, connect=LLMDefaults.CONNECT_TIMEOUT_SECONDS)


def connect_limited_timeout_kwargs(
    agent_config: dict[str, Any], sdk: ModuleType
) -> dict[str, Any]:
    """The action's request timeout as the ``timeout`` kwarg of *sdk*'s request."""
    return {"timeout": connect_limited_timeout(request_timeout_seconds(agent_config), sdk)}
