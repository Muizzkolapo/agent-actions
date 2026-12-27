"""Whether a run said something already."""

import threading
from collections import OrderedDict

from agent_actions.logging.core.manager import get_manager

# What each run said; past this many runs, the oldest is forgotten.
_MAX_RUNS = 16
_said: OrderedDict[str, set[tuple[str, ...]]] = OrderedDict()
_lock = threading.Lock()


def first_in_this_run(*what: str) -> bool:
    """True the first time a run asks this of *what*, on any of its threads."""
    # Each run sets a new correlation id when it starts, so each run says it again.
    run = str(get_manager().get_context("correlation_id") or "")
    with _lock:
        said = _said.setdefault(run, set())
        _said.move_to_end(run)
        while len(_said) > _MAX_RUNS:
            _said.popitem(last=False)
        if what in said:
            return False
        said.add(what)
        return True
