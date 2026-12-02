"""Context scope application and LLM context formatting."""

import logging
from collections import Counter
from collections.abc import Mapping
from typing import Any

from agent_actions.errors import ConfigurationError, RecordContextError
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.logging.events.io_events import (
    ContextFieldSkippedEvent,
    ContextScopeAppliedEvent,
)
from agent_actions.prompt.context.null_namespace import (
    ABSENT_NAMESPACE,
    OptionalFieldsNamespace,
    is_null_namespace,
)
from agent_actions.prompt.context.scope_builder import VersionNamespaceBuilder
from agent_actions.prompt.context.scope_namespace import _extract_content_data
from agent_actions.prompt.context.scope_parsing import (
    extract_action_fields,
    extract_field_value,
    parse_field_reference,
)
from agent_actions.record.reasons import OBSERVE_FIELD_MISSING, SOURCE_UNRESOLVED
from agent_actions.record.state import CASCADE_BLOCKING_VALUES
from agent_actions.utils.constants import RUNTIME_BUS_NAMESPACES
from agent_actions.utils.content import get_existing_content, require_content_envelope
from agent_actions.utils.dict import pop_nested_value
from agent_actions.utils.readonly import plain_copy

logger = logging.getLogger(__name__)

# Sentinel distinguishing "field not found" from a field whose value is falsy (0, "", False, None).
_MISSING = object()


def _resolve_missing_field(
    prompt_context: dict,
    ns_name: str,
    field_ref: str,
    action_name: str,
    directive: str,
) -> None:
    """Handle a missing field reference during scope application.

    Three cases:
    1. Namespace is null (NullNamespace sentinel or legacy None) → return None
    2. Namespace exists as dict but field is missing:
       - observe → raise RecordContextError (prevents None injection into prompts)
       - passthrough/drop → return None (match guard semantics)
    3. Namespace not in prompt_context at all → raise (config bug / typo)

    An observe entry marked optional never reaches here: it takes its default.
    """
    if ns_name in prompt_context and is_null_namespace(prompt_context[ns_name]):
        logger.debug(
            "[%s NULL-SAFE] '%s' on action '%s': namespace '%s' is "
            "null (guard-skipped/filtered), resolving field as None",
            directive.upper(),
            field_ref,
            action_name,
            ns_name,
        )
        return None

    if ns_name in prompt_context and isinstance(prompt_context[ns_name], dict):
        if directive == "observe":
            raise RecordContextError(
                f"context_scope.observe field '{field_ref}' not found in namespace '{ns_name}'",
                context={
                    "action": action_name,
                    "field_ref": field_ref,
                    "directive": directive,
                    "operation": "apply_context_scope",
                    "hint": f"Namespace '{ns_name}' exists but field is missing. "
                    f"Upstream action may have produced incomplete output. A field a "
                    f"record may lack can be observed as optional ('{field_ref}?').",
                },
            )
        logger.warning(
            "[%s NULL-SAFE] '%s' on action '%s': field not found in namespace '%s', "
            "resolving as None to match guard semantics",
            directive.upper(),
            field_ref,
            action_name,
            ns_name,
            extra=DIAGNOSTIC,
        )
        return None

    raise RecordContextError(
        f"context_scope.{directive} field '{field_ref}' not found at runtime",
        context={
            "action": action_name,
            "field_ref": field_ref,
            "directive": directive,
            "operation": "apply_context_scope",
            "hint": f"Namespace '{ns_name}' not found in field_context. "
            f"Check the dependency graph for '{action_name}'.",
        },
    )


def _missing_observe_fields(
    errors: list[RecordContextError], action_name: str
) -> RecordContextError:
    """One error for every explicit observe ref the record lacks, in observe order.

    A single missing field keeps its own error and message; several are named together,
    with ``field_refs`` beside the first ``field_ref`` in the context.
    """
    if len(errors) == 1:
        return errors[0]
    refs = [e.context.get("field_ref") for e in errors]
    quoted = ", ".join(f"'{ref}'" for ref in refs)
    return RecordContextError(
        f"context_scope.observe fields {quoted} not found in this record",
        context={
            "action": action_name,
            "field_ref": refs[0],
            "field_refs": refs,
            "directive": "observe",
            "operation": "apply_context_scope",
            "hint": "Upstream actions may have produced incomplete output; every field "
            "named is missing from this record.",
        },
    )


# Framework-injected namespaces that are always available for template rendering
# regardless of context_scope.observe/passthrough. These are not user data —
# they are iteration context, static reference data, and workflow metadata.
# Source: build_field_context_with_history() in scope_builder.py
FRAMEWORK_NAMESPACES = frozenset({"version", "seed", "workflow", "loop"})

# Field schemas for the fixed-shape framework namespaces. Single source of truth
# used by (1) runtime population (build_workflow_metadata below), (2) inspect
# context preview, and (3) any future static field-existence checks. `seed`,
# `source`, and `loop` are user-shaped and therefore not listed here.
FRAMEWORK_FIELDS: dict[str, tuple[str, ...]] = {
    "workflow": ("name", "run_id"),
    "version": ("i", "idx", "length", "first", "last"),
}


def build_workflow_metadata(name: str, run_id: str | None = None) -> dict[str, Any]:
    """Runtime workflow namespace matching FRAMEWORK_FIELDS['workflow'].

    `run_id` is None before a run is registered (e.g. batch prep) — the key is
    still emitted so `{{ workflow.run_id }}` renders as an empty string rather
    than raising TemplateVariableError."""
    return {"name": name, "run_id": run_id or ""}


__all__ = [
    "apply_context_scope",
    "apply_context_scope_for_records",
    "plan_flat_observed_keys",
    "FRAMEWORK_NAMESPACES",
    "FRAMEWORK_FIELDS",
    "build_workflow_metadata",
]


def apply_context_scope(  # noqa: C901
    field_context: dict,
    context_scope: dict,
    static_data: dict | None = None,
    action_name: str = "unknown",
    report_inert_drops: bool = True,
) -> tuple[dict, dict, dict]:
    """
    Apply context_scope rules, returning (prompt_context, llm_context, passthrough_fields).

    Adds SEED namespace from static_data parameter (namespace #3 per anatomy_action.md).
    This is the 5th namespace that gets added to field_context before filtering.

    Args:
        field_context: Input context with {source, {dep_name}, version, workflow} namespaces
        context_scope: Dict with observe/passthrough/drop lists
        static_data: Optional seed data to add under 'seed' namespace
        action_name: Name of the action for event logging

    Returns:
        Tuple of (prompt_context, llm_context, passthrough_fields)
    """
    # Early return: no directive keys declared at all = pass everything through.
    # Distinct from {"observe": []} which means "gate to framework namespaces only".
    if (
        "observe" not in context_scope
        and "passthrough" not in context_scope
        and "drop" not in context_scope
    ):
        return (plain_copy(field_context), {}, {})

    # Deep copy to avoid mutating original field_context
    prompt_context = plain_copy(field_context)
    llm_context: dict[str, dict[str, Any]] = {}
    passthrough_fields: dict[str, dict[str, Any]] = {}

    # Process STATIC_DATA: Add SEED namespace (namespace #3)
    if static_data:
        logger.debug("[STATIC_DATA] Merging %s static data fields into context", len(static_data))
        logger.debug("[STATIC_DATA] Fields: %s", list(static_data.keys()))

        # 'seed' is reserved for static data injection (SPECIAL_NAMESPACES blocks it upstream too).
        if "seed" in prompt_context:
            raise ConfigurationError(
                "Namespace collision: action named 'seed' conflicts with the seed data namespace. "
                "Rename the action to avoid overwriting its output with static seed data.",
                context={
                    "action_name": action_name,
                    "conflicting_namespace": "seed",
                },
            )
        prompt_context["seed"] = static_data
        logger.debug("[SEED_DATA] Added to prompt_context under 'seed' namespace")

    # Process PASSTHROUGH first: extract from pre-drop prompt_context.
    # Drop is then applied to passthrough_fields explicitly below,
    # so the drop directive removes fields from both observe and output.
    passthrough_refs = context_scope.get("passthrough", [])
    for field_ref in passthrough_refs:
        try:
            ns_name, field_name = parse_field_reference(field_ref)

            if field_name == "*":
                action_fields = extract_action_fields(prompt_context, ns_name)
                if action_fields:
                    passthrough_fields.setdefault(ns_name, {}).update(action_fields)
            else:
                value = extract_field_value(prompt_context, ns_name, field_name, default=_MISSING)

                if value is _MISSING:
                    _resolve_missing_field(
                        prompt_context, ns_name, field_ref, action_name, "passthrough"
                    )
                    value = None

                passthrough_fields.setdefault(ns_name, {})[field_name] = value

        except ValueError as e:
            fire_event(
                ContextFieldSkippedEvent(
                    action_name=action_name,
                    field_ref=field_ref,
                    reason=str(e),
                    directive="passthrough",
                )
            )
            continue

    # Process DROP: Remove from prompt_context (observe) and passthrough_fields (output)
    drop_refs = context_scope.get("drop", [])
    for field_ref in drop_refs:
        try:
            ns_name, field_name = parse_field_reference(field_ref)

            # Remove from prompt_context
            if ns_name not in prompt_context:
                logger.debug(
                    "Drop directive '%s' in action '%s' matched zero fields — "
                    "namespace '%s' not found in context.",
                    field_ref,
                    action_name,
                    ns_name,
                )
            elif not isinstance(prompt_context[ns_name], dict):
                logger.debug(
                    "Drop directive '%s' in action '%s' matched zero fields — "
                    "namespace '%s' is not a dict (got %s).",
                    field_ref,
                    action_name,
                    ns_name,
                    type(prompt_context[ns_name]).__name__,
                )
            elif field_name == "*":
                # Wildcard: clear entire namespace
                if not prompt_context[ns_name]:
                    logger.debug(
                        "Drop directive '%s' in action '%s' matched zero fields — "
                        "namespace '%s' is empty.",
                        field_ref,
                        action_name,
                        ns_name,
                    )
                prompt_context[ns_name].clear()
                if ns_name in passthrough_fields:
                    del passthrough_fields[ns_name]
            else:
                # Literal key, then the dotted path. `parse_field_reference` splits on the
                # first dot only, so a documented nested ref like `upstream.body.text`
                # arrives here as the field part `body.text`: a flat pop alone matched
                # nothing and sent the withheld field to the provider, and traversal alone
                # misses the literal dotted key the framework itself stores. Both, in
                # extract_field_value's order, so observe and drop agree.
                removed = pop_nested_value(prompt_context[ns_name], field_name)
                if ns_name in passthrough_fields:
                    # The same reference must act on both, or a field is withheld from the
                    # prompt and still written to the output. Two shapes live here: an
                    # explicitly passed-through nested ref is stored under its LITERAL
                    # dotted key (line 208), while a wildcard copies the nested dict, so
                    # traversal alone would miss the first and a flat pop the second.
                    pop_nested_value(passthrough_fields[ns_name], field_name)
                    if not passthrough_fields[ns_name]:
                        del passthrough_fields[ns_name]
                if not removed and report_inert_drops:
                    # Above debug on purpose: a drop that removed nothing is a field the
                    # author believes is withheld and is not. An inner wildcard
                    # (`a.*.c`) lands here too -- there is no path to walk, and saying
                    # nothing would imply it worked.
                    logger.warning(
                        "Drop directive '%s' in action '%s' removed nothing — no field "
                        "'%s' in namespace '%s'. The field is NOT withheld from the "
                        "prompt; review context_scope.drop.",
                        field_ref,
                        action_name,
                        field_name,
                        ns_name,
                    )
                    fire_event(
                        ContextFieldSkippedEvent(
                            action_name=action_name,
                            field_ref=field_ref,
                            reason=f"no field '{field_name}' in namespace '{ns_name}'",
                            directive="drop",
                        )
                    )

        except ValueError as e:
            logger.warning(
                "Drop directive failed to parse field reference '%s' in action '%s': %s. "
                "Field will NOT be removed — review context_scope.drop configuration.",
                field_ref,
                action_name,
                e,
            )
            fire_event(
                ContextFieldSkippedEvent(
                    action_name=action_name,
                    field_ref=field_ref,
                    reason=str(e),
                    directive="drop",
                )
            )
            continue

    # Process OBSERVE: Extract to llm_context, KEEP in prompt_context for template rendering
    observe_refs = context_scope.get("observe", [])
    optional: Mapping[str, Any] = context_scope.get("optional") or {}
    # What each optional field the record lacks resolved to, for the prompt to read too.
    defaulted: dict[str, dict[str, Any]] = {}
    # Every missing explicit ref is gathered before the record is refused, so the error
    # names all of them and a record lacking two fields is not fixed one field at a time.
    missing: list[RecordContextError] = []
    for field_ref in observe_refs:
        try:
            ns_name, field_name = parse_field_reference(field_ref)

            if field_name == "*":
                # Wildcard: best-effort — namespace may be empty or absent.
                action_fields = extract_action_fields(prompt_context, ns_name)
                if action_fields:
                    llm_context.setdefault(ns_name, {}).update(action_fields)
            else:
                value = extract_field_value(prompt_context, ns_name, field_name, default=_MISSING)

                if field_ref in optional:
                    if value is _MISSING or value is None:
                        value = plain_copy(optional[field_ref])
                        defaulted.setdefault(ns_name, {})[field_name] = value
                elif value is _MISSING:
                    try:
                        _resolve_missing_field(
                            prompt_context, ns_name, field_ref, action_name, "observe"
                        )
                    except RecordContextError as e:
                        missing.append(e)
                        continue
                    value = None

                llm_context.setdefault(ns_name, {})[field_name] = value

                # DO NOT remove from prompt_context - users need it for {{action.field}} template
                # refs

        except ValueError as e:
            fire_event(
                ContextFieldSkippedEvent(
                    action_name=action_name,
                    field_ref=field_ref,
                    reason=str(e),
                    directive="observe",
                )
            )
            continue
    if missing:
        raise _missing_observe_fields(missing, action_name)

    # Gate prompt_context to scoped fields only.
    # Only fields declared in observe or passthrough (plus framework namespaces)
    # are accessible for Jinja2 template rendering.
    allowed: dict[str, set[str] | str] = {}
    for field_ref in observe_refs + passthrough_refs:
        try:
            ns_name, field_name = parse_field_reference(field_ref)
        except ValueError:
            continue
        if field_name == "*":
            allowed[ns_name] = "*"
        else:
            if ns_name not in allowed:
                allowed[ns_name] = set()
            current = allowed[ns_name]
            if isinstance(current, set):
                current.add(field_name)

    # `{{ i }}`, `{{ idx }}` and a custom version param are the version namespace too,
    # promoted to the top level; gating them like user data left them undefined.
    version = prompt_context.get("version")
    version_names = (
        VersionNamespaceBuilder.promoted_names(version) if isinstance(version, dict) else set()
    )
    filtered: dict = {}
    for ns, data in prompt_context.items():
        if ns in FRAMEWORK_NAMESPACES or ns in version_names:
            filtered[ns] = data
        elif ns in allowed:
            if allowed[ns] == "*" or not isinstance(data, dict):
                filtered[ns] = data
            else:
                filtered[ns] = {k: v for k, v in data.items() if k in allowed[ns]}

    # A prompt reads an optional field as the scope resolved it. A null namespace stays
    # null; a nested path is not written, as a nested field the record has is not kept.
    for ns_name, fields in defaulted.items():
        namespace = filtered.get(ns_name)
        if isinstance(namespace, dict):
            namespace.update({name: value for name, value in fields.items() if "." not in name})
        elif is_null_namespace(namespace):
            filtered[ns_name] = OptionalFieldsNamespace(
                namespace if ns_name in filtered else ABSENT_NAMESPACE, fields
            )

    excluded = set(prompt_context.keys()) - set(filtered.keys())
    if excluded:
        logger.debug(
            "[CONTEXT_GATE] Action '%s': excluded namespaces from prompt_context: %s",
            action_name,
            sorted(excluded),
        )
    prompt_context = filtered

    # Fire event for scope application
    fire_event(
        ContextScopeAppliedEvent(
            action_name=action_name,
            observe_count=len(observe_refs),
            passthrough_count=len(passthrough_refs),
            drop_count=len(drop_refs),
            observe_fields=observe_refs,
            passthrough_fields=passthrough_refs,
            drop_fields=drop_refs,
        )
    )

    return (prompt_context, llm_context, passthrough_fields)


# ── FILE mode helpers ──────────────────────────────────────────────────


def _build_source_index(source_data: list[dict] | None) -> dict[str | None, dict]:
    """Build source_guid -> source record index for cross-record source resolution.

    First row wins a repeated guid, matching the linear scan the RECORD-mode
    resolver uses. The pool is unique per guid within one staged path, but a
    repair concatenates every path, so the two granularities would otherwise
    pick different rows for the same record.
    """
    index: dict[str | None, dict] = {}
    if not source_data:
        return index
    for src in source_data:
        sguid = src.get("source_guid") if isinstance(src, dict) else None
        if sguid:
            index.setdefault(sguid, src)
    return index


def _resolve_source_content(
    source_guid: str | None,
    source_index: dict[str | None, dict],
    source_data: list[dict] | None,
    parent_source_guid: str | None = None,
    action_name: str = "unknown",
) -> dict | None:
    """Resolve source namespace content for a record by identity.

    Own source_guid, then the carried parent_source_guid (a minted row's producer,
    or the ancestor inherited from the input standing in for its namespaces). A miss
    on both against a non-empty pool returns None — substituting another record's
    source would attribute the wrong document. The caller then tries the namespace
    the record carries itself, where the RECORD-mode resolver also ends, and keeps that
    step out of its cache because this one is keyed on identity. Only the row actually
    read is required to carry an envelope.
    """
    matched = source_index.get(source_guid)
    if not matched and parent_source_guid:
        matched = source_index.get(parent_source_guid)
    if not matched and source_data:
        return None
    if matched:
        require_content_envelope(matched, action_name=action_name)
        content = _extract_content_data(matched)
        # First-stage records nest the user payload under content.source; return that so
        # source.<field> resolves to the user field, not {"source": {...}}. Online source
        # records are flat (no "source" key) and pass through unchanged.
        source = content.get("source")
        if isinstance(source, dict):
            return source
        return content
    return {}


def _resolve_observe_refs_for_flat_keys(
    observe_refs: list[str],
    action_name: str = "unknown",
    *,
    emit_diagnostics: bool = True,
) -> tuple[list[tuple[str, str, str]], bool]:
    """Parse observe refs and detect bare-key collisions for FILE mode flat key injection.

    Returns (resolved, qualify_wildcards): (namespace, field_name, output_key)
    triples with output_key namespace-qualified on collision, and whether
    multiple wildcard namespaces exist. ``emit_diagnostics=False`` is for
    per-record callers re-resolving refs the enrichment pass already diagnosed.
    """
    valid_pairs: list[tuple[str, str]] = []

    for ref in observe_refs:
        try:
            ns, field = parse_field_reference(ref)
            valid_pairs.append((ns, field))
        except ValueError as e:
            if emit_diagnostics:
                fire_event(
                    ContextFieldSkippedEvent(
                        action_name=action_name,
                        field_ref=ref,
                        reason=str(e),
                        directive="resolve_observe_refs",
                    )
                )
            continue

    bare_counts = Counter(field for _, field in valid_pairs)
    collisions = {k for k, v in bare_counts.items() if v > 1}

    if collisions and emit_diagnostics:
        qualified = sorted(f"{ns}.{field}" for ns, field in valid_pairs if field in collisions)
        logger.warning(
            "Action '%s': observe refs share bare field name(s) %s across namespaces. "
            "Flat keys are namespace-qualified (%s) — an action reading the bare key "
            "will not find it; read the qualified key instead.",
            action_name,
            sorted(collisions),
            ", ".join(qualified),
        )

    wildcard_ns: set[str] = set()
    resolved: list[tuple[str, str, str]] = []
    for ns, field in valid_pairs:
        if field == "*":
            wildcard_ns.add(ns)
        output_key = f"{ns}.{field}" if field in collisions else field
        resolved.append((ns, field, output_key))

    return resolved, len(wildcard_ns) > 1


def _apply_drops_to_content(
    content: dict, drop_refs: list[str], already_warned: set[str] | None = None
) -> None:
    """Apply drop directives to content dict in-place.

    Skips unparseable refs or missing namespaces. The nested path is traversed for the
    same reason as the RECORD-mode path: `parse_field_reference` splits on the first dot,
    so `upstream.body.text` arrives as the field part `body.text`, and a flat pop matched
    no key and left the field in the prompt. FILE mode must not disagree with RECORD mode
    about what a drop removes.
    """
    for ref in drop_refs:
        try:
            ns, field = parse_field_reference(ref)
        except ValueError:
            continue
        if ns not in content or not isinstance(content[ns], dict):
            continue
        if field == "*":
            content[ns].clear()
        elif not pop_nested_value(content[ns], field) and (
            already_warned is None or ref not in already_warned
        ):
            if already_warned is not None:
                already_warned.add(ref)
            logger.warning(
                "Drop directive '%s' removed nothing — no field '%s' in namespace '%s'. "
                "The field is NOT withheld from the prompt; review context_scope.drop.",
                ref,
                field,
                ns,
            )


def _expand_observed_fields(
    content: dict,
    resolved_observe: list[tuple[str, str, str]],
    qualify_wildcards: bool,
    optional: Mapping[str, Any],
) -> list[tuple[str, str, str, Any, bool]]:
    """(namespace, field, declared key, value, came-from-wildcard) per observed field.

    An optional field is always among them, whatever the record holds of its namespace.
    """
    expanded: list[tuple[str, str, str, Any, bool]] = []
    for ns, field, output_key in resolved_observe:
        ns_data = content.get(ns)
        if f"{ns}.{field}" in optional:
            value = extract_field_value(content, ns, field)
            if value is None:
                value = plain_copy(optional[f"{ns}.{field}"])
            expanded.append((ns, field, output_key, value, False))
            continue
        if not isinstance(ns_data, dict):
            continue
        if field == "*":
            expanded.extend(
                (ns, f, f"{ns}.{f}" if qualify_wildcards else f, v, True)
                for f, v in ns_data.items()
            )
        elif field in ns_data:
            expanded.append((ns, field, output_key, ns_data[field], False))
    return expanded


def plan_flat_observed_keys(
    content: dict,
    resolved_observe: list[tuple[str, str, str]],
    qualify_wildcards: bool,
    *,
    reserved_names: frozenset[str] | set[str] = frozenset(),
    action_name: str = "unknown",
    optional: Mapping[str, Any] | None = None,
    origins: dict[str, tuple[str, str]] | None = None,
) -> tuple[dict[str, Any], set[str]]:
    """Map observed fields to the flat keys FILE mode delivers them under.

    Every rule reads the observe refs, never the data, so a ref gives the same key on
    every record, batch and run. A named ref owns its bare key; a key is qualified when
    it names an observed namespace or is a wildcard field another namespace's named ref
    claims. *reserved_names* is applied, never announced: the payload is a flat dict
    where that name is free. *origins*, when given, gets each key's (namespace, field).
    """
    declared_reserved = {ns for ns, _, _ in resolved_observe} | RUNTIME_BUS_NAMESPACES
    named_field_owners: dict[str, set[str]] = {}
    for ns, field, _ in resolved_observe:
        if field != "*":
            named_field_owners.setdefault(field, set()).add(ns)

    flat: dict[str, Any] = {}
    announced: set[str] = set()
    for ns, field, key, value, from_wildcard in _expand_observed_fields(
        content, resolved_observe, qualify_wildcards, optional or {}
    ):
        qualified = f"{ns}.{field}"
        if key != qualified:
            if (
                key in declared_reserved
                or from_wildcard
                and named_field_owners.get(field, set()) - {ns}
            ):
                key = qualified
                announced.add(key)
            elif key in reserved_names:
                key = qualified
        if key in flat and flat[key] is not value:
            # Only reachable when a field name literally contains a dot and
            # collides with another namespace's qualified key.
            logger.warning(
                "Action '%s': observed field '%s.%s' cannot be delivered — key '%s' is "
                "already taken by another observed field. Rename the field or observe "
                "fewer namespaces.",
                action_name,
                ns,
                field,
                key,
            )
            continue
        flat[key] = value
        if origins is not None:
            origins[key] = (ns, field)

    return flat, announced


def _inject_flat_observed_keys(
    content: dict,
    resolved_observe: list[tuple[str, str, str]],
    qualify_wildcards: bool,
    action_name: str,
    reserved_namespaces: frozenset[str],
    optional: Mapping[str, Any] | None = None,
) -> set[str]:
    """Inject flat observed keys into post-drop content for FILE mode enrichment.

    *reserved_namespaces* is the union of namespace names across the batch (see
    caller): a flat key must never be written over a namespace, and reserving
    only this record's own namespaces would let the same ref qualify on one
    record and stay bare on the next, purely because of which namespace an
    unrelated upstream branch happened to populate for that record.
    """
    flat, announced = plan_flat_observed_keys(
        content,
        resolved_observe,
        qualify_wildcards,
        reserved_names=reserved_namespaces,
        action_name=action_name,
        optional=optional,
    )
    content.update(flat)
    return announced


# ── FILE mode wrapper ──────────────────────────────────────────────────


def _load_record_seed(
    agent_config: dict[str, Any],
    context_scope: dict,
    action_name: str,
    source: dict | None,
) -> dict[str, Any]:
    """The seed the action declares, for one record; files are parsed once per process."""
    from agent_actions.prompt.service import PromptPreparationService

    return PromptPreparationService.load_seed_data(
        agent_config, context_scope, action_name, source=source, shared=True
    )


def _seed_selects_by_source(seed_config: Any) -> bool:
    """Whether any declared seed picks its file by a field of the record's source."""
    return isinstance(seed_config, dict) and any(
        isinstance(entry, dict) and "select_by" in entry for entry in seed_config.values()
    )


def apply_context_scope_for_records(
    records: list[dict],
    context_scope: dict,
    action_name: str = "unknown",
    source_data: list[dict] | None = None,
    *,
    agent_config: dict[str, Any] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Apply context_scope to a list of records (FILE mode).

    Unlike apply_context_scope(), this preserves ALL original namespaces in the
    enriched record: downstream guards need full namespace visibility. A declared
    ``seed`` is loaded from *agent_config*'s seed folders and rides on the enriched
    record as ``_seed``, outside its content, so the payload holds it and a stored row
    does not.

    Returns (enriched_records, skipped_records); skipped entries carry
    ``{"source_guid": ..., "reason": ..., "position": ..., "detail": ...}``. *position* indexes
    *records* — how a caller pairs a second list matched to the input, which
    ``source_guid`` cannot do when it is absent or repeated.
    """
    observe_refs = context_scope.get("observe", [])
    passthrough_refs = context_scope.get("passthrough", [])
    drop_refs = context_scope.get("drop", [])
    # A FILE action has no prompt: the seed reaches it through observe alone, so it is
    # loaded only when an observe ref names it, as a guard loads it only when it reads it.
    seed_config = (
        context_scope.get("seed") if any(ref.startswith("seed.") for ref in observe_refs) else None
    )
    # One report per inert ref for the whole file, not one per record.
    inert_drops_reported: set[str] = set()

    if not observe_refs and not passthrough_refs and not drop_refs:
        return records, []
    if seed_config and agent_config is None:
        raise ValueError(
            f"Action '{action_name}' declares context_scope.seed, which is loaded from the "
            "action's seed folders; pass agent_config"
        )

    # Check if any directive references the source namespace
    has_source_refs = (
        any(ref.startswith("source.") for ref in observe_refs)
        or any(ref.startswith("source.") for ref in passthrough_refs)
        or any(ref.startswith("source.") for ref in drop_refs)
    )
    # Resolving and REQUIRING are different questions. `drop` names a field to withhold,
    # so an unresolvable source means there is nothing to withhold and the record is
    # complete without it; only observe and passthrough need the content to exist. Gating
    # the skip on has_source_refs discarded a record whose action merely declared
    # `drop: [source.secret]` -- a record that carries no source cannot leak one, and
    # RECORD mode proceeds with it.
    # A seed picked by a source field reads the record's source the way an observe of
    # it does: resolved once, below, pooled first and carried last, and a record whose
    # source cannot be resolved is refused as it would be for an observe of it. A seed
    # picked by no field is the same for every record of the file and is loaded once.
    seed_per_record = _seed_selects_by_source(seed_config)
    seed_drop_refs = [ref for ref in drop_refs if ref.startswith("seed.")]
    drop_refs = [ref for ref in drop_refs if not ref.startswith("seed.")]
    resolve_source = has_source_refs or seed_per_record
    needs_source_content = seed_per_record or any(
        ref.startswith("source.") for ref in (*observe_refs, *passthrough_refs)
    )
    config: dict[str, Any] = agent_config if agent_config is not None else {}
    shared_seed: dict[str, Any] = (
        _load_record_seed(config, context_scope, action_name, None)
        if records and seed_config and not seed_per_record
        else {}
    )
    source_index = _build_source_index(source_data) if resolve_source else {}
    resolved_observe, qualify_wildcards = (
        _resolve_observe_refs_for_flat_keys(observe_refs, action_name)
        if observe_refs
        else ([], False)
    )

    source_cache: dict[tuple[str | None, str | None], dict | None] = {}
    # A None content marks a record passed on as it came: see the loop below.
    prepared: list[tuple[dict, dict | None, dict | None]] = []
    skipped: list[dict] = []

    for position, record in enumerate(records):
        # Failed above this action, the record lacks what it observes by design. The
        # cascade filter leaves it unprocessed; refusing it here made it this action's
        # failure, which RECORD mode and the FILE guard never do.
        if record.get("_state") in CASCADE_BLOCKING_VALUES:
            prepared.append((record, None, None))
            continue
        content = get_existing_content(record)
        sguid = record.get("source_guid")
        psguid = record.get("parent_source_guid")

        # Build field_context with source namespace resolved
        field_context = dict(content)
        source_content: dict | None = None
        if resolve_source:
            cache_key = (sguid, psguid)
            if cache_key not in source_cache:
                source_cache[cache_key] = _resolve_source_content(
                    sguid, source_index, source_data, psguid, action_name
                )
            source_content = source_cache[cache_key]
            if source_content is None:
                # The row may still carry the namespace itself — the last resort
                # in the RECORD-mode resolver too. Not cached: that key is an
                # identity, and this answer is the record's own content.
                carried = content.get("source")
                source_content = carried if isinstance(carried, dict) else None
            if source_content is None and not needs_source_content:
                logger.debug(
                    "[%s] Record %s has no resolvable source, but the action only names "
                    "it in `drop` — nothing to withhold, so the record is kept",
                    action_name,
                    sguid,
                )
            elif source_content is None:
                logger.debug(
                    "[%s] Skipping record %s — source_guid matches no record in the "
                    "%d-record source pool and the record carries no source namespace",
                    action_name,
                    sguid,
                    len(source_data or []),
                )
                skipped.append(
                    {
                        "source_guid": sguid,
                        "reason": SOURCE_UNRESOLVED,
                        "position": position,
                        "detail": (
                            f"source_guid matched none of the {len(source_data or [])} pooled "
                            "records, and the record has no usable source namespace of its own"
                        ),
                    }
                )
                continue
            if source_content:
                field_context["source"] = source_content

        seed = shared_seed
        if seed_per_record:
            # Staging has checked every row's selecting value against every selected
            # seed before the run, so a load that still fails here is the action's
            # configuration, not one record's, and stops it.
            # An empty pool resolves to an empty dict, not None: the record's own
            # carried source then selects the file, as it answers an observe of it.
            carried = content.get("source")
            seed = _load_record_seed(
                config,
                context_scope,
                action_name,
                source_content or (carried if isinstance(carried, dict) else None),
            )

        # Validate observe/passthrough/drop refs against the record's namespaces.
        # RecordContextError means a required namespace or field is missing —
        # skip this record rather than enriching it with None values.
        try:
            # report_inert_drops=False: this pass exists to validate and its result is
            # discarded, so _apply_drops_to_content below is the one that reports. Left on,
            # every record logged the same inert drop twice and fired a WARN event per row.
            # A copy: the loader shares one parsed file across the process, and a
            # drop under `seed` is applied in place to what it is handed.
            apply_context_scope(
                field_context,
                context_scope,
                static_data=plain_copy(seed) if seed else None,
                action_name=action_name,
                report_inert_drops=False,
            )
        except RecordContextError as e:
            logger.debug(
                "[%s] Skipping record %s — observe field missing (upstream incomplete): %s",
                action_name,
                sguid,
                e,
            )
            # The reason says a field was missing, never which. The debug line above does
            # reach logs/events.json on a normal run, but a log is not joined to the record:
            # the disposition row is where "why did this row vanish" is queryable (#1140).
            # Built from the error's structured context rather than from str(e), which
            # bounds what can reach a durable column to config-derived names: a sibling
            # RecordContextError in this package appends "Available: {list(data.keys())}",
            # the record's own keys, and a disposition row outlives the run.
            context = getattr(e, "context", None) or {}
            field_refs = context.get("field_refs") or (
                [context["field_ref"]] if context.get("field_ref") else []
            )
            directive = context.get("directive")
            if field_refs and directive:
                noun = "field" if len(field_refs) == 1 else "fields"
                quoted = ", ".join(f"'{ref}'" for ref in field_refs)
                detail = f"context_scope.{directive} {noun} {quoted} not found in this record"
            else:
                detail = "a context_scope field named by this action was not found in this record"
            skipped.append(
                {
                    "source_guid": sguid,
                    "reason": OBSERVE_FIELD_MISSING,
                    "position": position,
                    "detail": detail,
                }
            )
            continue

        # Rebuild enriched record: ALL namespaces preserved, drops applied. Flat
        # keys wait for pass 2 — their names depend on the whole batch.
        enriched_content = plain_copy(content)
        if source_content:
            enriched_content["source"] = plain_copy(source_content)
        _apply_drops_to_content(enriched_content, drop_refs, inert_drops_reported)
        # The seed is dropped from too: it rides beside the content, so a drop under
        # `seed` is applied to the copy the payload reads, never to the loader's value.
        record_seed: dict | None = None
        if seed:
            seeded = {"seed": plain_copy(seed)}
            _apply_drops_to_content(seeded, seed_drop_refs, inert_drops_reported)
            record_seed = seeded["seed"]
        prepared.append((record, enriched_content, record_seed))

    # Namespace presence can differ per record; reserving the batch union rather
    # than each record's own subset keeps a given ref qualified the same way on
    # every record in this call, not just the ones that happen to carry it.
    namespace_union: frozenset[str] = frozenset(
        ns for _, content, _ in prepared if content is not None for ns in content
    ) | ({"seed"} if any(seed for _, _, seed in prepared) else frozenset())

    # The seed rides on the record as `_seed`, never in its content: content is what a
    # tombstone, a quarantine and a snapshot copy, and the seed belongs to the payload
    # alone (`extract_tool_input` reads it from there).
    enriched: list[dict] = []
    qualified_keys: set[str] = set()
    for record, scoped_content, record_seed in prepared:
        if scoped_content is None:
            enriched.append(record)
            continue
        qualified_keys |= _inject_flat_observed_keys(
            scoped_content,
            resolved_observe,
            qualify_wildcards,
            action_name,
            namespace_union,
            context_scope.get("optional"),
        )
        enriched.append(
            {
                **record,
                "content": scoped_content,
                **({"_seed": record_seed} if record_seed else {}),
            }
        )

    if qualified_keys:
        logger.warning(
            "Action '%s': observed field names collide; these are delivered "
            "namespace-qualified (%s). Read them by the qualified key.",
            action_name,
            ", ".join(sorted(qualified_keys)),
        )

    # No summary line for the refusals: each is the record's failure, which the
    # collector reports and stores, or a guard skip, which the guard reports.
    return enriched, skipped
