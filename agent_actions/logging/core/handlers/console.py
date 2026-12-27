"""Console event handler for user-facing output."""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from agent_actions.logging.core._compat import RICH_AVAILABLE, Console
from agent_actions.logging.core.events import LEVEL_SEVERITY, EventLevel
from agent_actions.utils.terminal_text import printable

if TYPE_CHECKING:
    from agent_actions.logging.core.events import BaseEvent

# WARN and ERROR always shown regardless of category — errors from
# any module (llm, processing, prompt, etc.) must be visible.
_ALWAYS_SHOWN = frozenset({EventLevel.WARN, EventLevel.ERROR})


class ConsoleEventHandler:
    """Handler that outputs events to the console with optional Rich formatting."""

    def __init__(
        self,
        min_level: EventLevel | None = None,
        show_timestamp: bool = True,
        formatter: Callable[[BaseEvent], str] | None = None,
        console: Any | None = None,
        categories: set[str] | None = None,
        show_diagnostics: bool = False,
    ) -> None:
        """Initialize the console handler."""
        self.min_level = min_level or EventLevel.INFO
        self.show_timestamp = show_timestamp
        self.formatter = formatter
        self.categories = categories
        self.show_diagnostics = show_diagnostics

        if RICH_AVAILABLE and Console is not None:
            self._console = console or Console(stderr=True)
            self._use_rich = True
        else:
            self._console = None
            self._use_rich = False

    def accepts(self, event: BaseEvent) -> bool:
        """Check if this event passes level and category filters."""
        if LEVEL_SEVERITY[event.level] < LEVEL_SEVERITY[self.min_level]:
            return False

        # Framework internals: the log files keep these, the terminal does not.
        if event.diagnostic and not self.show_diagnostics:
            return False

        if event.level in _ALWAYS_SHOWN:
            return True

        if self.categories is not None and event.category not in self.categories:
            return False

        return True

    def handle(self, event: BaseEvent) -> None:
        """Output the event to the console."""
        self._write(self.formatter(event) if self.formatter else self._default_format(event))

    def _write(self, message: str) -> None:
        """Emit one already-formatted line, with each control character of a record as text."""
        message = printable(str(message))
        if self._use_rich and self._console:
            self._console.print(message, highlight=False)
        else:
            sys.stderr.write(message + "\n")

    def flush(self) -> None:
        """Flush console output."""
        sys.stderr.flush()

    def close(self) -> None:
        """Close the handler (no-op for console)."""

    def _escape(self, text: str) -> str:
        """Neutralize brackets so record content cannot be read as markup.

        Only when markup is actually rendered: the escape inserts backslashes,
        and a plain stream would show them.
        """
        if not self._use_rich:
            return str(text)
        from rich.markup import escape

        return escape(str(text))

    def _default_format(self, event: BaseEvent) -> str:
        """Default event formatting."""
        parts = []

        if self.show_timestamp:
            ts = event.meta.timestamp
            time_str = ts.strftime("%H:%M:%S")
            parts.append(f"[dim]{time_str}[/dim]" if self._use_rich else time_str)

        level_indicators = {
            EventLevel.DEBUG: ("[dim]DEBUG[/dim]", "DEBUG"),
            EventLevel.INFO: ("[blue]INFO[/blue]", "INFO"),
            EventLevel.WARN: ("[yellow]WARN[/yellow]", "WARN"),
            EventLevel.ERROR: ("[red]ERROR[/red]", "ERROR"),
        }
        rich_level, plain_level = level_indicators.get(event.level, ("[blue]INFO[/blue]", "INFO"))
        parts.append(rich_level if self._use_rich else plain_level)

        parts.append(self._escape(event.message))

        separator = " | " if self.show_timestamp else " "
        return separator.join(parts)
