"""What a read of prompt traces selects: the filters of ``agac traces`` as plain data."""

from __future__ import annotations

import json
import shlex
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

ALL_RUNS = "all"
# The traces of the answers that stand, and of the records still open.
CURRENT_RUN = "current"
# In a diff: the run before the newest run of the action.
PREVIOUS_RUN = "previous"
# Words --run and --diff read as themselves, so no run can be labelled with one.
RESERVED_RUN_NAMES = (CURRENT_RUN, ALL_RUNS, PREVIOUS_RUN)

# Where --grep looks: the option word, then the trace field it names.
GREP_FIELDS: dict[str, str] = {
    "prompt": "compiled_prompt",
    "context": "llm_context",
    "response": "response_text",
}

UNANSWERED = "unanswered"
EMPTY = "empty"
ANSWERED = "answered"


def _strings(value: Any) -> Iterator[str]:
    """Every scalar inside a decoded JSON value, as text; keys are left out."""
    if isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield value if isinstance(value, str) else json.dumps(value)


def _decoded(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def as_written(identifier: str) -> str:
    """An action name or record id as ``write_prompt_trace`` stores it."""
    return identifier.strip().replace("\\", "/")


def searchable_text(text: str | None) -> str:
    """The words a reader sees in a stored field: JSON is decoded, its keys dropped."""
    if not text:
        return ""
    value = _decoded(text)
    return value if isinstance(value, str) else "\n".join(_strings(value))


def answer_state(trace: dict[str, Any]) -> str:
    """``unanswered`` (no response recorded), ``empty`` (a response with no words) or
    ``answered``. Writers store the response as JSON, so ``[]`` and ``[{}]`` are empty."""
    text = trace.get("response_text")
    if text is None:
        return UNANSWERED
    return EMPTY if not searchable_text(text).strip() else ANSWERED


@dataclass(frozen=True)
class TraceQuery:
    """The traces to read. ``None`` means "any"; every given filter must hold.

    ``run`` is ``current``, ``all`` or one run id (or a suffix that names one run).
    ``answer`` is ``None``, ``empty`` or ``unanswered``.
    """

    action: str | None = None
    record: str | None = None
    vendor: str | None = None
    model: str | None = None
    run_mode: str | None = None
    run: str = CURRENT_RUN
    min_length: int | None = None
    max_length: int | None = None
    min_prompt_length: int | None = None
    max_prompt_length: int | None = None
    grep: str | None = None
    grep_in: tuple[str, ...] = field(default=tuple(GREP_FIELDS))
    answer: str | None = None

    def problems(self) -> list[str]:
        """What makes this query contradict itself; empty when it can run."""
        found = []
        for option, text in (
            ("-A/--action", self.action),
            ("--record", self.record),
            ("--vendor", self.vendor),
            ("--model", self.model),
            ("--grep", self.grep),
        ):
            if text is not None and not text.strip():
                found.append(f"{option} needs a value")
        if not self.run.strip():
            found.append("--run needs a run id, 'current' or 'all'")
        for low, high, name in (
            (self.min_length, self.max_length, "length"),
            (self.min_prompt_length, self.max_prompt_length, "prompt-length"),
        ):
            for value, side in ((low, "min"), (high, "max")):
                if value is not None and value < 0:
                    found.append(f"--{side}-{name} must be 0 or more, got {value}")
            if low is not None and high is not None and low > high:
                found.append(f"--min-{name} {low} is above --max-{name} {high}")
        unknown = [name for name in self.grep_in if name not in GREP_FIELDS]
        if unknown:
            found.append(
                f"--grep-in takes {', '.join(GREP_FIELDS)}; got {', '.join(sorted(unknown))}"
            )
        if self.answer not in (None, EMPTY, UNANSWERED):
            found.append(f"answer takes {EMPTY} or {UNANSWERED}; got {self.answer}")
        return found

    def has_filter(self) -> bool:
        """Whether any filter beyond the action narrows the read."""
        return (
            any(
                value is not None
                for value in (
                    self.record,
                    self.vendor,
                    self.model,
                    self.run_mode,
                    self.min_length,
                    self.max_length,
                    self.min_prompt_length,
                    self.max_prompt_length,
                    self.grep,
                    self.answer,
                )
            )
            or self.run != CURRENT_RUN
        )

    def matches(self, trace: dict[str, Any]) -> bool:
        """Every filter but the run, in plain Python: for traces read from a file."""

        def same(given: str | None, value: Any, *, any_case: bool = False) -> bool:
            if given is None:
                return True
            text = str(value or "")
            return text.lower() == given.strip().lower() if any_case else text == given.strip()

        # An action name and a record id as the writer stores them, as the store matches.
        action = None if self.action is None else as_written(self.action)
        if not (
            same(action, trace.get("action_name"))
            and (
                self.record is None
                or as_written(self.record) == trace.get("record_id")
                or self.record.strip() == trace.get("source_guid")
            )
            and same(self.vendor, trace.get("model_vendor"), any_case=True)
            and same(self.model, trace.get("model_name"), any_case=True)
            and same(self.run_mode, trace.get("run_mode"))
        ):
            return False
        for low, high, column in (
            (self.min_length, self.max_length, "response_length"),
            (self.min_prompt_length, self.max_prompt_length, "prompt_length"),
        ):
            length = trace.get(column) or 0
            if (low is not None and length < low) or (high is not None and length > high):
                return False
        return self.matches_content(trace)

    def matches_content(self, trace: dict[str, Any]) -> bool:
        """The filters that read the decoded text: ``--grep`` (any case) and the answer."""
        if self.answer is not None and answer_state(trace) != self.answer:
            return False
        if self.grep is None:
            return True
        needle = self.grep.casefold()
        return any(needle in _grep_text(trace, name).casefold() for name in self.grep_in)

    def describe(self) -> str:
        """The filters as the options that set them, for a message; empty with none."""
        parts = []
        for option, value in (
            ("--record", self.record),
            ("--vendor", self.vendor),
            ("--model", self.model),
            ("--run-mode", self.run_mode),
            ("--min-length", self.min_length),
            ("--max-length", self.max_length),
            ("--min-prompt-length", self.min_prompt_length),
            ("--max-prompt-length", self.max_prompt_length),
            ("--grep", self.grep),
        ):
            if value is not None:
                parts.append(f"{option} {shlex.quote(str(value))}")
        if self.grep is not None and self.grep_in != tuple(GREP_FIELDS):
            parts.extend(f"--grep-in {name}" for name in self.grep_in)
        if self.answer is not None:
            parts.append(f"--{self.answer}")
        if self.run != CURRENT_RUN:
            parts.append(f"--run {shlex.quote(self.run)}")
        return " ".join(parts)


def _grep_text(trace: dict[str, Any], name: str) -> str:
    """The text ``--grep`` searches. Writers store the context and the response as JSON;
    the prompt is plain text, so a prompt that reads as JSON keeps its keys."""
    text = trace.get(GREP_FIELDS[name])
    if name == "prompt":
        return text or ""
    return searchable_text(text)
