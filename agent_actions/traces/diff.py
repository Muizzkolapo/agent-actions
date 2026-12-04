"""Pair the traces of two runs of one action and say what changed in each pair."""

from __future__ import annotations

import difflib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

CHANGED = "changed"
UNCHANGED = "unchanged"
ONLY_A = "only_a"
ONLY_B = "only_b"

NO_ANSWER = "(no answer)"
TRUNCATED = "(truncated)"
_CONTEXT_LINES = 3
# A string value this long, or on several lines, gets a line diff in place of old -> new.
_LONG_VALUE = 80


@dataclass(frozen=True)
class FieldChange:
    """One field of a JSON answer: added, removed, or changed from ``old`` to ``new``."""

    path: str
    kind: str
    old: Any = None
    new: Any = None
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pair:
    """One record in both runs, or in one of them only."""

    source: str
    status: str
    a: dict[str, Any] | None = None
    b: dict[str, Any] | None = None
    by_position: bool = False
    prompt: tuple[str, ...] = ()
    context: tuple[str, ...] = ()
    answer: tuple[str, ...] = ()
    fields: tuple[FieldChange, ...] = ()

    @property
    def prompt_changed(self) -> bool:
        return bool(self.prompt)

    @property
    def answer_changed(self) -> bool:
        return bool(self.answer or self.fields)

    @property
    def context_changed(self) -> bool:
        return bool(self.context)

    @property
    def model_changed(self) -> bool:
        return self.a is not None and self.b is not None and model(self.a) != model(self.b)


@dataclass(frozen=True)
class Summary:
    pairs: int
    prompt_changed: int
    answer_changed: int
    model_changed: int
    unchanged: int
    only_a: int
    only_b: int
    models_a: tuple[str, ...] = field(default=())
    models_b: tuple[str, ...] = field(default=())


def model(trace: dict[str, Any]) -> str:
    return f"{trace.get('model_vendor') or '-'} {trace.get('model_name') or '-'}"


def last_attempts(traces: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last attempt of each record, in the order the records first appear.

    The last attempt holds the answer that was sent on.
    """
    newest: dict[str, dict[str, Any]] = {}
    for trace in traces:
        # A row kept as history is renamed <record_id>~<run_id>; it is the same record.
        record = str(trace.get("record_id")).split("~", 1)[0]
        held = newest.get(record)
        if held is None or (trace.get("attempt") or 0) >= (held.get("attempt") or 0):
            newest[record] = trace
    return list(newest.values())


def compare(
    a: Iterable[dict[str, Any]], b: Iterable[dict[str, Any]], *, context: bool = False
) -> list[Pair]:
    """The pairs of two runs' traces of one action, A's order first.

    Records pair by ``source_guid``. Several records of one ``source_guid`` in a run (an
    expansion) pair by their order in the run, marked ``by_position``. A record in one
    run only is ``only_a`` or ``only_b``.
    """
    groups_a = _groups(last_attempts(a))
    groups_b = _groups(last_attempts(b))
    pairs: list[Pair] = []
    for key in [*groups_a, *(k for k in groups_b if k not in groups_a)]:
        left, right = groups_a.get(key, []), groups_b.get(key, [])
        by_position = max(len(left), len(right)) > 1
        for index in range(max(len(left), len(right))):
            one = left[index] if index < len(left) else None
            two = right[index] if index < len(right) else None
            pairs.append(_pair(key, one, two, by_position=by_position, context=context))
    return pairs


def summarize(pairs: list[Pair]) -> Summary:
    both = [pair for pair in pairs if pair.a is not None and pair.b is not None]
    return Summary(
        pairs=len(both),
        prompt_changed=sum(pair.prompt_changed for pair in both),
        answer_changed=sum(pair.answer_changed for pair in both),
        model_changed=sum(pair.model_changed for pair in both),
        unchanged=sum(pair.status == UNCHANGED for pair in both),
        only_a=sum(pair.status == ONLY_A for pair in pairs),
        only_b=sum(pair.status == ONLY_B for pair in pairs),
        models_a=tuple(sorted({model(pair.a) for pair in pairs if pair.a is not None})),
        models_b=tuple(sorted({model(pair.b) for pair in pairs if pair.b is not None})),
    )


def _groups(traces: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for trace in traces:
        key = str(trace.get("source_guid") or trace.get("record_id"))
        groups.setdefault(key, []).append(trace)
    return groups


def _pair(
    key: str,
    a: dict[str, Any] | None,
    b: dict[str, Any] | None,
    *,
    by_position: bool,
    context: bool,
) -> Pair:
    if a is None or b is None:
        return Pair(key, ONLY_B if a is None else ONLY_A, a, b, by_position)
    prompt = _lines(a.get("compiled_prompt"), b.get("compiled_prompt"), "prompt")
    context_lines = (
        _lines(a.get("llm_context"), b.get("llm_context"), "context") if context else ()
    )
    answer, fields = _answer(a.get("response_text"), b.get("response_text"))
    changed = prompt or context_lines or answer or fields or model(a) != model(b)
    return Pair(
        key,
        CHANGED if changed else UNCHANGED,
        a,
        b,
        by_position,
        prompt,
        context_lines,
        answer,
        fields,
    )


def _lines(old: str | None, new: str | None, name: str) -> tuple[str, ...]:
    if old == new:
        return ()
    return tuple(
        difflib.unified_diff(
            _text(old).splitlines(),
            _text(new).splitlines(),
            fromfile=f"a/{name}",
            tofile=f"b/{name}",
            n=_CONTEXT_LINES,
            lineterm="",
        )
    )


def _decoded(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def _truncated(value: Any) -> bool:
    return isinstance(value, dict) and value.get("__truncated__") is True


def _text(text: str | None) -> str:
    """A stored field as lines to diff: decoded JSON is written one item a line."""
    if text is None:
        return NO_ANSWER
    value = _decoded(text)
    if _truncated(value):
        return TRUNCATED
    if isinstance(value, str):
        return value
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)


def _answer(old: str | None, new: str | None) -> tuple[tuple[str, ...], tuple[FieldChange, ...]]:
    if old == new:
        return (), ()
    left, right = _decoded(old), _decoded(new)
    if isinstance(left, dict) and isinstance(right, dict):
        if not (_truncated(left) or _truncated(right)):
            return (), tuple(_field_changes(left, right, ""))
    return _lines(old, new, "answer"), ()


def _field_changes(old: dict[str, Any], new: dict[str, Any], prefix: str) -> list[FieldChange]:
    changes: list[FieldChange] = []
    for key in [*old, *(k for k in new if k not in old)]:
        path = f"{prefix}{key}"
        if key not in new:
            changes.append(FieldChange(path, "removed", old=old[key]))
        elif key not in old:
            changes.append(FieldChange(path, "added", new=new[key]))
        elif old[key] != new[key]:
            before, after = old[key], new[key]
            if isinstance(before, dict) and isinstance(after, dict):
                changes.extend(_field_changes(before, after, f"{path}."))
            elif isinstance(before, str) and isinstance(after, str) and _long(before, after):
                lines = difflib.unified_diff(
                    before.splitlines(), after.splitlines(), n=_CONTEXT_LINES, lineterm=""
                )
                # The first two lines are the header; a content line can start with --- too.
                body = tuple(lines)[2:]
                changes.append(FieldChange(path, "changed", before, after, body))
            else:
                changes.append(FieldChange(path, "changed", before, after))
    return changes


def _long(*values: str) -> bool:
    return any(len(value) > _LONG_VALUE or "\n" in value for value in values)
