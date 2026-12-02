"""FILE-granularity processing helpers.

Shared utilities for FILE-mode strategies: source mapping, input extraction,
record building, output reconciliation, guard pre-filtering.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any, cast

from agent_actions.record.tracking import TrackedItem, is_input_position

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parent_index(
    output_index: int,
    structured_data: list[dict],
    source_mapping: dict[int, int | list[int] | None] | None,
    original_data: list[dict],
) -> int | None:
    """The input row an output inherits from, or None if it has no single parent."""
    source_idx: int | list[int] | None = None
    if source_mapping is not None:
        if output_index in source_mapping:
            source_idx = source_mapping[output_index]
        elif not source_mapping and len(structured_data) == len(original_data):
            # Empty mapping + matching cardinality: 1:1 passthrough by a tool
            # that didn't preserve node_id.
            source_idx = output_index

    if isinstance(source_idx, list):
        source_idx = source_idx[0] if source_idx else None  # Many-to-one: first parent

    if original_data and is_input_position(source_idx, len(original_data)):
        return source_idx
    return None


def _consumed_guids(
    output_index: int,
    structured_data: list[dict],
    source_mapping: dict[int, int | list[int] | None] | None,
    original_data: list[dict],
) -> list[str]:
    """Identities of every input an output consumed, in mapping order.

    Read off the mapping rather than off the guid the row is replacing: that guid may
    itself have been minted by this action a step earlier, and would name no input.
    """
    if source_mapping is not None and source_mapping.get(output_index, False) is None:
        # Mapped to no input: the row is the tool's own invention. Resolving it to one
        # anyway would hand that input's carry a row it never produced; its namespaces
        # come from what every input shares (_shared_by_every_input), not from one.
        return []

    source_idx: int | list[int] | None = None
    if source_mapping is not None:
        if output_index in source_mapping:
            source_idx = source_mapping[output_index]
        elif not source_mapping and len(structured_data) == len(original_data):
            source_idx = output_index

    indices: Sequence[int | None] = source_idx if isinstance(source_idx, list) else (source_idx,)
    guids: list[str] = []
    for idx in indices:
        if isinstance(idx, int) and 0 <= idx < len(original_data):
            guid = original_data[idx].get("source_guid")
            if guid and guid not in guids:
                guids.append(guid)
    return guids


def _gathered_sources(
    source_mapping: dict[int, int | list[int] | None] | None,
    original_data: list[dict],
) -> dict[int, str]:
    """Outputs that gather a whole split back into one row, and the source each is of.

    An output is its source's row when it names, as several inputs, exactly the records
    of the file split from that source (their ``parent_source_guid``), no other output
    names any of them, and the file holds no record under the source's own identity.
    """
    named: dict[int, set[int]] = {}
    for output, src in (source_mapping or {}).items():
        indices: Sequence[int | None] = src if isinstance(src, list) else (src,)
        named[output] = {idx for idx in indices if is_input_position(idx, len(original_data))}

    claims = Counter(idx for positions in named.values() for idx in positions)
    held = {record.get("source_guid") for record in original_data}
    split_from: dict[str, set[int]] = {}
    for idx, record in enumerate(original_data):
        source = record.get("parent_source_guid")
        if source and source != record.get("source_guid"):
            split_from.setdefault(source, set()).add(idx)

    gathered: dict[int, str] = {}
    for output, positions in named.items():
        if not isinstance((source_mapping or {}).get(output), list) or len(positions) < 2:
            continue
        sources = {original_data[idx].get("parent_source_guid") for idx in positions}
        if len(sources) != 1:
            continue
        (source,) = sources
        if not source or source in held or split_from.get(source) != positions:
            continue
        if any(claims[idx] > 1 for idx in positions):
            continue
        gathered[output] = source
    return gathered


def _reattach_source_guid(
    structured_data: list[dict],
    source_mapping: dict[int, int | list[int] | None] | None,
    original_data: list[dict],
    version_base_name: str,
    action_name: str | None = None,
) -> None:
    """Give every output item a source_guid: inherit the parent's, else born at the producer.

    Mutates structured_data in place; an explicit tool value wins. A parent's only
    child inherits; every other row is born here, since one guid shared between
    distinct entities is one row to every store keyed by identity. Born rows are
    stored whole and take a correlation id derived from the one they inherited —
    distinct per row, equal across version branches.

    ``parent_source_guid`` is left as carried: it names the first ancestor, not the producer.
    A row mapped to no input is marked ``aggregated_by`` the action, a record of no source.
    A row naming several inputs lists each but its parent in ``folded_sources``, unless it
    gathers a whole split back into its source's record.
    """
    from agent_actions.utils.id_generation import IDGenerator

    inheriting = [i for i, item in enumerate(structured_data) if not item.get("source_guid")]
    parents = {
        i: _parent_index(i, structured_data, source_mapping, original_data) for i in inheriting
    }
    claimed: Counter[int] = Counter(idx for idx in parents.values() if idx is not None)
    gathered = _gathered_sources(source_mapping, original_data)
    inputs_by_guid = {r["source_guid"]: r for r in original_data if r.get("source_guid")}

    for i in inheriting:
        item = structured_data[i]
        if source_mapping is not None and source_mapping.get(i, False) is None:
            item["aggregated_by"] = action_name or version_base_name
        # Which inputs this row consumed, minus the one its own guid will carry. A
        # later run resolves those inputs from here; parent_source_guid cannot serve,
        # being the pool ancestor once an input was itself expanded.
        consumed = _consumed_guids(i, structured_data, source_mapping, original_data)

        if i in gathered:
            # The split undone: the row is its source's, as an unsplit record would be,
            # so a fan-in pairs it with other branches' records of that source. Its
            # identity is no input's, so it lists them all and is stored whole.
            item["source_guid"] = gathered[i]
            item.pop("parent_source_guid", None)
            _record_producers(item, consumed)
            item["_delta_mode"] = "full"
            continue
        source_idx = parents[i]
        parent = original_data[source_idx] if source_idx is not None else None
        parent_guid = parent.get("source_guid") if parent else None
        _record_folded(item, consumed, parent, inputs_by_guid, action_name or version_base_name)

        if parent is not None and parent_guid and claimed[cast(int, source_idx)] == 1:
            if parent.get("parent_source_guid") and not item.get("parent_source_guid"):
                item["parent_source_guid"] = parent["parent_source_guid"]
            item["source_guid"] = parent_guid
            _record_producers(item, consumed)
            continue

        # Hand on the parent's pool-resolvable identity, not the intermediate one:
        # a parent that is itself an expansion child has a minted guid matching
        # nothing in the source pool.
        if parent is not None:
            inherited = parent.get("parent_source_guid") or parent_guid
            if inherited and not item.get("parent_source_guid"):
                item["parent_source_guid"] = inherited
        item["source_guid"] = IDGenerator.generate_source_guid()
        _record_producers(item, consumed)
        # A minted guid joins nothing upstream, so the row has to carry its whole
        # content rather than be stored as a delta against it.
        item["_delta_mode"] = "full"
        # Distinct per row, derived so branches still correlate, appended so a
        # chained aggregation grows a segment. Base name rather than action name:
        # it separates siblings whose row indices would otherwise pair them.
        inherited_correlation = item.get("version_correlation_id")
        if inherited_correlation:
            item["version_correlation_id"] = f"{inherited_correlation}#{version_base_name}#{i}"


def _record_folded(
    item: dict[str, Any],
    consumed: list[str],
    parent: dict[str, Any] | None,
    inputs_by_guid: dict[str, dict[str, Any]],
    action: str,
) -> None:
    """Note on the row each consumed input other than its parent, folded into it here.

    Such an input has no row of its own below this action. What its inputs had folded
    in already is kept, so a fold of a fold still names the first record.
    """
    folded: dict[str, str] = {}
    for record in (parent, *(inputs_by_guid.get(guid) for guid in consumed)):
        earlier = record.get("folded_sources") if record else None
        if isinstance(earlier, dict):
            folded.update(earlier)
    parent_guid = parent.get("source_guid") if parent else None
    folded.update({guid: action for guid in consumed if guid != parent_guid})
    if folded:
        item["folded_sources"] = folded
    else:
        item.pop("folded_sources", None)


def _record_producers(item: dict[str, Any], consumed: list[str]) -> None:
    """Note the consumed inputs the row's own identity does not already account for."""
    producers = [guid for guid in consumed if guid != item.get("source_guid")]
    if producers:
        item["producer_source_guids"] = producers


def _resolve_input_record(input_idx: int, original_data: list[dict]) -> dict[str, Any] | None:
    """The input record a row names, for namespace carry-forward.

    A row naming no input (``source_index: None``) is resolved by the caller to what
    every input shares. Raises ``IndexError`` when *input_idx* names no input position.
    """
    if not original_data:
        return None
    if not is_input_position(input_idx, len(original_data)):
        raise IndexError(
            f"source_index {input_idx!r} does not name one of the {len(original_data)} "
            "input records"
        )
    return original_data[input_idx]


def _canonical(value: Any) -> str:
    """One text per value, so equality is by content and never by a type's own `==`."""
    return json.dumps(value, sort_keys=True, default=str)


def _shared_by_every_input(original_data: list[dict]) -> dict[str, Any]:
    """The stand-in input for a roll-up row: each upstream field equal on every input.

    A namespace keeps only the fields whose value is the same on every input of the
    file, compared by content, and is left out when none is, so a reader below gets no
    one input's value presented as the roll-up's. Computed over every input, never from
    the first; a file of one input shares everything that input holds. The envelope's
    persistent fields come from the first input, as they do for any row, except its
    state history: the row is not that input's.
    """
    from agent_actions.record.envelope import RECORD_LIFECYCLE_FIELDS, RECORD_TRACKING_FIELDS
    from agent_actions.utils.content import get_existing_content

    contents = [get_existing_content(record) for record in original_data]
    shared: dict[str, Any] = {}
    for ns, fields in contents[0].items():
        if not isinstance(fields, dict):
            continue
        others = [content.get(ns) for content in contents[1:]]
        dicts = [other for other in others if isinstance(other, dict)]
        if len(dicts) != len(others):
            continue
        same = {
            name: value
            for name, value in fields.items()
            if all(
                name in other and _canonical(other[name]) == _canonical(value) for other in dicts
            )
        }
        if same:
            shared[ns] = same
    record: dict[str, Any] = {"content": shared}
    carried = (RECORD_TRACKING_FIELDS | RECORD_LIFECYCLE_FIELDS) - {"_state_history"}
    for field in sorted(carried):
        if field in original_data[0]:
            record[field] = original_data[0][field]
    return record


def extract_tool_input(record: dict, context_scope: Mapping[str, Any]) -> dict:
    """Extract observed business fields from an enriched record for tool input.

    Reads post-drop enriched content and plans keys through the same function
    enrichment uses, so the payload and the record agree. Names come from the
    observe refs alone, so they do not vary with the data. Flattens all content
    namespaces only when no ``observe`` key is declared — an explicit
    ``observe: []`` gates every business field, matching the prompt path.
    """
    return tool_input_with_origins(record, context_scope)[0]


def tool_input_with_origins(
    record: dict, context_scope: Mapping[str, Any]
) -> tuple[dict, dict[str, tuple[str, str]]]:
    """``extract_tool_input`` and the (namespace, field) each of its keys comes from."""
    from agent_actions.prompt.context.scope_application import (
        _resolve_observe_refs_for_flat_keys,
        plan_flat_observed_keys,
    )

    origins: dict[str, tuple[str, str]] = {}
    content = record.get("content")
    if not isinstance(content, dict):
        return {}, origins
    seed = record.get("_seed")
    if isinstance(seed, dict):
        # The declared seed rides beside the content and is observed as `seed.*`.
        content = {**content, "seed": seed}

    if "observe" not in context_scope:
        # No observe directive at all — flatten every content namespace.
        # An explicit `observe: []` is a declared gate, not an absent key, and
        # falls through to the planning path below (which yields {}).
        business: dict = {}
        for ns, ns_data in content.items():
            if isinstance(ns_data, dict):
                business.update(ns_data)
                origins.update((field, (ns, field)) for field in ns_data)
        return business, origins

    # Drops and collision diagnostics were already handled by
    # apply_context_scope_for_records().
    resolved, qualify_wildcards = _resolve_observe_refs_for_flat_keys(
        context_scope["observe"], emit_diagnostics=False
    )
    flat, _ = plan_flat_observed_keys(
        content,
        resolved,
        qualify_wildcards,
        optional=context_scope.get("optional"),
        origins=origins,
    )
    return flat, origins


def seed_payload(record: dict, context_scope: Mapping[str, Any]) -> dict[str, Any]:
    """The payload entries *record*'s seed supplies, planned as the payload is.

    A tool that returns the items it was handed writes them back under its namespace;
    these entries are what it got from the seed, which reaches the payload and nothing
    stored. Values are the payload's own objects, so a value the tool replaced under
    the same key is told apart from the seed's.
    """
    from agent_actions.prompt.context.scope_application import (
        _resolve_observe_refs_for_flat_keys,
        plan_flat_observed_keys,
    )

    seed = record.get("_seed")
    if not isinstance(seed, dict):
        return {}
    if "observe" not in context_scope:
        return dict(seed)
    resolved, qualify_wildcards = _resolve_observe_refs_for_flat_keys(
        context_scope["observe"], emit_diagnostics=False
    )
    flat, _ = plan_flat_observed_keys({"seed": seed}, resolved, qualify_wildcards)
    return flat


def _build_record(
    action_name: str,
    data_fields: dict,
    matched: dict[str, Any] | None,
    version_merge: bool,
) -> dict[str, Any]:
    """Build a single output record, either namespaced or version-merge spread."""
    if version_merge:
        from agent_actions.utils.content import get_existing_content, merge_version_content

        existing = get_existing_content(matched) if matched else {}
        record: dict[str, Any] = {
            "content": merge_version_content(existing, data_fields, action_name)
        }
    else:
        from agent_actions.record.envelope import RecordEnvelope

        record = RecordEnvelope.build(action_name, data_fields, matched)
    record.pop("source_guid", None)
    return record


def reconcile_outputs(
    raw_response: Any,
    action_name: str,
    original_data: list[dict],
    version_merge: bool = False,
    version_base_name: str | None = None,
    seed_payloads: Sequence[Mapping[str, Any]] = (),
) -> tuple[list[dict[str, Any]], dict[int, int | list[int] | None]]:
    """Core reconciliation of tool output to input records.

    Dispatches on response type (``FileUDFResult`` vs ``TrackedItem`` list),
    builds records, and reattaches ``source_guid``. A minted row derives its
    correlation id from ``version_base_name``; only a versioned action carries
    one, and for any other its own name is already the base. *seed_payloads*, one
    per input, are the payload entries the seed supplied: a returned item is stored
    without an entry it still holds as handed, and with a value the tool put under
    that key; a row the tool built itself (``FileUDFResult``) holds what it put in it.

    Returns ``(structured_data, source_mapping)``.
    """
    from agent_actions.utils.udf_management.registry import FileUDFResult

    source_mapping: dict[int, int | list[int] | None] = {}
    structured_data: list[dict[str, Any]] = []
    # The inputs do not change between rows, so what they share is computed once per
    # call however many rows name no input.
    stand_in: dict[str, Any] | None = None

    def input_for(idx: int | None) -> dict[str, Any] | None:
        nonlocal stand_in
        if idx is None:
            if not original_data:
                return None
            if stand_in is None:
                stand_in = _shared_by_every_input(original_data)
            return stand_in
        return _resolve_input_record(idx, original_data)

    if isinstance(raw_response, FileUDFResult):
        for i, out in enumerate(raw_response.outputs):
            src_idx = out["source_index"]
            if src_idx is None:
                input_idx = None
            elif isinstance(src_idx, list):
                input_idx = src_idx[0]
            else:
                input_idx = src_idx
            source_mapping[i] = src_idx

            matched = input_for(input_idx)
            structured_data.append(_build_record(action_name, out["data"], matched, version_merge))

    elif isinstance(raw_response, list):
        for i, item in enumerate(raw_response):
            if isinstance(item, TrackedItem):
                source_mapping[i] = item._source_index
                matched = input_for(item._source_index)
                at = item._source_index
                from_seed = (
                    seed_payloads[at] if isinstance(at, int) and at < len(seed_payloads) else {}
                )
                fields = {
                    k: v for k, v in item.items() if not (k in from_seed and v is from_seed[k])
                }
                structured_data.append(_build_record(action_name, fields, matched, version_merge))
            elif isinstance(item, dict):
                raise ValueError(
                    f"FILE tool '{action_name}' returned plain dict at "
                    f"output[{i}]. Tool created a new dict instead of returning "
                    f"an input item. For merge/expand, use FileUDFResult with "
                    f"source_index."
                )
            else:
                raise ValueError(
                    f"FILE tool '{action_name}' output[{i}] is "
                    f"{type(item).__name__}, expected TrackedItem. "
                    f"For N→M transforms, use FileUDFResult."
                )
    else:
        raise ValueError(
            f"FILE tool '{action_name}' must return list or FileUDFResult, "
            f"got {type(raw_response).__name__}"
        )

    _reattach_source_guid(
        structured_data,
        source_mapping,
        original_data,
        version_base_name or action_name,
        action_name,
    )
    return structured_data, source_mapping


# ---------------------------------------------------------------------------
# Public API — standalone helpers for testing / simulation
# ---------------------------------------------------------------------------


def framework_prepare_input(
    records: list[dict],
    observe_refs: list[str] | None = None,
) -> list[TrackedItem]:
    """Strip framework fields and wrap in TrackedItem for tool input."""
    # None = no directive; [] = a declared gate. Collapsing them here would
    # reintroduce the truthiness bug this helper delegates past.
    context_scope: dict[str, Any] = {} if observe_refs is None else {"observe": observe_refs}
    return [
        TrackedItem(extract_tool_input(record, context_scope), source_index=i)
        for i, record in enumerate(records)
    ]


def framework_reconcile(
    raw_response: Any,
    action_name: str,
    original_data: list[dict],
) -> list[dict[str, Any]]:
    """Reconcile tool output to input records via provenance.

    Standalone wrapper over ``reconcile_outputs`` for design tests and
    simulations.
    """
    data, _ = reconcile_outputs(raw_response, action_name, original_data)
    return data


# ---------------------------------------------------------------------------
# Pipeline integration
# ---------------------------------------------------------------------------


def is_empty_response(raw_response: Any) -> bool:
    """Check if tool returned an empty response."""
    from agent_actions.utils.udf_management.registry import FileUDFResult

    if isinstance(raw_response, FileUDFResult):
        return not raw_response.outputs
    if isinstance(raw_response, list):
        return not raw_response
    return False


def prefilter_by_guard(
    data: list[dict],
    agent_config: dict[str, Any],
    agent_name: str,
    original_data: list[dict] | None = None,
    *,
    agent_indices: dict[str, int] | None = None,
    source_data: list[dict[str, Any]] | None = None,
    is_first_stage: bool = False,
    version_context: dict[str, Any] | None = None,
    workflow_metadata: dict[str, Any] | None = None,
    dependency_configs: dict[str, Any] | None = None,
) -> tuple[list[dict], list[dict], list[dict], list[dict], list[tuple[dict, Exception]]]:
    """Evaluate the guard per record, as ``(passing, skipped, original_passing, filtered,
    failed)``.

    A ``filter`` record appears in none of the first three; ``skipped`` keeps its
    original content for the caller to merge back. An action above that failed or
    cascade-skipped the record is passed on unjudged, for the cascade filter to
    quarantine. A record the guard could not be evaluated for, unless the error is
    fatal to the action, appears in *failed* as ``(record, error)`` instead of
    stopping the pass. *original_data*, the pre-scope records the guard reads,
    defaults to *data*.
    """
    originals = original_data if original_data is not None else data

    if original_data is not None and len(original_data) != len(data):
        raise RuntimeError(
            f"prefilter_by_guard received {len(original_data)} original_data for "
            f"{len(data)} input records — length mismatch"
        )

    guard_config = agent_config.get("guard")
    conditional_clause = agent_config.get("conditional_clause")
    conditional_clause_passthrough_on_error = agent_config.get(
        "conditional_clause_passthrough_on_error", True
    )
    if not guard_config and not conditional_clause:
        return data, [], originals, [], []

    from agent_actions.errors import GuardNotAppliedError, is_action_fatal, mark_action_fatal
    from agent_actions.guards import GuardBehavior
    from agent_actions.input.preprocessing.filtering.evaluator import (
        get_guard_evaluator,
    )
    from agent_actions.processing.guard_context import build_guard_context
    from agent_actions.record.elsewhere import sends_elsewhere
    from agent_actions.record.state import CASCADE_BLOCKING_VALUES
    from agent_actions.utils.content import get_existing_content

    evaluator = get_guard_evaluator()
    # The config expander normalizes user-facing "on_false" into "behavior"
    # conditional_clause (legacy UDF) always uses SKIP behavior; guard_config
    # may override via its "behavior" key.
    if guard_config:
        behavior = GuardBehavior(guard_config.get("behavior", "filter"))
    else:
        behavior = GuardBehavior.SKIP

    passing: list[dict] = []
    skipped: list[dict] = []
    original_passing: list[dict] = []
    filtered: list[dict] = []
    failed: list[tuple[dict, Exception]] = []
    blocked = 0
    for idx, item in enumerate(data):
        # The guard reads the record as stored. *data* is the scope pass's prompt-shaped
        # view -- drops applied, observed fields flattened -- and gating on that answered
        # the same clause differently per granularity.
        stored_record = originals[idx]
        # Read off *item*, as the cascade filter reads it. Judged, a clause on the fields
        # the failed action left null turned the record away as if it were live: a skip
        # blocks nothing below, and a filter removes it with nothing saying it failed.
        if isinstance(item, dict) and item.get("_state") in CASCADE_BLOCKING_VALUES:
            passing.append(item)
            original_passing.append(stored_record)
            blocked += 1
            continue
        eval_item = get_existing_content(stored_record)

        context = build_guard_context(
            stored_record,
            agent_name=agent_name,
            agent_config=agent_config,
            agent_indices=agent_indices,
            source_data=source_data,
            is_first_stage=is_first_stage,
            version_context=version_context,
            workflow_metadata=workflow_metadata,
            dependency_configs=dependency_configs,
        )

        try:
            result = evaluator.evaluate(
                item=eval_item,
                guard_config=guard_config,
                context=context,
                conditional_clause=conditional_clause,
                conditional_clause_passthrough_on_error=conditional_clause_passthrough_on_error,
                record_id=stored_record.get("source_guid"),
            )
        except GuardNotAppliedError as e:
            # The evaluator is handed the record's content; the envelope naming it is here.
            # Still fatal to the action: this pass has no way to fail one record.
            source_guid = stored_record.get("source_guid")
            raise mark_action_fatal(
                GuardNotAppliedError(
                    f"{e} Record {idx + 1} of {len(data)}, source_guid {source_guid}.",
                    context={**e.context, "source_guid": source_guid, "record_index": idx},
                    cause=e,
                )
            ) from e
        except Exception as e:
            if is_action_fatal(e):
                raise
            # Not judged by a guard that could not be run for this record alone
            # (e.g. an unregistered UDF name): fails this record, not the action.
            failed.append((originals[idx], e))
            continue

        if result.should_execute:
            passing.append(item)
            original_passing.append(originals[idx])
        elif behavior == GuardBehavior.SKIP:
            # Use pre-observe original so skipped tombstones keep namespaced content.
            skipped.append(originals[idx])
        else:
            # behavior == GuardBehavior.FILTER: use original for source_guid access.
            filtered.append(originals[idx])

    sent = len(filtered) if sends_elsewhere(agent_config) else 0
    logger.info(
        "Guard pre-filter for '%s': %d passed, %d skipped, %d filtered, %d failed, "
        "%d left unjudged for the cascade filter, of %d total%s",
        agent_name,
        len(passing) - blocked,
        len(skipped),
        len(filtered) - sent,
        len(failed),
        blocked,
        len(data),
        f"; {sent} sent elsewhere" if sent else "",
    )
    for record, error in failed:
        logger.warning(
            "Guard evaluation failed for '%s' (source_guid %s), failing the record: %s",
            agent_name,
            record.get("source_guid") if isinstance(record, dict) else None,
            error,
        )

    return passing, skipped, original_passing, filtered, failed
