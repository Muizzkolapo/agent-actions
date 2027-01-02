"""Choose the records a tuning rewrites the prompt on, and the ones that check it.

The last run's verdicts say which records failed and which needed a repair, so the
sample is chosen from them for free: each pick adds the failures not yet covered. A
random sample often holds only easy records. The held-back records are random, so
they say how the prompt does on records like the rest.
"""

from __future__ import annotations

import json
import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.traces.query import TraceQuery
from agent_actions.traces.store import read_traces
from agent_actions.tune.errors import TuneError
from agent_actions.tune.scoring import answered_rows, error_outcomes, record_key, stored_rows

CURRENT_RUN = "current"


@dataclass(frozen=True)
class Selection:
    sample: tuple[str, ...]
    holdout: tuple[str, ...]
    keys: Mapping[str, str]
    failing: int
    answered: int


def failure_kinds(
    row: Mapping[str, Any],
    action: str,
    repaired: bool,
    want: Mapping[str, Any],
) -> set[str]:
    """What went wrong with one stored answer: its failed rules, a repair, gold misses."""
    answer = row["content"][action]
    kinds = {f"rule:{o.get('id')}" for o in error_outcomes(answer) if not o.get("passed")}
    if repaired:
        kinds.add("repaired")
    kinds |= {f"gold:{name}" for name, value in want.items() if answer.get(name) != value}
    return kinds


def repaired_records(backend: SQLiteBackend, action: str) -> set[str]:
    """The records whose current answer came from a repair (an attempt after the first)."""
    store = backend.trace_store()
    return {
        str(trace["source_guid"])
        for trace in read_traces(store, TraceQuery(action=action, run=CURRENT_RUN))
        if trace.get("source_guid") and int(trace.get("attempt") or 0) > 0
    }


def _input_text(row: Mapping[str, Any], action: str, key_field: str | None) -> str:
    """What the record holds above *action*, without *key_field*, which only names it."""
    above = {name: held for name, held in row["content"].items() if name != action}
    read = {
        name: {key: value for key, value in held.items() if key != key_field}
        if isinstance(held, dict)
        else held
        for name, held in above.items()
    }
    if not any(read.values()):
        read = above or {"guid": row.get("source_guid")}
    return json.dumps(read, sort_keys=True, default=str)


def choose_records(
    backend: SQLiteBackend,
    action: str,
    sample_size: int,
    holdout_size: int,
    *,
    seed: int = 1,
    gold: Mapping[str, Mapping[str, Any]] | None = None,
    key_field: str = "id",
    key_is_input: bool = False,
) -> Selection:
    """*key_is_input*: the prompt reads *key_field*, so records that differ in it are no twins."""
    rows = answered_rows(stored_rows(backend, action), action)
    if len(rows) < sample_size + holdout_size:
        raise TuneError(
            f"'{action}' has {len(rows)} answered record(s) in its last run; "
            f"--sample {sample_size} and --holdout {holdout_size} need "
            f"{sample_size + holdout_size}. Lower them, or run more records first."
        )
    repaired = repaired_records(backend, action)
    gold = gold or {}
    keys = {guid: record_key(row, guid, key_field) for guid, row in rows.items()}
    kinds = {
        guid: failure_kinds(
            row, action, guid in repaired, gold.get(keys[guid]) or gold.get(guid) or {}
        )
        for guid, row in rows.items()
    }
    order = sorted(rows)
    rng = random.Random(seed)
    rng.shuffle(order)
    rank = {guid: i for i, guid in enumerate(order)}

    sample: list[str] = []
    seen: set[str] = set()
    left = {guid for guid in order if kinds[guid]}
    while len(sample) < sample_size and left:
        pick = max(left, key=lambda g: (len(kinds[g] - seen), len(kinds[g]), -rank[g]))
        left.discard(pick)
        seen |= kinds[pick]
        sample.append(pick)
    rest = [guid for guid in order if guid not in sample]
    sample += rest[: sample_size - len(sample)]
    # The tuner reads the sample, so a twin of one of its records checks nothing.
    inputs = {
        guid: _input_text(row, action, None if key_is_input else key_field)
        for guid, row in rows.items()
    }
    read = {inputs[guid] for guid in sample}
    others = [guid for guid in order if guid not in sample and inputs[guid] not in read]
    if len(others) < holdout_size:
        but = "" if key_is_input else f" but for '{key_field}'"
        raise TuneError(
            f"--holdout {holdout_size} needs that many records whose input is not in the sample, "
            f"and '{action}' has {len(others)}: some records have the same input"
            f"{but}. Lower --sample or --holdout, or run more records first."
        )
    holdout = others[:holdout_size]
    return Selection(
        tuple(sample),
        tuple(holdout),
        keys,
        failing=sum(1 for guid in rows if kinds[guid]),
        answered=len(rows),
    )
