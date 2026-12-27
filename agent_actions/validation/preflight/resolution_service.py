"""Unified pre-flight resolution service.

Performs a single comprehensive resolution pass across all actions:
- API key environment variable presence
- Declared endpoint rules: structured output, variables set, command auth on PATH
- Seed file ($file:) reference existence and field validation
- Provider capability / run_mode compatibility

Uses the same resolution utilities that runtime uses, ensuring no divergence.
"""

import logging
import os
import re
import shutil
from collections.abc import Iterator
from difflib import get_close_matches
from pathlib import Path
from typing import Any, TypeGuard, TypeVar

from agent_actions.config.path_config import (
    SeedFileError,
    SeedFolder,
    resolve_seed_file,
    seed_search_folders,
)
from agent_actions.errors import ConfigurationError
from agent_actions.llm.config.endpoints import Endpoint, project_endpoint
from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES, wire_vendor
from agent_actions.llm.config.vendor import (
    NON_LLM_VENDORS,
    ONLINE_ONLY_VENDORS,
    api_key_env_var,
    canonical_vendor,
    claude_is_4_7_or_later,
    claude_takes_a_forced_tool,
    gemini_is_3_6_or_later,
    openai_model_reasons,
    openai_model_takes_no_stop,
    runs_in_batch,
    vendor_names,
    vendor_needs_api_key,
)
from agent_actions.llm.providers.anthropic import DEFAULT_MAX_TOKENS as CLAUDE_DEFAULT_MAX_TOKENS
from agent_actions.llm.providers.capabilities import (
    CLAUDE_ONLY_KEYS,
    OPENAI_COMPATIBLE,
    SDK_VENDORS,
    SHARED_KEYS,
    reasoning_names,
    reasoning_words,
)
from agent_actions.llm.providers.client_base import (
    PASTED_KEY_FIX,
    PASTED_KEY_PROBLEM,
    api_key_env_name,
    can_be_a_pasted_key,
)
from agent_actions.prompt.context.seed_entry import parse_seed_entry, strip_file_prefix
from agent_actions.prompt.context.static_loader import StaticDataLoader, StaticDataLoadError
from agent_actions.prompt.handler import describe_syntax_error
from agent_actions.utils.constants import SCHEMA_KEY
from agent_actions.validation.preflight.key_verifier import ProbeTarget
from agent_actions.validation.static_analyzer.errors import (
    FieldLocation,
    StaticTypeError,
    StaticTypeWarning,
    StaticValidationResult,
)

logger = logging.getLogger(__name__)

_VENDORS_WITHOUT_ENDPOINT = NON_LLM_VENDORS

# vendor_params keys an online request sends that a batch line has nowhere to put
# (VendorParamSpec.apply_to_body drops them).
_BATCH_UNSENT_VENDOR_PARAMS = ("extra_headers", "extra_query")

# The settings of a request that an OpenAI model which reasons may refuse, and its effort.
_OPENAI_SETTINGS = ("reasoning_effort", "temperature", "top_p", "stop")


_HEADER_ENV_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _endpoint_error(action_name: str, field: str, message: str, hint: str) -> StaticTypeError:
    return StaticTypeError(
        message=message,
        location=FieldLocation(agent_name=action_name, config_field=field),
        referenced_agent=action_name,
        referenced_field=field,
        hint=hint,
    )


def _endpoint_environment_errors(
    action_name: str, subject: str, endpoint: Endpoint
) -> tuple[list[StaticTypeError], list[StaticTypeError]]:
    """The variables and the command an endpoint reads, checked against this environment.

    Returns (absent, invalid): a variable not set or a command not on PATH, then a
    variable whose value breaks a url rule.
    """
    absent: list[StaticTypeError] = []
    invalid: list[StaticTypeError] = []

    def unset(message: str, variable: str) -> None:
        absent.append(
            _endpoint_error(
                action_name,
                "model_vendor",
                message,
                f"Set the environment variable: export {variable}=...",
            )
        )

    variable = endpoint.url_env_var
    if variable is not None and not os.environ.get(variable):
        unset(f"{subject} reads its url from {variable}, which is not set", variable)
    else:
        try:
            endpoint.resolved_url()
        except ConfigurationError as exc:
            # A literal url was checked at load; only a variable's value can fail here.
            rule = exc.context["reason"].split(": ", 1)[-1]
            invalid.append(
                _endpoint_error(
                    action_name,
                    "model_vendor",
                    f"{subject} reads its url from {variable}: {rule}",
                    f"Fix the value of {variable}: it is the base URL, for example "
                    "http://gpu-box:8000/v1.",
                )
            )

    auth = endpoint.auth
    if auth is not None and auth.env is not None and not os.environ.get(auth.env):
        unset(f"{subject} reads {auth.env}, which is not set", auth.env)
    if auth is not None and auth.command is not None and shutil.which(auth.command[0]) is None:
        absent.append(
            _endpoint_error(
                action_name,
                "model_vendor",
                f"{subject} auth command '{auth.command[0]}' is not on PATH",
                "Install the command or add its directory to PATH.",
            )
        )

    for header, value in endpoint.headers.items():
        for variable in _HEADER_ENV_VAR.findall(value):
            if not os.environ.get(variable):
                unset(
                    f"{subject} reads {variable} for header {header}, which is not set", variable
                )

    return absent, invalid


# The variable that sends a vendor's client to another server.
_SERVER_ENV_VARS = {
    "openai": "OPENAI_BASE_URL",
    "anthropic": "ANTHROPIC_BASE_URL",
    "gemini": "GOOGLE_GEMINI_BASE_URL",
    "groq": "GROQ_BASE_URL",
    "cohere": "CO_API_URL",
    "ollama_cloud": "OLLAMA_CLOUD_HOST",
}

_Issue = TypeVar("_Issue", StaticTypeError, StaticTypeWarning)


def _unset_key_issue(
    issue_type: type[_Issue],
    env_var_name: str,
    action_name: str,
    required_by: str,
    suffix: str = "",
) -> _Issue:
    problem = f"API key environment variable '{env_var_name}' is not set"
    shown, hint = env_var_name, f"Set the environment variable: export {env_var_name}=..."
    if can_be_a_pasted_key(env_var_name):
        problem, shown, hint = PASTED_KEY_PROBLEM, "(not shown)", PASTED_KEY_FIX
    return issue_type(
        message=f"{problem} (required by {required_by}){suffix}",
        location=FieldLocation(
            agent_name=action_name, config_field="api_key", raw_reference=shown
        ),
        referenced_agent=action_name,
        referenced_field="api_key",
        hint=hint,
    )


def _unset_key_warning(env_var_name: str, users: list[tuple[str, str]]) -> StaticTypeWarning:
    """One warning per unset variable, naming the actions and vendors that read it."""
    first_action, first_vendor = users[0]
    if len(users) == 1:
        required_by = f"action '{first_action}', vendor '{first_vendor}'"
    else:
        names = ", ".join(action for action, _ in users[:3]) + (", ..." if len(users) > 3 else "")
        vendors = ", ".join(f"'{vendor}'" for vendor in sorted({vendor for _, vendor in users}))
        required_by = f"{len(users)} actions: {names}; vendor(s) {vendors}"
    return _unset_key_issue(
        StaticTypeWarning, env_var_name, first_action, required_by, "; connection check skipped"
    )


_SEED_FORMATS = {".json": "JSON", ".yml": "YAML", ".yaml": "YAML", ".csv": "CSV"}


def _seed_parse_hint(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in StaticDataLoader.SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(StaticDataLoader.SUPPORTED_EXTENSIONS))
        return f"Use a seed file of a supported type: {supported}."
    return f"Ensure the seed file contains valid {_SEED_FORMATS.get(suffix, 'UTF-8 text')}."


def _nested_key_exists(data: Any, path: str) -> bool:
    """Walk nested dict keys along *path*.  Stop at array boundaries."""
    current = data
    for part in path.split("."):
        if isinstance(current, list):
            return True  # Can't validate past array boundary
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


_VENDOR_PARAMS_KEY_HINT = (
    "vendor_params takes the keyword arguments of the vendor SDK's request; a parameter "
    "newer than the installed SDK goes under extra_body where the SDK has it."
)
_VENDOR_PARAMS_VALUE_HINT = (
    "agac sends the value as written. An older SDK does not know the newest names and values: "
    "when the vendor's docs list this one, update the SDK or ignore this warning."
)
_VENDOR_PARAMS_CONFLICT_HINT = (
    "The vendor's API refuses these settings together: change one, or turn the "
    "vendor_params setting off."
)

# The sampling values Claude 4.7 and later take: the vendor's defaults, and no top_k.
_CLAUDE_SAMPLING_DEFAULTS: dict[str, tuple[float, ...]] = {
    "temperature": (1,),
    "top_p": (0.99, 1),
    "top_k": (),
}


def _first_set(key: str, places: list[tuple[str, dict[str, Any]]]) -> tuple[str, Any]:
    """The first of *places* that sets *key*, by its name, and the value there."""
    return next(((name, at[key]) for name, at in places if at.get(key) is not None), ("", None))


def _vendor_params_places(config: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The two places of an action that hold request parameters, each with what it sets."""
    from agent_actions.llm.providers.generation_params import VENDOR_PARAMS_KEY

    vendor_params = config.get(VENDOR_PARAMS_KEY) or {}
    extra_body = vendor_params.get("extra_body")
    return [
        (VENDOR_PARAMS_KEY, vendor_params),
        (f"{VENDOR_PARAMS_KEY}.extra_body", extra_body if isinstance(extra_body, dict) else {}),
    ]


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _sends_interleaved_thinking(vendor_params: dict[str, Any]) -> bool:
    """Whether the request carries the beta that lets a thinking budget exceed max_tokens."""
    headers = vendor_params.get("extra_headers")
    beta = headers.get("anthropic-beta") if isinstance(headers, dict) else None
    return isinstance(beta, str) and "interleaved-thinking" in beta


def _claude_thinking_conflicts(
    config: dict[str, Any], thinking: Any, thinking_on: str
) -> list[tuple[str, str, str]]:
    """What the API refuses beside a *thinking* that is on: (place, setting, problem).

    With thinking on, Anthropic takes temperature 1 only, top_p of 0.95 or more, no
    top_k and, on most models, no forced tool; an enabled thinking's ``budget_tokens`` must
    be below ``max_tokens``, unless the interleaved-thinking beta lets it run past.
    *thinking_on* says in the messages what turned it on.
    """
    if not isinstance(thinking, dict) or thinking.get("type") in (None, "disabled"):
        return []

    places = [*_vendor_params_places(config), ("", config)]
    problems: list[tuple[str, str, str]] = []

    def refuse(place: str, key: str, rule: str) -> None:
        problems.append((place, key, f"{thinking_on}, {key} {rule}"))

    place, temperature = _first_set("temperature", places)
    if _is_number(temperature) and temperature != 1:
        refuse(place, "temperature", f"must be 1 or unset, not {temperature}")
    place, top_p = _first_set("top_p", places)
    if _is_number(top_p) and top_p < 0.95:
        refuse(place, "top_p", f"must be 0.95 or more, or unset, not {top_p}")
    place, top_k = _first_set("top_k", places)
    if top_k is not None:
        refuse(place, "top_k", f"must be unset, not {top_k}")
    place, tool_choice = _first_set("tool_choice", places)
    forced = tool_choice.get("type") if isinstance(tool_choice, dict) else None
    model = str(config.get("model_name") or "")
    if forced in ("any", "tool") and not claude_takes_a_forced_tool(model):
        refuse(place, "tool_choice", f"cannot force a tool (type {forced!r}); use auto or none")

    vendor_place, vendor_params = places[0]
    budget = thinking.get("budget_tokens")
    _, max_tokens = _first_set("max_tokens", places)
    limit = max_tokens if _is_number(max_tokens) else CLAUDE_DEFAULT_MAX_TOKENS
    if (
        thinking.get("type") == "enabled"
        and _is_number(budget)
        and budget >= limit
        and not _sends_interleaved_thinking(vendor_params)
    ):
        named = limit if _is_number(max_tokens) else f"{limit}, the default"
        problems.append(
            (
                vendor_place,
                "thinking",
                f"thinking.budget_tokens ({budget}) must be below max_tokens ({named})",
            )
        )
    return problems


def _reasoning_problems(
    vendor: str, config: dict[str, Any], word: str
) -> list[tuple[str, str, str]]:
    """What keeps agac from sending ``reasoning: word`` of an action: (field, problem, fix)."""
    words = reasoning_words(vendor, config)
    names = reasoning_names(vendor, config)
    problems = [
        (
            f"{place}.{name}",
            f"reasoning: {word} and {place}.{name} set the same thing",
            "Remove one of the two, or write reasoning: null on this action.",
        )
        for place, settings in _vendor_params_places(config)
        for name in names
        if name in settings
    ]
    if word not in words:
        problem = f"model '{config.get('model_name')}' takes no reasoning: {word}"
        if words:
            *others, last = words
            problem += f", only {', '.join(others)} or {last}" if others else f", only {last}"
        lowest = next((name for name in words if name != "off"), None)
        problems.append(
            (
                "reasoning",
                problem,
                f"Write reasoning: {lowest} on this action, the lowest that agac can set on this "
                "model, or use another model."
                if lowest
                else "Write reasoning: null on this action, or use a model that takes a level. If "
                f"this model takes {names[0]}, set it in vendor_params.",
            )
        )
    return problems


class WorkflowResolutionService:
    """Performs unified pre-flight resolution checks."""

    def __init__(
        self,
        action_configs: dict[str, dict[str, Any]],
        workflow_config_path: str | None = None,
        project_root: Path | None = None,
        verify_keys: bool = False,
        *,
        sends_requests: bool = True,
    ):
        self.action_configs = action_configs
        self.workflow_config_path = workflow_config_path
        self.project_root = project_root
        self.verify_keys = verify_keys
        # False for a check that sends nothing: a credential absent from this
        # environment is then a warning, since the run's environment may hold it.
        self.sends_requests = sends_requests
        # Declared endpoints the workflow uses, with the first model named for each.
        self._endpoint_models: dict[str, str] = {}

    def resolve_all(self) -> StaticValidationResult:
        """Run all resolution checks and return aggregated result."""
        result = StaticValidationResult()

        # Before the key probe, so a refused action is never probed at the wrong endpoint.
        for error in self._check_vendor_base_url():
            result.add_error(error)
        endpoint_errors, endpoint_warnings = self._check_endpoint_actions()
        for error in endpoint_errors:
            result.add_error(error)
        for warning in endpoint_warnings:
            result.add_warning(warning)
        for warning in self._check_openai_model_settings():
            result.add_warning(warning)
        for error in self._check_vendor_params():
            result.add_error(error)
        for error in self._check_reasoning():
            result.add_error(error)
        for error in self._check_sdk_takes_reasoning():
            result.add_error(error)
        level_errors, level_warnings = self._check_claude_level_settings()
        for error in level_errors:
            result.add_error(error)
        for warning in level_warnings:
            result.add_warning(warning)
        for warning in self._check_cohere_thinking_budget():
            result.add_warning(warning)
        for warning in self._check_vendor_param_values():
            result.add_warning(warning)
        for error in self._check_reasoning_model_temperature():
            result.add_error(error)
        for warning in self._check_claude_model_settings():
            result.add_warning(warning)

        if os.environ.get("AA_SKIP_ENV_VALIDATION") != "1":
            errors, warnings, targets = self._check_api_keys()
            for error in errors:
                result.add_error(error)
            for warning in warnings:
                result.add_warning(warning)

            # Probe vendor endpoints when --verify-keys is set and keys exist.
            if self.verify_keys and targets and not result.errors:
                self._verify_api_keys(targets, result)
            # One structured-output request per declared endpoint, same flag, same guard.
            if self.verify_keys and self._endpoint_models and not result.errors:
                self._verify_endpoints(result)
        for warning in self._check_key_of_another_vendor():
            result.add_warning(warning)

        seed_errors, seed_warnings = self._check_seed_file_references()
        for error in seed_errors:
            result.add_error(error)
        for warning in seed_warnings:
            result.add_warning(warning)

        for error in self._check_vendor_run_mode_compatibility():
            result.add_error(error)
        for warning in self._check_runtime_json_object():
            result.add_warning(warning)
        for warning in self._check_settings_not_taken():
            result.add_warning(warning)

        return result

    def _verify_api_keys(
        self,
        targets: list[ProbeTarget],
        result: StaticValidationResult,
    ) -> None:
        """Probe vendor endpoints to verify keys are valid (not just present)."""
        from agent_actions.validation.preflight.key_verifier import verify_keys

        for probe_result in verify_keys(targets):
            if not probe_result.ok:
                where = f" at {probe_result.base_url}" if probe_result.base_url else ""
                server = (
                    f"The server at {probe_result.base_url}"
                    if probe_result.base_url
                    else f"The {probe_result.vendor} API"
                )
                result.add_error(
                    StaticTypeError(
                        message=(
                            f"API key for vendor '{probe_result.vendor}'{where} is invalid: "
                            f"{probe_result.error}"
                        ),
                        location=FieldLocation(
                            agent_name="(workflow)",
                            config_field="api_key",
                            raw_reference=f"{probe_result.vendor}{where}",
                        ),
                        referenced_agent="(workflow)",
                        referenced_field="api_key",
                        hint=f"{server} rejected the key. Check that it is not expired or "
                        "revoked.",
                    )
                )

    # ── Declared endpoints ─────────────────────────────────────────────

    def _verify_endpoints(self, result: StaticValidationResult) -> None:
        """Send the structured-output probe to each endpoint the workflow uses."""
        from agent_actions.llm.providers.openai.endpoint_probe import (
            PROBE_MAX_TOKENS,
            probe_endpoint,
        )

        hints = {
            "refused": "Check the credential in endpoints.{name}.auth.",
            "not_honoured": (
                "Use a server that honours response_format json_schema, or put one "
                "(vLLM, TGI, a LiteLLM proxy) in front of this one."
            ),
            "rejected": (
                "The server refused the request for another reason than response_format: "
                "read its text in the message. The probe sends the model name, the messages, "
                "response_format and max_tokens."
            ),
            "no_answer": (
                "The model returned no text: read the reason in the message. A reasoning "
                f"model can spend the probe's limit of {PROBE_MAX_TOKENS} output tokens "
                "before it answers."
            ),
            "answered": (
                "The server answered, but not with a completion: check endpoints.{name}.url, "
                "the model name, and the server's own log."
            ),
            "unreachable": "Check endpoints.{name}.url and that the server is running.",
            "config": "Fix endpoints.{name}.auth.",
        }
        for name, model_name in self._endpoint_models.items():
            probe = probe_endpoint(name, model_name)
            if probe.ok or probe.error is None:
                continue
            hint = hints[probe.kind].format(name=name)
            result.add_error(
                StaticTypeError(
                    message=probe.error,
                    location=FieldLocation(
                        agent_name="(workflow)", config_field="model_vendor", raw_reference=name
                    ),
                    referenced_agent="(workflow)",
                    referenced_field="model_vendor",
                    hint=hint,
                )
            )

    def _check_endpoint_actions(
        self,
    ) -> tuple[list[StaticTypeError], list[StaticTypeWarning]]:
        """Hold an action on a declared endpoint to the endpoint rules.

        An endpoint runs with structured output only, so the action needs json_mode
        and a schema. Its url, credential and header variables must be set and a
        command auth must be on PATH; those are reported once per endpoint, and
        an absent one is a warning when nothing is sent.
        """
        errors: list[StaticTypeError] = []
        warnings: list[StaticTypeWarning] = []
        check_environment = os.environ.get("AA_SKIP_ENV_VALIDATION") != "1"
        checked: set[str] = set()

        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            endpoint = project_endpoint(vendor)
            if endpoint is None:
                continue
            subject = f"Action '{action_name}': endpoint '{vendor}'"
            self._endpoint_models.setdefault(vendor, str(config.get("model_name") or ""))

            if not config.get("json_mode", True):
                errors.append(
                    _endpoint_error(
                        action_name,
                        "json_mode",
                        f"{subject} runs with structured output only; "
                        "set json_mode: true and add a schema",
                        "Set json_mode: true and add a schema to this action.",
                    )
                )
            elif not (config.get(SCHEMA_KEY) or config.get("schema_name")):
                errors.append(
                    _endpoint_error(
                        action_name,
                        "schema",
                        f"{subject} runs with structured output only; add a schema to this action",
                        "Add a schema to this action.",
                    )
                )

            if check_environment and vendor not in checked:
                checked.add(vendor)
                absent, invalid = _endpoint_environment_errors(action_name, subject, endpoint)
                errors.extend(invalid)
                self._report_absent(absent, errors, warnings)

        return errors, warnings

    def _report_absent(
        self,
        absent: list[StaticTypeError],
        errors: list[StaticTypeError],
        warnings: list[StaticTypeWarning],
    ) -> None:
        """File each absent credential as an error, or as a warning when nothing is sent."""
        if self.sends_requests:
            errors.extend(absent)
            return
        for issue in absent:
            warnings.append(
                StaticTypeWarning(
                    message=f"{issue.message}; connection check skipped",
                    location=issue.location,
                    referenced_agent=issue.referenced_agent,
                    referenced_field=issue.referenced_field,
                    hint=issue.hint,
                )
            )

    # ── API key checks ─────────────────────────────────────────────────

    def _check_api_keys(
        self,
    ) -> tuple[list[StaticTypeError], list[StaticTypeWarning], list[ProbeTarget]]:
        """Check that all required API key env vars are set.

        Returns (errors, warnings, targets). A missing key is an error, or a
        warning when this check sends no request. targets holds one probe target
        per resolved vendor (deduplicated) for optional downstream probing.
        """
        errors: list[StaticTypeError] = []
        warnings: list[StaticTypeWarning] = []
        # Deduplicated (vendor, base_url) → probe target (first seen wins).
        targets: dict[tuple[str, str | None], ProbeTarget] = {}
        # Unset variable → (action, vendor) pairs that read it, in action order.
        unset_keys: dict[str, list[tuple[str, str]]] = {}

        for action_name, config in self.action_configs.items():
            vendor = canonical_vendor((config.get("model_vendor") or "").lower())
            if not vendor:
                continue

            if not vendor_needs_api_key(vendor):
                continue
            if config.get("api_key"):
                env_var_name = api_key_env_name(config["api_key"])
            else:
                default_name = api_key_env_var(vendor)
                # A vendor with no variable of its own leaves nothing to check;
                # expansion has already refused its missing api_key.
                if default_name is None:
                    continue
                env_var_name = default_name
            key_value = os.environ.get(env_var_name, "")

            if not key_value:
                if self.sends_requests:
                    errors.append(
                        _unset_key_issue(
                            StaticTypeError,
                            env_var_name,
                            action_name,
                            f"action '{action_name}', vendor '{vendor}'",
                        )
                    )
                else:
                    unset_keys.setdefault(env_var_name, []).append((action_name, vendor))
                continue

            # Only the openai client sends requests to a configured base_url,
            # so only its probe target carries one.
            base_url = config.get("base_url") if vendor == "openai" else None
            if (vendor, base_url) not in targets:
                targets[(vendor, base_url)] = ProbeTarget(
                    vendor=vendor, api_key=key_value, base_url=base_url
                )

        for env_var_name, users in unset_keys.items():
            warnings.append(_unset_key_warning(env_var_name, users))

        return errors, warnings, list(targets.values())

    def _check_key_of_another_vendor(self) -> list[StaticTypeWarning]:
        """Warn of an api_key that names the usual variable of a vendor the action is not on.

        One warning per variable and vendor. A server of the user's own, from ``base_url`` or
        from the environment, may take any vendor's key.
        """
        owners = {api_key_env_var(name): name for name in vendor_names()}
        users: dict[tuple[str, str], list[str]] = {}
        for action_name, config in self.action_configs.items():
            vendor = canonical_vendor((config.get("model_vendor") or "").lower())
            if not vendor or not config.get("api_key") or config.get("base_url"):
                continue
            if not vendor_needs_api_key(vendor):
                continue
            if os.environ.get(_SERVER_ENV_VARS.get(vendor, "")):
                continue
            variable = api_key_env_name(config["api_key"])
            if variable in owners and variable != api_key_env_var(vendor):
                users.setdefault((variable, vendor), []).append(action_name)

        warnings: list[StaticTypeWarning] = []
        for (variable, vendor), actions in users.items():
            if len(actions) == 1:
                senders = f"Action '{actions[0]}' sends"
            else:
                names = ", ".join(actions[:3]) + (", ..." if len(actions) > 3 else "")
                senders = f"{len(actions)} actions ({names}) send"
            usual = api_key_env_var(vendor) or f"the variable of '{vendor}'"
            warnings.append(
                StaticTypeWarning(
                    message=(
                        f"{senders} the key in {variable} to vendor '{vendor}', but {variable} "
                        f"is the usual variable of vendor '{owners[variable]}'."
                    ),
                    location=FieldLocation(
                        agent_name=actions[0], config_field="api_key", raw_reference=variable
                    ),
                    referenced_agent=actions[0],
                    referenced_field="api_key",
                    # Not "api_key: NAME", which the log redacts as a secret.
                    hint=f"Name {usual} in api_key on each '{vendor}' action.",
                )
            )
        return warnings

    # ── Seed file checks ───────────────────────────────────────────────

    def _check_seed_file_references(
        self,
    ) -> tuple[list[StaticTypeError], list[StaticTypeWarning]]:
        """Check $file: references and validate seed field references.

        Phase 1: Validate file existence, path security, and load JSON content.
        Phase 2: Extract seed references from templates/directives and validate
        that referenced fields exist in the loaded seed data.

        Returns (errors, warnings).  Namespace mismatches are errors (blocking).
        Nested field mismatches are warnings (non-blocking).
        """
        errors: list[StaticTypeError] = []
        warnings: list[StaticTypeWarning] = []

        declaring = [
            (name, cfg["context_scope"]["seed"])
            for name, cfg in self.action_configs.items()
            if isinstance(cfg.get("context_scope"), dict)
            and isinstance(cfg["context_scope"].get("seed"), dict)
            and cfg["context_scope"]["seed"]
        ]
        try:
            seed_folders = self._seed_folders()
        except ConfigurationError as exc:
            action_name = declaring[0][0] if declaring else next(iter(self.action_configs), "")
            errors.append(
                StaticTypeError(
                    message=str(exc),
                    location=FieldLocation(
                        agent_name=action_name,
                        config_field="seed_data_paths",
                        raw_reference="agent_actions.yml",
                    ),
                    referenced_agent=action_name,
                    referenced_field="seed_data_paths",
                    hint="List folders that exist inside the project root.",
                )
            )
            return errors, warnings
        if not seed_folders:
            # No seed folder anywhere — an error for any action that
            # declares seed refs (the runtime loader would fail per record).
            for action_name, seed_config in declaring[:1]:
                errors.append(
                    StaticTypeError(
                        message=(
                            "Seed data directory not found: create 'seed_data' at "
                            "the workflow root (same level as agent_config/) or at the "
                            "project root, or list shared folders under seed_data_paths "
                            "in agent_actions.yml"
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="context_scope.seed",
                            raw_reference="seed_data",
                        ),
                        referenced_agent=action_name,
                        referenced_field="seed",
                        hint=f"Declared seed fields: {', '.join(sorted(seed_config))}",
                    )
                )
            # A read of a seed key its action does not declare is refused here as well.
            declared = {
                name: set(seed)
                for name, cfg in self.action_configs.items()
                if isinstance(cfg.get("context_scope"), dict)
                and isinstance(seed := cfg["context_scope"].get("seed"), dict)
            }
            self._validate_seed_field_references({}, declared, errors, warnings)
            return errors, warnings

        # Phase 1: validate file existence and load seed data
        action_seed_data: dict[str, dict[str, Any]] = {}
        action_seed_keys: dict[str, set[str]] = {}

        for action_name, config in self.action_configs.items():
            context_scope = config.get("context_scope", {})
            if not isinstance(context_scope, dict):
                continue
            seed_config = context_scope.get("seed", {})
            if not seed_config or not isinstance(seed_config, dict):
                continue

            action_seed_keys[action_name] = set(seed_config.keys())
            action_seed_data[action_name] = {}

            for field_name, raw_entry in seed_config.items():
                try:
                    entry = parse_seed_entry(field_name, raw_entry, action_name)
                except ConfigurationError as e:
                    errors.append(
                        StaticTypeError(
                            message=str(e),
                            location=FieldLocation(
                                agent_name=action_name,
                                config_field=f"context_scope.seed.{field_name}",
                                raw_reference=str(raw_entry),
                            ),
                            referenced_agent=action_name,
                            referenced_field=field_name,
                            hint=(
                                "Write a file path, or a mapping with "
                                "select_by: source.<field> and files: {value: path}."
                            ),
                        )
                    )
                    continue

                loaded: list[tuple[str, Any]] = []
                for file_spec in entry.file_specs():
                    try:
                        resolved = resolve_seed_file(file_spec, seed_folders).path
                    except SeedFileError as e:
                        available = sorted(
                            {
                                f.name
                                for folder in seed_folders
                                for f in folder.path.iterdir()
                                if f.is_file()
                            }
                        )
                        errors.append(
                            StaticTypeError(
                                message=str(e),
                                location=FieldLocation(
                                    agent_name=action_name,
                                    config_field=f"context_scope.seed.{field_name}",
                                    raw_reference=file_spec,
                                ),
                                referenced_agent=action_name,
                                referenced_field=field_name,
                                available_fields=set(available),
                                hint=(
                                    f"Available files: {', '.join(available)}"
                                    if available
                                    else "(the seed folders are empty)"
                                ),
                            )
                        )
                        continue
                    except ValueError as e:
                        errors.append(
                            StaticTypeError(
                                message=str(e),
                                location=FieldLocation(
                                    agent_name=action_name,
                                    config_field=f"context_scope.seed.{field_name}",
                                    raw_reference=file_spec,
                                ),
                                referenced_agent=action_name,
                                referenced_field=field_name,
                                hint="Use relative paths within the seed_data/ directory.",
                            )
                        )
                        continue

                    try:
                        content = StaticDataLoader.parse_file(resolved, field_name)
                        loaded.append((file_spec, content))
                    except StaticDataLoadError as e:
                        detail = e.context.get("parse_error") or e.context.get("error") or e
                        errors.append(
                            StaticTypeError(
                                message=f"Seed file '{file_spec}' failed to parse: {detail}",
                                location=FieldLocation(
                                    agent_name=action_name,
                                    config_field=f"context_scope.seed.{field_name}",
                                    raw_reference=file_spec,
                                ),
                                referenced_agent=action_name,
                                referenced_field=field_name,
                                hint=_seed_parse_hint(resolved),
                            )
                        )
                if loaded:
                    action_seed_data[action_name][field_name] = loaded

        # Phase 2: validate seed field references against loaded data
        self._validate_seed_field_references(action_seed_data, action_seed_keys, errors, warnings)

        return errors, warnings

    def _validate_seed_field_references(
        self,
        action_seed_data: dict[str, dict[str, Any]],
        action_seed_keys: dict[str, set[str]],
        errors: list[StaticTypeError],
        warnings: list[StaticTypeWarning],
    ) -> None:
        """Validate that seed field references in templates match loaded seed data."""
        from jinja2.exceptions import TemplateSyntaxError

        from agent_actions.validation.static_analyzer.reference_extractor import (
            ReferenceExtractor,
        )

        ref_extractor = ReferenceExtractor()

        for action_name, config in self.action_configs.items():
            effective_config = self._resolve_prompt_for_extraction(config)
            try:
                requirements = ref_extractor.extract_from_agent(effective_config)
            except TemplateSyntaxError as exc:
                errors.append(
                    StaticTypeError(
                        message=f"Template syntax error in '{action_name}': "
                        + describe_syntax_error(exc, self.project_root),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="prompt",
                            line_number=exc.lineno,
                        ),
                        referenced_agent=action_name,
                        referenced_field="",
                    )
                )
                continue
            seed_refs = [r for r in requirements if r.source_agent == "seed"]
            if not seed_refs:
                continue

            declared_keys = action_seed_keys.get(action_name, set())
            loaded_data = action_seed_data.get(action_name, {})

            seen_refs: set[str] = set()
            for req in seed_refs:
                ref_key = f"{action_name}:{req.field_path}"
                if ref_key in seen_refs:
                    continue
                seen_refs.add(ref_key)

                parts = req.field_path.split(".", 1)
                seed_key = parts[0]
                nested_path = parts[1] if len(parts) > 1 else None

                # Namespace validation (ERROR — high confidence)
                if seed_key not in declared_keys:
                    hint = (
                        f"Declared seed keys: {', '.join(sorted(declared_keys))}"
                        if declared_keys
                        else f"No seed entries declared for action '{action_name}'."
                    )
                    errors.append(
                        StaticTypeError(
                            message=(
                                f"Action '{action_name}' references seed.{seed_key} "
                                f"but '{seed_key}' is not declared in "
                                f"context_scope.seed"
                            ),
                            location=FieldLocation(
                                agent_name=action_name,
                                config_field=req.location,
                                raw_reference=req.raw_reference,
                            ),
                            referenced_agent=action_name,
                            referenced_field=f"seed.{seed_key}",
                            available_fields=declared_keys,
                            hint=hint,
                        )
                    )
                    continue

                # Nested field validation (WARNING — could be conditional/dynamic)
                if not nested_path or seed_key not in loaded_data:
                    continue
                # Skip wildcard paths — can't validate statically
                if "*" in nested_path:
                    continue

                # A selected seed has one file per value; the path must exist in every one.
                files = loaded_data[seed_key]
                lacking = [spec for spec, c in files if not _nested_key_exists(c, nested_path)]
                if lacking:
                    content = next(c for spec, c in files if spec == lacking[0])
                    available = sorted(content.keys()) if isinstance(content, dict) else []
                    top_field = nested_path.split(".")[0]
                    suggestions = get_close_matches(top_field, available, n=1, cutoff=0.6)
                    files_note = (
                        f" (files: {', '.join(strip_file_prefix(spec) for spec in lacking)})"
                        if len(files) > 1
                        else ""
                    )
                    warnings.append(
                        StaticTypeWarning(
                            message=(
                                f"Seed field '{seed_key}.{nested_path}' referenced "
                                f"in action '{action_name}' does not exist in "
                                f"seed data{files_note}"
                            ),
                            location=FieldLocation(
                                agent_name=action_name,
                                config_field=req.location,
                                raw_reference=req.raw_reference,
                            ),
                            referenced_agent=action_name,
                            referenced_field=f"seed.{seed_key}.{nested_path}",
                            available_fields=set(available),
                            hint=(
                                f"Did you mean: {suggestions[0]}?"
                                if suggestions
                                else f"Available fields: {', '.join(available)}"
                            ),
                        )
                    )

    @staticmethod
    def _resolve_prompt_for_extraction(config: dict[str, Any]) -> dict[str, Any]:
        """Resolve $file: prompt references for seed field extraction.

        Returns the config with the prompt resolved to actual template text.
        Falls back to the original config if resolution fails (e.g. prompt
        file not found — that error is caught by other validators).
        """
        prompt = config.get("prompt", "")
        if not isinstance(prompt, str) or not prompt.startswith("$"):
            return config

        try:
            from agent_actions.prompt.formatter import PromptFormatter

            resolved = PromptFormatter.get_raw_prompt(config)
            return {**config, "prompt": resolved}
        except Exception as exc:
            logger.warning(
                "Cannot resolve prompt for seed field extraction in action '%s': %s",
                config.get("name", "unknown"),
                exc,
            )
            return config

    # ── Vendor base_url support ────────────────────────────────────────

    def _check_vendor_base_url(self) -> list[StaticTypeError]:
        """Refuse base_url on a vendor whose client does not list it as a field."""
        errors: list[StaticTypeError] = []

        from agent_actions.validation.preflight.vendor_compatibility_validator import (
            _resolve_capabilities,
        )

        for action_name, config in self.action_configs.items():
            base_url = config.get("base_url")
            vendor = (config.get("model_vendor") or "").lower()
            # These send no request, and may inherit base_url from defaults. A declared
            # endpoint sends to its own url; base_url written on the action is refused
            # at expansion, and an inherited one is ignored.
            if not base_url or vendor in _VENDORS_WITHOUT_ENDPOINT or project_endpoint(vendor):
                continue

            capabilities = _resolve_capabilities(vendor)
            if capabilities is None or "base_url" in capabilities.get("optional_fields", []):
                continue

            errors.append(
                StaticTypeError(
                    message=(
                        f"Action '{action_name}': vendor '{vendor}' "
                        "does not send requests to base_url."
                    ),
                    location=FieldLocation(
                        agent_name=action_name,
                        config_field="base_url",
                        raw_reference=f"base_url={base_url}",
                    ),
                    referenced_agent=action_name,
                    referenced_field="base_url",
                    hint=(
                        "Remove base_url, or set model_vendor: openai "
                        "for an OpenAI-compatible server."
                    ),
                )
            )

        return errors

    # ── Vendor request parameters ──────────────────────────────────────

    def _check_vendor_params(self) -> list[StaticTypeError]:
        """Refuse a ``vendor_params`` key the vendor's request does not take, or agac sets.

        Also refuse the settings that Anthropic refuses beside ``vendor_params.thinking``.
        """
        from agent_actions.errors import DependencyError
        from agent_actions.llm.providers.generation_params import VENDOR_PARAMS_KEY
        from agent_actions.llm.realtime.services.invocation import _resolve_client

        errors: list[StaticTypeError] = []
        for action_name, config in self.action_configs.items():
            vendor_params = config.get(VENDOR_PARAMS_KEY)
            vendor = (config.get("model_vendor") or "").lower()
            if not vendor_params or not vendor:
                continue
            try:
                client = _resolve_client(vendor)
            except DependencyError:
                continue  # A missing SDK is reported on its own.
            spec = getattr(client, "VENDOR_PARAMS", None)
            # A tool or hitl action sends no request; it may inherit the block from defaults.
            if spec is None:
                continue
            problems = [
                (problem, _VENDOR_PARAMS_KEY_HINT) for problem in spec.defects(vendor_params)
            ]
            if vendor == "anthropic":
                conflicts = _claude_thinking_conflicts(
                    config, vendor_params.get("thinking"), "with thinking on"
                )
                problems += [
                    (problem, _VENDOR_PARAMS_CONFLICT_HINT) for _, _, problem in conflicts
                ]
            for problem, hint in problems:
                errors.append(
                    StaticTypeError(
                        message=f"Action '{action_name}': vendor_params for '{vendor}': "
                        f"{problem}.",
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field=VENDOR_PARAMS_KEY,
                            raw_reference=f"{VENDOR_PARAMS_KEY}={sorted(vendor_params)}",
                        ),
                        referenced_agent=action_name,
                        referenced_field=VENDOR_PARAMS_KEY,
                        hint=hint,
                    )
                )
            if runs_in_batch(config):
                errors.extend(self._unsent_in_batch(action_name, vendor_params, spec.allowed()))
        return errors

    # ── Reasoning level ────────────────────────────────────────────────

    def _check_reasoning(self) -> list[StaticTypeError]:
        """Refuse a ``reasoning`` that agac cannot set on the action's vendor or model, and
        one beside a ``vendor_params`` key that sets the same thing."""
        errors: list[StaticTypeError] = []
        for action_name, config in self.action_configs.items():
            word = config.get("reasoning")
            vendor = (config.get("model_vendor") or "").lower()
            # A tool, hitl or agac-provider action sends no request; it may inherit the level.
            if word is None or (vendor not in SDK_VENDORS and project_endpoint(vendor) is None):
                continue
            for field, problem, fix in _reasoning_problems(vendor, config, word):
                errors.append(
                    StaticTypeError(
                        message=f"Action '{action_name}': {problem}.",
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field=field,
                            raw_reference=f"reasoning={word}, vendor={vendor}, "
                            f"model_name={config.get('model_name')}",
                        ),
                        referenced_agent=action_name,
                        referenced_field=field,
                        hint=fix,
                    )
                )
        return errors

    def _check_sdk_takes_reasoning(self) -> list[StaticTypeError]:
        """Refuse a ``reasoning`` that the installed SDK is too old to send.

        The other SDKs send a name they do not know, in ``extra_body``.
        """
        from agent_actions.errors import DependencyError
        from agent_actions.llm.providers.generation_params import sdk_refusals
        from agent_actions.llm.realtime.services.invocation import _resolve_client

        errors: list[StaticTypeError] = []
        for action_name, config in self.action_configs.items():
            word = config.get("reasoning")
            vendor = (config.get("model_vendor") or "").lower()
            if word is None or vendor not in ("cohere", "gemini", "ollama_local", "ollama_cloud"):
                continue
            sent = reasoning_words(vendor, config).get(word)
            if not sent:
                continue  # Nothing to send, or refused on its own.
            try:
                client = _resolve_client(vendor)
            except DependencyError:
                continue  # A missing SDK is reported on its own.
            package = SDK_VENDORS[vendor][1].replace(".", "-")
            for problem in sdk_refusals(client.VENDOR_PARAMS, sent):
                errors.append(
                    StaticTypeError(
                        message=f"Action '{action_name}': the installed {package} SDK cannot send "
                        f"reasoning: {word}: {problem}.",
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="reasoning",
                            raw_reference=f"reasoning={word}, vendor={vendor}",
                        ),
                        referenced_agent=action_name,
                        referenced_field="reasoning",
                        hint=f"Update the SDK (pip install -U {package}), or write "
                        "reasoning: null on this action.",
                    )
                )
        return errors

    def _check_cohere_thinking_budget(self) -> list[StaticTypeWarning]:
        """Warn when the thinking that agac sets on a Cohere action leaves no room to answer."""
        warnings: list[StaticTypeWarning] = []
        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            level = reasoning_words(vendor, config).get(config.get("reasoning") or "", {})
            budget = level.get("thinking", {}).get("token_budget") if vendor == "cohere" else None
            place, limit = _first_set("max_tokens", [*_vendor_params_places(config), ("", config)])
            # Cohere's docs: leave at least 1K tokens for the answer.
            if budget is None or not _is_number(limit) or limit >= budget + 1000:
                continue
            field = f"{place}.max_tokens" if place else "max_tokens"
            warnings.append(
                StaticTypeWarning(
                    message=(
                        f"Action '{action_name}': reasoning: {config['reasoning']} lets the model "
                        f"think for {budget} tokens, and {field}: {limit} leaves too few for the "
                        "answer."
                    ),
                    location=FieldLocation(
                        agent_name=action_name,
                        config_field=field,
                        raw_reference=f"reasoning={config['reasoning']}, max_tokens={limit}",
                    ),
                    referenced_agent=action_name,
                    referenced_field=field,
                    hint=f"Set {field} to {budget + 1000} or more, or write a lower level.",
                )
            )
        return warnings

    def _check_claude_level_settings(
        self,
    ) -> tuple[list[StaticTypeError], list[StaticTypeWarning]]:
        """The settings beside a ``reasoning`` that makes a Claude model think.

        Returns (errors, warnings): each setting that Anthropic refuses with thinking on,
        and a ``max_tokens`` left unset, which the thinking then shares with the answer.
        """
        errors: list[StaticTypeError] = []
        warnings: list[StaticTypeWarning] = []
        for action_name, config in self.action_configs.items():
            word = config.get("reasoning")
            vendor = (config.get("model_vendor") or "").lower()
            if vendor != "anthropic" or word in (None, "off"):
                continue
            words = reasoning_words(vendor, config)
            if word not in words:
                continue  # Refused on its own.
            model_name = str(config.get("model_name") or "")
            for place, key, problem in _claude_thinking_conflicts(
                config, words[word]["thinking"], f"with reasoning: {word}"
            ):
                field, fix = key, f"Write {key}: null on this action"
                if place:
                    field, fix = f"{place}.{key}", f"Remove {key} from {place}"
                if "off" in words and not claude_is_4_7_or_later(model_name):
                    fix += ", or write reasoning: off"
                errors.append(
                    StaticTypeError(
                        message=f"Action '{action_name}': {problem}.",
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field=field,
                            raw_reference=f"reasoning={word}, model_name={model_name}",
                        ),
                        referenced_agent=action_name,
                        referenced_field=field,
                        hint=f"{fix}.",
                    )
                )
            _, max_tokens = _first_set(
                "max_tokens", [*_vendor_params_places(config), ("", config)]
            )
            if max_tokens is None:
                warnings.append(
                    StaticTypeWarning(
                        message=(
                            f"Action '{action_name}': reasoning: {word} with no max_tokens: agac "
                            f"sends max_tokens: {CLAUDE_DEFAULT_MAX_TOKENS}, and the thinking "
                            "counts against it."
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="max_tokens",
                            raw_reference=f"reasoning={word}, max_tokens=None",
                        ),
                        referenced_agent=action_name,
                        referenced_field="max_tokens",
                        hint="Set max_tokens on this action, with room for the thinking and the "
                        "answer.",
                    )
                )
        return errors, warnings

    def _check_vendor_param_values(self) -> list[StaticTypeWarning]:
        """Warn on a ``vendor_params`` value or nested name the vendor's SDK does not know.

        A warning only: an SDK older than the value does not know it either. A server that
        speaks OpenAI's API has values of its own and is not checked.
        """
        from agent_actions.errors import DependencyError
        from agent_actions.llm.providers.generation_params import VENDOR_PARAMS_KEY
        from agent_actions.llm.providers.vendor_param_values import value_defects
        from agent_actions.llm.realtime.services.invocation import _resolve_client

        warnings: list[StaticTypeWarning] = []
        for action_name, config in self.action_configs.items():
            vendor_params = config.get(VENDOR_PARAMS_KEY)
            vendor = (config.get("model_vendor") or "").lower()
            if not vendor_params or not vendor:
                continue
            if wire_vendor(vendor) != vendor or (vendor == "openai" and config.get("base_url")):
                continue
            try:
                client = _resolve_client(vendor)
            except DependencyError:
                continue  # A missing SDK is reported on its own.
            spec = getattr(client, "VENDOR_PARAMS", None)
            if spec is None:
                continue
            warnings.extend(
                StaticTypeWarning(
                    message=f"Action '{action_name}': vendor_params for '{vendor}': {problem}.",
                    location=FieldLocation(
                        agent_name=action_name,
                        config_field=VENDOR_PARAMS_KEY,
                        raw_reference=f"{VENDOR_PARAMS_KEY}={sorted(vendor_params)}",
                    ),
                    referenced_agent=action_name,
                    referenced_field=VENDOR_PARAMS_KEY,
                    hint=_VENDOR_PARAMS_VALUE_HINT,
                )
                for problem in value_defects(spec, vendor_params)
            )
        return warnings

    # ── OpenAI reasoning models ────────────────────────────────────────

    def _openai_actions(self) -> Iterator[tuple[str, str, dict[str, tuple[str, Any]]]]:
        """Each action that calls OpenAI: its name, its model, and what its request sends.

        Each of ``_OPENAI_SETTINGS`` comes with the place that sets it, "" for the action.
        A server at a ``base_url`` is not OpenAI.
        """
        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            model_name = config.get("model_name")
            if vendor != "openai" or config.get("base_url") or not isinstance(model_name, str):
                continue
            places = _vendor_params_places(config)
            # The SDK lays extra_body over the request; a batch line lays it under.
            if runs_in_batch(config):
                places.reverse()
            level = reasoning_words(vendor, config).get(config.get("reasoning") or "", {})
            sent = {key: ("", {**config, **level}.get(key)) for key in _OPENAI_SETTINGS}
            for place, settings in places:
                sent.update({key: (place, settings[key]) for key in sent if key in settings})
            yield action_name, model_name, sent

    def _check_openai_model_settings(self) -> list[StaticTypeWarning]:
        """Warn of a top_p or a stop that the action's OpenAI model does not take."""
        warnings: list[StaticTypeWarning] = []
        for action_name, model_name, sent in self._openai_actions():
            _, effort = sent["reasoning_effort"]
            # (setting, what the model takes, the default that passes)
            refused: list[tuple[str, str, Any]] = []
            if openai_model_reasons(model_name, effort):
                refused.append(
                    ("top_p", "is a reasoning model and takes only the default top_p (1)", 1)
                )
            if openai_model_takes_no_stop(model_name):
                refused.append(("stop", "takes no stop", None))
            for key, takes, default in refused:
                place, value = sent[key]
                if value in (None, default):
                    continue
                field, fix = key, f"Write {key}: null on this action."
                if place:
                    field, fix = f"{place}.{key}", f"Remove {key} from {place}."
                warnings.append(
                    StaticTypeWarning(
                        message=(
                            f"Action '{action_name}': model '{model_name}' {takes}: OpenAI "
                            f"refuses {field}: {value} on every record."
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field=field,
                            raw_reference=f"{field}={value}, model_name={model_name}",
                        ),
                        referenced_agent=action_name,
                        referenced_field=field,
                        hint=fix,
                    )
                )
        return warnings

    def _check_reasoning_model_temperature(self) -> list[StaticTypeError]:
        """Refuse a temperature other than 1 on an OpenAI model that reasons.

        OpenAI refuses it on every record; dropping it would change what the author asked
        for without a word.
        """
        errors: list[StaticTypeError] = []
        for action_name, model_name, sent in self._openai_actions():
            place, temperature = sent["temperature"]
            if temperature is None or temperature == 1:
                continue
            effort_place, effort = sent["reasoning_effort"]
            if not openai_model_reasons(model_name, effort):
                continue
            field, source, fix = "temperature", "", "Set temperature: 1 on this action"
            if place:
                field, source = f"{place}.temperature", f" from {place}"
                fix = f"Remove temperature from {place}"
            if not openai_model_reasons(model_name, "none"):
                off = (
                    f"{effort_place}.reasoning_effort: none" if effort_place else "reasoning: off"
                )
                fix += f", set {off}"
            errors.append(
                StaticTypeError(
                    message=(
                        f"Action '{action_name}': model '{model_name}' is a reasoning model "
                        f"and takes only the default temperature (1), not {temperature}{source}."
                    ),
                    location=FieldLocation(
                        agent_name=action_name,
                        config_field=field,
                        raw_reference=f"{field}={temperature}, model_name={model_name}",
                    ),
                    referenced_agent=action_name,
                    referenced_field=field,
                    hint=f"{fix}, or use a model that does not reason.",
                )
            )
        return errors

    # ── Claude 4.7 and later ───────────────────────────────────────────

    def _check_claude_model_settings(self) -> list[StaticTypeWarning]:
        """Warn of a sampling value or a thinking budget the action's Claude model refuses."""
        from agent_actions.llm.providers.generation_params import VENDOR_PARAMS_KEY

        warnings: list[StaticTypeWarning] = []
        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            model_name = config.get("model_name")
            if vendor != "anthropic" or not isinstance(model_name, str):
                continue
            if not claude_is_4_7_or_later(model_name):
                continue

            vendor_params = config.get(VENDOR_PARAMS_KEY) or {}
            extra_body = vendor_params.get("extra_body")
            passed_through = [
                (VENDOR_PARAMS_KEY, vendor_params),
                (
                    f"{VENDOR_PARAMS_KEY}.extra_body",
                    extra_body if isinstance(extra_body, dict) else {},
                ),
            ]
            # (field, what the model takes, what it refuses, the fix)
            problems: list[tuple[str, str, str, str]] = []
            for key, defaults in _CLAUDE_SAMPLING_DEFAULTS.items():
                if key == "top_p" and model_name.lower().startswith("claude-haiku-5-5"):
                    defaults = (0.99,)  # its default; it refuses 1 too
                place, value = _first_set(key, [*passed_through, ("", config)])
                if value is None or value in defaults:
                    continue
                field, fix = key, f"Write {key}: null on this action."
                if place:
                    field, fix = f"{place}.{key}", f"Remove {key} from {place}."
                problems.append((field, f"only the default {key}", f"{field}: {value}", fix))
            place, thinking = _first_set("thinking", passed_through)
            if isinstance(thinking, dict) and thinking.get("type") == "enabled":
                field = f"{place}.thinking"
                fix = f"Write thinking: {{type: adaptive}} in {place}."
                problems.append((field, "no thinking budget", f"{field} with type: enabled", fix))
            for field, takes, refused, fix in problems:
                warnings.append(
                    StaticTypeWarning(
                        message=(
                            f"Action '{action_name}': model '{model_name}' takes {takes}: "
                            f"Claude 4.7 and later refuse {refused} on every record."
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field=field,
                            raw_reference=f"{refused}, model_name={model_name}",
                        ),
                        referenced_agent=action_name,
                        referenced_field=field,
                        hint=fix,
                    )
                )
        return warnings

    @staticmethod
    def _unsent_in_batch(
        action_name: str, vendor_params: dict[str, Any], allowed: list[str] | None
    ) -> list[StaticTypeError]:
        """Refuse each vendor_params key a batch line cannot carry, on a batch action.

        A key the vendor does not take at all is refused by ``defects`` already.
        """
        from agent_actions.llm.providers.generation_params import VENDOR_PARAMS_KEY

        return [
            StaticTypeError(
                message=(
                    f"Action '{action_name}': vendor_params '{key}' cannot be sent in "
                    "run_mode: batch."
                ),
                location=FieldLocation(
                    agent_name=action_name,
                    config_field=VENDOR_PARAMS_KEY,
                    raw_reference=f"run_mode=batch, {VENDOR_PARAMS_KEY}.{key}",
                ),
                referenced_agent=action_name,
                referenced_field=VENDOR_PARAMS_KEY,
                hint=(
                    "A batch request line is a JSON body with no headers or query string "
                    f"of its own. Set run_mode: online, or remove '{key}'."
                ),
            )
            for key in _BATCH_UNSENT_VENDOR_PARAMS
            if key in vendor_params and (allowed is None or key in allowed)
        ]

    # ── Vendor run-mode compatibility ──────────────────────────────────

    def _check_vendor_run_mode_compatibility(self) -> list[StaticTypeError]:
        """Check that vendor supports the requested run_mode."""
        errors: list[StaticTypeError] = []

        from agent_actions.validation.preflight.vendor_compatibility_validator import (
            _resolve_capabilities,
        )

        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            run_mode = config.get("run_mode", "online")

            # Normalize RunMode enum to string
            if hasattr(run_mode, "value"):
                run_mode = run_mode.value

            if run_mode != "batch" or vendor in ONLINE_ONLY_VENDORS:
                continue

            if vendor == "openai" and config.get("base_url"):
                errors.append(
                    StaticTypeError(
                        message=(
                            f"Action '{action_name}': vendor 'openai' with base_url "
                            "does not support run_mode: batch."
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="run_mode",
                            raw_reference=f"run_mode=batch, base_url={config['base_url']}",
                        ),
                        referenced_agent=action_name,
                        referenced_field="run_mode",
                        hint="Set run_mode: online.",
                    )
                )
                continue

            capabilities = _resolve_capabilities(vendor)
            if capabilities is None:
                continue

            if not capabilities.get("supports_batch"):
                errors.append(
                    StaticTypeError(
                        message=(
                            f"Action '{action_name}': vendor '{vendor}' "
                            "does not support run_mode: batch."
                        ),
                        location=FieldLocation(
                            agent_name=action_name,
                            config_field="run_mode",
                            raw_reference=f"run_mode=batch, vendor={vendor}",
                        ),
                        referenced_agent=action_name,
                        referenced_field="run_mode",
                        hint="Set run_mode: online.",
                    )
                )

        return errors

    def _check_runtime_json_object(self) -> list[StaticTypeWarning]:
        """Warn on a JSON action with no schema on a runtime that ignores json_object.

        The OpenAI client sends json_object exactly when json_mode is on and no
        schema compiled, so this fires under that same condition.
        """
        warnings: list[StaticTypeWarning] = []
        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            profile = RUNTIME_PROFILES.get(vendor)
            if profile is None or profile.enforces_json_object:
                continue
            if not config.get("json_mode", True):
                continue
            if config.get(SCHEMA_KEY) or config.get("schema_name"):
                continue
            warnings.append(
                StaticTypeWarning(
                    message=(
                        f"Action '{action_name}': vendor '{vendor}' "
                        "does not enforce json_object output."
                    ),
                    location=FieldLocation(agent_name=action_name, config_field="schema"),
                    referenced_agent=action_name,
                    referenced_field="schema",
                    hint="Add a schema to this action.",
                )
            )
        return warnings

    # ── Settings the vendor does not take ──────────────────────────────

    def _check_settings_not_taken(self) -> list[StaticTypeWarning]:
        """Warn of each setting, or value of one, that the action's vendor or model does not take.

        The versions of one action share a setting, so they warn once, under its name.
        """
        from agent_actions.llm.providers.generation_params import (
            VENDOR_PARAMS_KEY,
            in_range,
            left_out_beside,
        )
        from agent_actions.validation.preflight.vendor_compatibility_validator import (
            _resolve_capabilities,
        )

        warnings: dict[str, StaticTypeWarning] = {}
        for action_name, config in self.action_configs.items():
            vendor = (config.get("model_vendor") or "").lower()
            table = _resolve_capabilities(vendor) or {}
            if vendor == "openai" and config.get("base_url"):
                table = OPENAI_COMPATIBLE
            # agac-provider, tool and hitl have no row: they send no request.
            if "request_keys" not in table:
                continue
            not_taken = [key for key in SHARED_KEYS if key not in table["request_keys"]]
            not_taken += table.get("ignored_keys", ())
            if vendor != "anthropic":
                not_taken += CLAUDE_ONLY_KEYS
            # (field, what is wrong, the fix)
            problems: list[tuple[str, str, str]] = [
                (
                    key,
                    f"vendor '{vendor}' takes no {key}, so it has no effect",
                    f"Write {key}: null on this action.",
                )
                for key in not_taken
            ]
            model_name = str(config.get("model_name") or "")
            vendor_params = config.get(VENDOR_PARAMS_KEY) or {}
            if vendor == "gemini" and gemini_is_3_6_or_later(model_name):
                for key in table["ignored_keys_since_3_6"]:
                    # A value in vendor_params wins over the action's own.
                    in_params = key in vendor_params
                    problems.append(
                        (
                            f"{VENDOR_PARAMS_KEY}.{key}" if in_params else key,
                            f"model '{model_name}' takes no {key}: Gemini 3.6 and later ignore it",
                            f"Remove {key} from {VENDOR_PARAMS_KEY}."
                            if in_params
                            else f"Write {key}: null on this action.",
                        )
                    )
            for key, bounds in table.get("request_ranges", {}).items():
                value = config.get(key)
                if in_range(value, bounds):
                    continue
                taken = f"a {key} from {bounds[0]} to {bounds[1]}"
                problems.append(
                    (
                        key,
                        f"vendor '{vendor}' takes {taken}, so agac does not send {key}: {value!r}",
                        f"Write {taken} on this action, or {key}: null.",
                    )
                )
            kept, left_out = left_out_beside(config, table) or ("", [])
            problems += [
                (
                    key,
                    f"vendor '{vendor}' takes {kept} or {key}, not both, so agac does not send "
                    f"{key}: {config[key]!r}",
                    f"Write {key}: null on this action.",
                )
                for key in left_out
                if config[key]
            ]
            name = config.get("version_base_name") or action_name
            for field, problem, fix in problems:
                place, _, key = field.rpartition(".")
                value = (vendor_params if place else config).get(key)
                # Unset, or turned off as enable_prompt_caching can be; 0 is a value.
                if value is None or (value is False and key in CLAUDE_ONLY_KEYS):
                    continue
                message = f"Action '{name}': {problem}."
                warnings[message] = StaticTypeWarning(
                    message=message,
                    location=FieldLocation(
                        agent_name=name,
                        config_field=field,
                        raw_reference=f"{field}={value!r}, vendor={vendor}",
                    ),
                    referenced_agent=name,
                    referenced_field=field,
                    hint=fix,
                )
        return list(warnings.values())

    # ── Helpers ────────────────────────────────────────────────────────

    def _seed_folders(self) -> list[SeedFolder]:
        """The folders the runtime loader searches, in its order, so the two agree."""
        if not self.workflow_config_path:
            return []
        return seed_search_folders(self.workflow_config_path)
