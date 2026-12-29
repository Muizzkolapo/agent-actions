"""Base exception classes for agent-actions."""

from typing import Any


class AgentActionsError(Exception):
    """Base exception for all agent-actions errors."""

    def __init__(
        self,
        message: str,
        context: dict[str, Any] | None = None,
        *,
        cause: Exception | None = None,
    ):
        super().__init__(message)
        self.context = dict(context) if isinstance(context, dict) else (context or {})
        self.cause = cause
        if cause is not None:
            self.__cause__ = cause

    def detailed_str(self) -> str:
        """Return message with full context dict — use at debug/event boundaries."""
        try:
            from agent_actions.utils.safe_format import format_exception_context

            base_msg = super().__str__()

            if self.context:
                context_str = format_exception_context(self.context)
                if context_str:
                    return f"{base_msg} [Context: {context_str}]"

            return base_msg

        except Exception:
            return super().__str__()


def enrich_exception_context(exc: Exception, **context: Any) -> None:
    """Attach key-value context to any exception.

    If *exc* is an ``AgentActionsError``, its ``.context`` dict is
    updated directly.  For other exception types, a ``.context`` dict
    attribute is created if it doesn't exist or isn't a dict.

    Centralises defensive context-patching so callers avoid repeated
    ``hasattr`` / ``isinstance`` / ``type: ignore`` boilerplate.
    """
    if isinstance(exc, AgentActionsError):
        exc.context.update(context)
    else:
        existing = getattr(exc, "context", None)
        if not isinstance(existing, dict):
            exc.context = dict(context)  # type: ignore[attr-defined]
        else:
            exc.context.update(context)  # type: ignore[attr-defined]


def exhaustion_halt(message: str) -> RuntimeError:
    """Build the error an ``on_exhausted: raise`` policy raises.

    Tagged with the policy so the next run can tell a deliberate halt from a
    transient failure worth retrying.  The type stays RuntimeError: several
    callers key on it, and changing that is a separate concern.
    """
    error = RuntimeError(message)
    enrich_exception_context(error, on_exhausted="raise")
    return error


def raised_by_exhaustion_policy(error: BaseException) -> bool:
    """True if *error*, or anything it chains to, came from ``on_exhausted: raise``.

    The chain is searched because file processing wraps the original in a
    DependencyError before it reaches the executor.
    """
    return _chain_carries(error, "on_exhausted", "raise")


def terminal_failure(message: str) -> RuntimeError:
    """Build the error raised when none of an action's records succeeded.

    Tagged so a batch check, which leaves a polling failure for the next run to
    retry, can tell this one apart: it is raised once the file is written, and
    fails the action.
    """
    error = RuntimeError(message)
    enrich_exception_context(error, terminal_failure=True)
    return error


def raised_by_terminal_failure(error: BaseException) -> bool:
    """True if *error*, or anything it chains to, is one ``terminal_failure`` built."""
    return _chain_carries(error, "terminal_failure", True)


def _chain_carries(error: BaseException, key: str, value: Any) -> bool:
    from agent_actions.utils.safe_format import get_error_chain

    if not isinstance(error, Exception):
        return False
    for link in get_error_chain(error):
        context = getattr(link, "context", None)
        if isinstance(context, dict) and context.get(key) == value:
            return True
    return False


def get_error_detail(error: Exception) -> str:
    """Return detailed_str() for AgentActionsError, else str()."""
    if isinstance(error, AgentActionsError):
        return error.detailed_str()
    if isinstance(error, UnicodeDecodeError) and error.encoding.startswith("utf-8"):
        byte = error.object[error.start]
        return (
            f"the file is not UTF-8 text (byte 0x{byte:02x} at position {error.start}): "
            "save it as UTF-8"
        )
    return str(error)
