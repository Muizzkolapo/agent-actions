"""The flag that keeps a stopped run from sending more requests for the records in flight."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event

_STOP: ContextVar[Event | None] = ContextVar("agac_run_stop", default=None)


class RunStopping(BaseException):
    """Leaves a record for the next run.

    Not an ``Exception``: the handlers that fail a record on an error must not see it.
    """


@contextmanager
def stop_flag() -> Iterator[Event]:
    """A flag that each copy of this context reads; once it is set, no request goes out."""
    flag = Event()
    token = _STOP.set(flag)
    try:
        yield flag
    finally:
        _STOP.reset(token)


def refuse_when_stopping() -> None:
    flag = _STOP.get()
    if flag is not None and flag.is_set():
        raise RunStopping


def waits_on_stop_flag(seconds: float) -> bool:
    """Wait *seconds*, or until the run stops; False, with no wait, when there is no flag."""
    flag = _STOP.get()
    if flag is None:
        return False
    if flag.wait(seconds):
        raise RunStopping
    return True
