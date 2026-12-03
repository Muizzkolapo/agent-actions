"""What a read of prompt traces selects: the filters of ``agac traces`` as plain data."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CURRENT_RUN = "current"
ALL_RUNS = "all"

# Where --grep looks: the option word, then the trace field it names.
GREP_FIELDS: dict[str, str] = {
    "prompt": "compiled_prompt",
    "context": "llm_context",
    "response": "response_text",
}


@dataclass(frozen=True)
class TraceQuery:
    """The traces to read. ``None`` means "any"; every given filter must hold.

    ``run`` is a run id, ``all``, or ``current``: for each record, the traces of the
    newest run that wrote one for it, every attempt included.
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

    def problems(self) -> list[str]:
        """What makes this query contradict itself; empty when it can run."""
        found = [] if self.run.strip() else ["--run needs a run id, 'current' or 'all'"]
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
                )
            )
            or self.run != CURRENT_RUN
        )

    def matches_text(self, trace: dict[str, Any]) -> bool:
        """The plain-Python ``--grep``: the text in any searched field, without regard to case."""
        if self.grep is None:
            return True
        needle = self.grep.casefold()
        return any(
            needle in (trace.get(GREP_FIELDS[name]) or "").casefold() for name in self.grep_in
        )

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
                parts.append(f"{option} {value}")
        if self.run != CURRENT_RUN:
            parts.append(f"--run {self.run}")
        return " ".join(parts)
