"""Unified prompt preparation service for batch and online modes."""

import functools
import logging
import re
import sys
from collections import deque
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from jinja2 import StrictUndefined, Template, TemplateSyntaxError

if TYPE_CHECKING:
    from agent_actions.config.path_config import SeedFolder
    from agent_actions.storage.backend import StorageBackend

from agent_actions.config.types import RunMode
from agent_actions.errors import (
    ConfigurationError,
    RecordContextError,
    TemplateVariableError,
    mark_action_fatal,
)
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events.io_events import ContextFieldNotFoundEvent
from agent_actions.prompt.cache_point import (
    PROMPT_EXTENSIONS,
    has_cache_point,
    take_cache_points,
)
from agent_actions.prompt.context.builder import LLMContextBuilder
from agent_actions.prompt.context.null_namespace import (
    REASON_NO_OUTPUT,
    REASON_NULL,
    REASON_SKIPPED,
    NullNamespace,
    diagnose,
    is_null_namespace,
)
from agent_actions.prompt.context.scope_application import (
    FRAMEWORK_NAMESPACES,
    apply_context_scope,
)
from agent_actions.prompt.context.scope_builder import build_field_context_with_history
from agent_actions.prompt.context.static_loader import (
    StaticDataLoader,
    StaticDataLoadError,
    shared_static_data_loader,
)
from agent_actions.prompt.formatter import PromptFormatter
from agent_actions.prompt.handler import describe_syntax_error
from agent_actions.prompt.jinja_env import DictKeyFirstEnvironment, MissingFieldError
from agent_actions.prompt.prompt_utils import PromptUtils
from agent_actions.utils import deep_json
from agent_actions.utils.template_escape import escape_jinja_in_inline_code

logger = logging.getLogger(__name__)


_NULL_NAMESPACE_TYPE = f"{NullNamespace.__module__}.{NullNamespace.__qualname__}"


def _null_by_record(value: Any) -> bool:
    """Whether the record holds the namespace as null, which a guard or ``ns.*`` can handle."""
    return not isinstance(value, NullNamespace) or value.reason in (
        REASON_SKIPPED,
        REASON_NO_OUTPUT,
        REASON_NULL,
    )


# Containers the place search visits before it gives up; a record's own nesting
# (a 20,000-deep chain) fits, a context of hundreds of thousands of rows does not.
_PLACE_SEARCH_BUDGET = 50_000
_PLACES_KEPT = 16


def _place_in(context: Mapping[str, Any], target: Any, template: str) -> str | None:
    """The dotted place of mapping *target* in *context*, found by identity, or None.

    A mapping can sit at several places (wildcard observe keeps a namespace's dicts by
    reference). The place *template* names wins; with none or several named, a place is
    given only when the whole context was searched and it is the only one.
    """
    # Each node is (parent node index, segment); a place is built only for a match.
    nodes: list[tuple[int, str]] = []
    queue: deque[tuple[int, Any]] = deque()
    complete = True
    for key, value in context.items():
        if isinstance(value, Mapping | list | tuple):
            nodes.append((-1, str(key)))
            queue.append((len(nodes) - 1, value))
    matches: list[int] = []
    while queue:
        index, value = queue.popleft()
        if value is target:
            matches.append(index)
            if len(matches) == _PLACES_KEPT:
                complete = False
                break
            continue
        children = (
            ((f".{key}", child) for key, child in value.items())
            if isinstance(value, Mapping)
            else ((f"[{position}]", child) for position, child in enumerate(value))
        )
        for segment, child in children:
            if not isinstance(child, Mapping | list | tuple):
                continue
            if len(nodes) >= _PLACE_SEARCH_BUDGET:
                complete = False
                break
            nodes.append((index, segment))
            queue.append((len(nodes) - 1, child))
        if not complete:
            break

    places = [_place_of_node(nodes, index) for index in matches]
    named = {place for place in places if _named_in(template, place)}
    if len(named) == 1:
        return named.pop()
    if not named and complete and len(places) == 1:
        return places[0]
    return None


def _place_of_node(nodes: list[tuple[int, str]], index: int) -> str:
    segments: list[str] = []
    while index != -1:
        index, segment = nodes[index]
        segments.append(segment)
    return "".join(reversed(segments))


def _named_in(template: str, place: str) -> bool:
    """Whether *template* reads *place* as a dotted reference (list positions left out)."""
    dotted = re.sub(r"\[\d+\]", "", place)
    return re.search(r"(?<![\w.])" + re.escape(dotted) + r"(?!\w)", template) is not None


# The context and template of the render running in this thread or task, which a
# missing-field error searches for the place of the mapping it was read off.
_RENDERING: ContextVar[tuple[Mapping[str, Any], str] | None] = ContextVar(
    "prompt_rendering", default=None
)


def _place_in_render(target: Any) -> str | None:
    rendering = _RENDERING.get()
    if rendering is None:
        return None
    context, template = rendering
    return _place_in(context, target, template)


def _finalize(value: Any) -> Any:
    return "" if is_null_namespace(value) else value


# Shared by every render: it holds nothing of one render, which `_RENDERING` carries.
_PROMPT_ENV = DictKeyFirstEnvironment(
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
    finalize=_finalize,
    place_of=_place_in_render,
    extensions=PROMPT_EXTENSIONS,
)


@functools.lru_cache(maxsize=256)
def _compile_prompt(escaped_prompt: str) -> Template:
    return _PROMPT_ENV.from_string(escaped_prompt)


def _too_deep_to_render(prompt_context: dict[str, Any]) -> RecordContextError | None:
    """The error for a record whose value nests past what the template's ``{{ }}`` can print.

    ``{{ value }}`` prints a dict or list with Python's ``str()``, which recurses once per
    nesting level. A field at least half the recursion limit deep takes the blame; with
    none, the recursion came from somewhere else (a recursive macro) and this gives None.
    """
    limit = sys.getrecursionlimit()
    depths = {
        f"{namespace}.{field}": deep_json.nesting_depth(value)
        for namespace, fields in prompt_context.items()
        if isinstance(fields, Mapping)
        for field, value in fields.items()
    }
    if not depths or max(depths.values()) < limit // 2:
        return None
    field = max(depths, key=lambda name: depths[name])
    return RecordContextError(
        f"The prompt template cannot render {field}: it is nested {depths[field]} "
        f"levels deep, past what `{{{{ }}}}` can print within Python's recursion limit "
        f"({limit}). Render it with `| tojson`, which has no depth limit, or flatten the "
        "field in a tool action first.",
        context={"field": field, "nesting_depth": depths[field], "recursion_limit": limit},
    )


@dataclass
class PromptPreparationRequest:
    """Groups all parameters for prepare_prompt_with_context() to reduce signature complexity."""

    agent_config: dict[str, Any]
    agent_name: str
    contents: dict[str, Any]
    mode: RunMode = RunMode.ONLINE
    agent_indices: dict[str, int] | None = None
    dependency_configs: dict[str, dict] | None = None
    source_content: Any | None = None
    version_context: dict | None = None
    workflow_metadata: dict | None = None
    current_item: dict | None = None
    file_path: str | None = None
    tools_path: str | None = None
    output_directory: str | None = None
    storage_backend: Optional["StorageBackend"] = None


@dataclass
class PromptPreparationResult:
    """Result of prompt preparation with rendered prompt, LLM context, and metadata."""

    formatted_prompt: str
    llm_context: dict[str, Any]
    passthrough_fields: dict[str, Any]
    metadata: dict[str, Any]
    prompt_context: dict[str, Any] | None = None
    cache_points: tuple[int, ...] = ()
    """The length of the prompt text before each `{% cache_point %}` the render reached."""


def reads_seed_only(context_scope: dict[str, Any] | None) -> bool:
    """Whether *context_scope* neither drops nor passes through a seed field.

    Such a scope only reads the seed, so every record can share one parsed copy. A
    drop removes fields from the record's copy, and a passed-through field is written
    into the output, so those records get a copy of their own.
    """
    scope = context_scope or {}
    return not any(
        str(ref).startswith("seed.")
        for directive in ("drop", "passthrough")
        for ref in scope.get(directive) or ()
    )


class PromptPreparationService:
    """Single point of truth for prompt preparation across batch and online modes."""

    @staticmethod
    def prepare_prompt_with_context(
        agent_config: dict[str, Any],
        agent_name: str,
        contents: dict[str, Any],
        *,
        mode: RunMode = RunMode.ONLINE,
        agent_indices: dict[str, int] | None = None,
        dependency_configs: dict[str, dict] | None = None,
        source_content: Any | None = None,
        version_context: dict | None = None,
        workflow_metadata: dict | None = None,
        current_item: dict | None = None,
        file_path: str | None = None,
        tools_path: str | None = None,
        output_directory: str | None = None,
        storage_backend: Optional["StorageBackend"] = None,
    ) -> PromptPreparationResult:
        """
        Unified entry point for prompt preparation (batch AND online).

        ARCHITECTURE INVARIANT: Single source of truth for context building.
        Both batch and online MUST use this method to ensure context parity.
        Do not add mode-specific context building logic here or in callers.
        """
        request = PromptPreparationRequest(
            agent_config=agent_config,
            agent_name=agent_name,
            contents=contents,
            mode=mode,
            agent_indices=agent_indices,
            dependency_configs=dependency_configs,
            source_content=source_content,
            version_context=version_context,
            workflow_metadata=workflow_metadata,
            current_item=current_item,
            file_path=file_path,
            tools_path=tools_path,
            output_directory=output_directory,
            storage_backend=storage_backend,
        )
        return PromptPreparationService._prepare_prompt_internal(request)

    @staticmethod
    def prepare_prompt_with_field_context(
        agent_config: dict[str, Any],
        agent_name: str,
        contents: dict[str, Any],
        *,
        mode: RunMode = RunMode.ONLINE,
        field_context: dict[str, Any],
        tools_path: str | None = None,
    ) -> PromptPreparationResult:
        """Prepare prompt using pre-loaded field_context, skipping context loading."""
        logger.debug(
            "Preparing prompt with pre-loaded context for '%s' in %s mode", agent_name, mode
        )

        raw_prompt = PromptFormatter.get_raw_prompt(agent_config)
        context_scope = agent_config.get("context_scope", {})

        # A guard context may carry the seed, shared and read-only; the prompt loads its
        # own, which `context_scope` drops then edit.
        if "seed" in field_context:
            field_context = {k: v for k, v in field_context.items() if k != "seed"}
        static_data = PromptPreparationService.load_seed_data(
            agent_config,
            context_scope,
            agent_name,
            source=field_context.get("source"),
            shared=reads_seed_only(context_scope),
        )

        if not context_scope:
            PromptPreparationService._raise_missing_context_scope(agent_config, agent_name)

        prompt_context, llm_additional_context, passthrough_fields = apply_context_scope(
            field_context,
            context_scope,
            static_data=static_data,
            action_name=agent_name,
        )

        llm_context = PromptPreparationService._build_llm_context(
            mode=mode,
            llm_additional_context=llm_additional_context,
            context_scope=context_scope,
        )

        formatted_prompt = PromptPreparationService._render_prompt_template(
            raw_prompt,
            prompt_context,
            agent_name=agent_name,
            mode=mode,
        )

        formatted_prompt = PromptPreparationService._resolve_and_inject_dispatch(
            formatted_prompt, llm_context, agent_config, tools_path
        )
        formatted_prompt, cache_points = (
            take_cache_points(formatted_prompt)
            if has_cache_point(raw_prompt)
            else (formatted_prompt, ())
        )

        metadata = {
            "mode": mode,
            "field_context_keys": list(field_context.keys()),
            "observe_fields": list(llm_additional_context.keys()),
            "passthrough_fields": list(passthrough_fields.keys()),
            "prompt_length": len(formatted_prompt),
            "llm_context_keys": list(llm_context.keys()) if isinstance(llm_context, dict) else [],
            "preloaded_context": True,
        }

        return PromptPreparationResult(
            formatted_prompt=formatted_prompt,
            llm_context=llm_context,
            passthrough_fields=passthrough_fields,
            metadata=metadata,
            prompt_context=prompt_context,
            cache_points=cache_points,
        )

    @staticmethod
    def _prepare_prompt_internal(request: PromptPreparationRequest) -> PromptPreparationResult:
        """Orchestrate the complete prompt preparation pipeline from template to final output."""
        if request.agent_config is None:
            from agent_actions.errors.preflight import ContextStructureError  # type: ignore[unreachable]  # noqa: I001

            raise ContextStructureError(
                "agent_config is required and cannot be None",
                expected_fields=["agent_config"],
                actual_fields=[],
                agent_name=request.agent_name,
                mode=request.mode,
            )

        logger.debug(
            "Preparing prompt for agent '%s' in %s mode", request.agent_name, request.mode
        )

        agent_indices = request.agent_indices or {}

        raw_prompt = PromptFormatter.get_raw_prompt(request.agent_config)
        logger.debug("Loaded raw prompt (length: %d)", len(raw_prompt))

        context_scope = request.agent_config.get("context_scope", {})

        field_context = build_field_context_with_history(
            agent_name=request.agent_name,
            agent_config=request.agent_config,
            agent_indices=agent_indices,
            source_content=request.source_content,
            version_context=request.version_context,
            workflow_metadata=request.workflow_metadata,
            current_item=request.current_item,
            context_scope=context_scope,
        )
        field_context_metadata: dict[str, Any] = field_context.pop("_dependency_metadata", {})
        logger.debug("Built field context with %d top-level keys", len(field_context))

        static_data = PromptPreparationService.load_seed_data(
            request.agent_config,
            context_scope,
            request.agent_name,
            source=field_context.get("source"),
            shared=reads_seed_only(context_scope),
        )

        if not context_scope:
            PromptPreparationService._raise_missing_context_scope(
                request.agent_config, request.agent_name
            )

        prompt_context, llm_additional_context, passthrough_fields = apply_context_scope(
            field_context,
            context_scope,
            static_data=static_data,
            action_name=request.agent_name,
        )
        logger.debug(
            "Applied context_scope: observe=%d, passthrough=%d, static_data=%d",
            len(llm_additional_context),
            len(passthrough_fields),
            len(static_data),
        )
        logger.debug(
            "prompt_context namespaces after apply_context_scope: %s",
            list(prompt_context.keys()),
        )

        llm_context = PromptPreparationService._build_llm_context(
            mode=request.mode,
            llm_additional_context=llm_additional_context,
            context_scope=context_scope,
        )
        logger.debug("Built LLM context for %s mode with %d keys", request.mode, len(llm_context))

        formatted_prompt = PromptPreparationService._render_prompt_template(
            raw_prompt,
            prompt_context,
            agent_name=request.agent_name,
            mode=request.mode,
            field_context_metadata=field_context_metadata,
        )

        formatted_prompt = PromptPreparationService._resolve_and_inject_dispatch(
            formatted_prompt, llm_context, request.agent_config, request.tools_path
        )
        formatted_prompt, cache_points = (
            take_cache_points(formatted_prompt)
            if has_cache_point(raw_prompt)
            else (formatted_prompt, ())
        )

        metadata: dict[str, Any] = {
            "mode": request.mode,
            "field_context_keys": list(field_context.keys()),
            "observe_fields": list(llm_additional_context.keys()),
            "passthrough_fields": list(passthrough_fields.keys()),
            "drop_fields": context_scope.get("drop", []) if context_scope else [],
            "prompt_length": len(formatted_prompt),
            "llm_context_keys": list(llm_context.keys()) if isinstance(llm_context, dict) else [],
        }

        logger.debug(
            "Prompt preparation complete for '%s': prompt_length=%d, llm_context_keys=%d",
            request.agent_name,
            metadata["prompt_length"],
            len(metadata["llm_context_keys"]),
        )

        return PromptPreparationResult(
            formatted_prompt=formatted_prompt,
            llm_context=llm_context,
            passthrough_fields=passthrough_fields,
            metadata=metadata,
            prompt_context=prompt_context,
            cache_points=cache_points,
        )

    @staticmethod
    def _render_prompt_template(  # noqa: C901
        raw_prompt: str,
        prompt_context: dict[str, Any],
        *,
        agent_name: str | None = None,
        mode: str | None = None,
        field_context_metadata: dict[str, Any] | None = None,
    ) -> str:
        """Render the Jinja2 template with the given context.

        Raises:
            TemplateVariableError: If template syntax is invalid or rendering fails.
        """
        # A cache point is a tag, which only a render turns into no text.
        if not prompt_context and not has_cache_point(raw_prompt):
            logger.debug("No prompt_context, using raw prompt")
            return raw_prompt

        try:
            raw_prompt = escape_jinja_in_inline_code(raw_prompt)
            template = _compile_prompt(raw_prompt)
            rendering = _RENDERING.set((prompt_context, raw_prompt))
            try:
                formatted_prompt = template.render(**prompt_context)
            finally:
                _RENDERING.reset(rendering)
            logger.debug("Rendered prompt template with Jinja2")
            return str(formatted_prompt)

        except TemplateSyntaxError as e:
            logger.debug("Jinja2 template syntax error: %s", e)
            # The template is malformed for every record, not just this one.
            error = TemplateVariableError(
                missing_variables=[],
                available_variables=list(prompt_context.keys()),
                template_line=e.lineno,
                agent_name=agent_name or "",
                mode=mode or "",
                cause=e,
                detail=describe_syntax_error(e),
            )
            mark_action_fatal(error)
            raise error from e
        except Exception as e:
            too_deep = (
                _too_deep_to_render(prompt_context) if isinstance(e, RecursionError) else None
            )
            if too_deep is not None:
                raise too_deep from e
            logger.exception("Error rendering prompt template: %s", e)

            namespace_context: dict[str, list[str]] = {}
            available_refs = []

            def _collect_refs_with_namespace(prefix: str, value: Any) -> None:
                if prefix:
                    available_refs.append(prefix)
                    parts = prefix.split(".", 1)
                    ns = parts[0]
                    if ns not in namespace_context:
                        namespace_context[ns] = []
                    if len(parts) > 1:
                        namespace_context[ns].append(parts[1])
                if isinstance(value, dict):
                    for child_key, child_value in value.items():
                        child_prefix = f"{prefix}.{child_key}" if prefix else child_key
                        _collect_refs_with_namespace(child_prefix, child_value)

            _collect_refs_with_namespace("", prompt_context)

            error_str = str(e)
            missing = []
            # A name Jinja reports as a missing attribute is a field read off a
            # value, not a namespace. Off a null namespace, the raised error's
            # null-namespace hint diagnoses it; off any other value, Jinja's own
            # text is the detail.
            attribute_read = False
            detail: str | None = None
            if isinstance(e, MissingFieldError) and isinstance(
                prompt_context.get(e.place), NullNamespace
            ):
                # A null namespace answers only for its optional fields; a read of any
                # other is the read off a null namespace it was without them.
                missing.append(e.field)
                attribute_read = True
            elif isinstance(e, MissingFieldError):
                missing.append(f"{e.place}.{e.field}")
                detail = error_str
            elif "has no attribute" in error_str or "is undefined" in error_str:
                import re

                attribute_match = re.search(r"has no attribute '([^']+)'", error_str)
                if attribute_match:
                    missing.append(attribute_match.group(1))
                    attribute_read = True
                    if not error_str.startswith(
                        ("'None' has no attribute", f"'{_NULL_NAMESPACE_TYPE} object'")
                    ):
                        detail = error_str
                else:
                    undefined_match = re.search(r"'([^']+)' is undefined", error_str)
                    if undefined_match:
                        missing.append(undefined_match.group(1))

            for var in missing:
                if "." in var:
                    ns, field = var.split(".", 1)
                    available = namespace_context.get(ns, [])
                    fire_event(
                        ContextFieldNotFoundEvent(
                            action_name=agent_name or "",
                            field_ref=field,
                            namespace=ns,
                            available_fields=available,
                        )
                    )
                elif not attribute_read:
                    owners = [
                        ns
                        for ns, fields in namespace_context.items()
                        if any(f.split(".", 1)[0] == var for f in fields)
                    ]
                    fire_event(
                        ContextFieldNotFoundEvent(
                            action_name=agent_name or "",
                            field_ref=var,
                            namespace="",
                            available_fields=list(namespace_context.keys()),
                            defined_in=owners,
                        )
                    )

            # Detect fields that exist in storage but weren't loaded (no schema)
            storage_hints: dict[str, Any] = {}
            if field_context_metadata and missing:
                for var in missing:
                    if "." in var:
                        ns, field = var.split(".", 1)
                        ns_meta = field_context_metadata.get(ns)
                        if ns_meta is None:
                            continue
                        stored = ns_meta.get("stored_fields", [])
                        loaded = ns_meta.get("loaded_fields", [])
                        if field in stored and field not in loaded:
                            storage_hints[var] = {
                                "namespace": ns,
                                "field": field,
                                "stored_count": ns_meta.get("stored_count", 0),
                                "loaded_count": ns_meta.get("loaded_count", 0),
                            }
                    else:
                        # Takes first matching namespace; ambiguous if bare field exists in
                        # multiple
                        field = var
                        for ns, ns_meta in field_context_metadata.items():
                            stored = ns_meta.get("stored_fields", [])
                            loaded = ns_meta.get("loaded_fields", [])
                            if field in stored and field not in loaded:
                                storage_hints[var] = {
                                    "namespace": ns,
                                    "field": field,
                                    "stored_count": ns_meta.get("stored_count", 0),
                                    "loaded_count": ns_meta.get("loaded_count", 0),
                                }
                                break

            # Null namespace hint at fan-in. Gate on a null namespace being in
            # scope, not on the error text — Jinja names the dereferenced
            # object, so a "'None'" prefix silently misses the sentinel.
            null_namespace_hints: dict[str, dict[str, Any]] = {}
            if any(is_null_namespace(v) for v in prompt_context.values()):
                attribute_name = missing[0] if missing else None
                if attribute_name:
                    # Find which null namespace the template referenced with
                    # this attribute by scanning for {{ ns.attr }} patterns.
                    import re as _re

                    null_ns_set = {
                        k
                        for k, v in prompt_context.items()
                        if is_null_namespace(v) and k not in FRAMEWORK_NAMESPACES
                    }
                    blamed_ns: str | None = None
                    for ns in null_ns_set:
                        if _re.search(
                            r"\{\{[\s\-]*" + _re.escape(ns) + r"\." + _re.escape(attribute_name),
                            raw_prompt,
                        ):
                            blamed_ns = ns
                            break

                    if blamed_ns:
                        other_ns = [
                            k
                            for k, v in prompt_context.items()
                            if v is not None
                            and isinstance(v, dict)
                            and k not in FRAMEWORK_NAMESPACES
                        ]
                        blamed_value = prompt_context[blamed_ns]
                        remediation = diagnose(blamed_ns, blamed_value, agent_name or "")
                        if _null_by_record(blamed_value):
                            remediation += (
                                f" Other namespaces present: "
                                f"{', '.join(sorted(other_ns)) if other_ns else '(none)'}."
                                f" Consider adding a guard to '{agent_name}' to "
                                f"exclude these records, using "
                                f"'{blamed_ns}.*' (null-safe) instead of "
                                f"specific fields, or observing the field as optional "
                                f"('{blamed_ns}.{attribute_name}?')."
                            )
                        null_namespace_hints[blamed_ns] = {
                            "alternate_deps": other_ns,
                            "remediation": remediation,
                        }

            raise TemplateVariableError(
                missing_variables=missing,
                available_variables=available_refs,
                agent_name=agent_name or "",
                mode=mode or "",
                cause=e,
                namespace_context=namespace_context,
                field_context_metadata=field_context_metadata if field_context_metadata else None,
                storage_hints=storage_hints if storage_hints else None,
                null_namespace_hints=null_namespace_hints if null_namespace_hints else None,
                detail=detail,
            ) from e

    @staticmethod
    def load_seed_data(
        agent_config: dict[str, Any],
        context_scope: dict[str, Any],
        agent_name: str,
        source: Mapping[str, Any] | None = None,
        *,
        shared: bool = False,
    ) -> dict[str, Any]:
        """Load the seed files `context_scope.seed` declares for one record; `{}` when it declares
        none.

        The prompt and the guard context (`build_guard_context`) both load through here.
        ``source`` is the record's own fields, read by a seed entry that selects its file
        by one of them. ``shared`` reads through one loader per seed directory, so each
        file is parsed once for the process; its values are shared between callers and
        must not be written to.
        """
        seed_config = context_scope.get("seed") if context_scope else None
        if not seed_config:
            return {}

        try:
            logger.debug("[SEED_DATA_LOAD] Starting seed data loading...")
            folders = PromptPreparationService._seed_folders(
                agent_config.get("workflow_config_path")
            )
            logger.debug("[SEED_DATA_LOAD] Seed folders: %s", [f.label for f in folders])

            static_data_loader = (
                shared_static_data_loader(folders) if shared else StaticDataLoader(folders)
            )
            static_data = static_data_loader.load_static_data(
                seed_config, source=source, action_name=agent_name
            )

            logger.debug(
                "[SEED_DATA_LOAD] Loaded %d seed data files: %s",
                len(static_data),
                list(static_data.keys()),
            )
            logger.debug("[SEED_DATA_LOAD] Seed data keys: %s", list(static_data.keys()))
            return static_data
        except StaticDataLoadError as e:
            logger.exception("Failed to load static data: %s", e)
            raise
        except ConfigurationError:
            raise
        except Exception as e:
            logger.exception("Unexpected error loading static data: %s", e)
            raise StaticDataLoadError(
                f"Failed to load static data: {e!s}",
                context={
                    "agent_name": agent_name,
                    "error": str(e),
                    "error_type": "unexpected_static_data_error",
                },
                cause=e,
            ) from e

    @staticmethod
    def _resolve_and_inject_dispatch(
        formatted_prompt: str,
        llm_context: dict[str, Any],
        agent_config: dict[str, Any],
        tools_path: str | None = None,
    ) -> str:
        """Resolve tools_path from agent_config if needed and inject dispatch_task() results."""
        if not tools_path:
            from agent_actions.utils.tools_resolver import resolve_tools_path

            tools_path = resolve_tools_path(agent_config)

        if tools_path:
            formatted_prompt, _ = PromptUtils.inject_function_outputs_into_prompt(
                formatted_prompt,
                tools_path,
                deep_json.dumps(llm_context, ensure_ascii=False),
                agent_config=agent_config,
            )
            logger.debug("Injected function outputs for dispatch_task()")

        return formatted_prompt

    @staticmethod
    def _build_llm_context(
        mode: str,
        llm_additional_context: dict[str, Any],
        context_scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Build the complete LLM context by delegating to the mode-specific builder.

        When context_scope is defined, only observe fields form the LLM context.
        Raw contents never bypass the context_scope gate.

        Raises:
            ConfigurationError: If context_scope is not defined.
            ValueError: If mode is not RunMode.BATCH or RunMode.ONLINE.
        """
        if not context_scope:
            raise ConfigurationError(
                "context_scope is required. Every action must declare data dependencies.",
                context={
                    "hint": "Add context_scope with observe, passthrough, or drop directives."
                },
            )

        # Observe fields (in llm_additional_context) are the sole source of LLM context.
        # Raw contents are never used as the base — context_scope is the gate.
        base: dict[str, Any] = {}

        if mode == RunMode.BATCH:
            return LLMContextBuilder.build_llm_context_for_batch(
                row_content=base,
                llm_context=llm_additional_context,
                context_scope=context_scope,
            )
        if mode == RunMode.ONLINE:
            result = LLMContextBuilder.build_llm_context_for_online(
                processed_context=base,
                llm_additional_context=llm_additional_context,
                context_scope=context_scope,
            )
            return result if isinstance(result, dict) else {}
        raise ValueError(f"Invalid mode '{mode}'. Must be 'batch' or 'online'.")

    @staticmethod
    def _raise_missing_context_scope(agent_config: dict[str, Any], agent_name: str) -> None:
        """Raise ConfigurationError for missing/null context_scope with an actionable hint."""
        context_scope = agent_config.get("context_scope")
        if context_scope is None and "context_scope" in agent_config:
            hint = (
                "context_scope is null — check YAML indentation. "
                "observe/passthrough/drop must be indented under context_scope."
            )
        else:
            hint = "Add context_scope with observe/passthrough/drop directives."
        raise ConfigurationError(
            f"context_scope is required on action '{agent_name}'. {hint}",
            context={"agent_name": agent_name},
        )

    @staticmethod
    def _seed_folders(workflow_config_path: str | None) -> list["SeedFolder"]:
        """The folders a seed reference is looked for in; none at all is an error here.

        Raises:
            StaticDataLoadError: If no seed folder exists at the workflow root, the
                project root, or under ``seed_data_paths``.
        """
        from agent_actions.config.path_config import record_seed_search_folders

        folders = record_seed_search_folders(workflow_config_path)
        if folders:
            return folders

        raise StaticDataLoadError(
            "Seed data directory not found. Create a 'seed_data' folder "
            "at workflow root (same level as agent_config/, schema/, prompt_store/) "
            "to store static reference data files, or list shared folders under "
            "seed_data_paths in agent_actions.yml.",
            context={
                "workflow_config_path": str(workflow_config_path),
                "error_type": "missing_seed_data_directory",
            },
        )
