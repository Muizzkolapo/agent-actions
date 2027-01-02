"""Per-record disposition gate for retry idempotency.

Partitions records into (to_process, carry_ids) based on existing terminal
dispositions in the storage backend. Records with terminal dispositions are
skipped by the strategy and carried forward from prior output instead.

The gate runs ABOVE the strategy layer — strategies never see already-done
records. This is the same architectural layer as :mod:`cascade_filter`.

Instantiate once per workflow run. The instance-level cache avoids repeated
SQL queries across files within the same action.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING, Any, TypeVar
from weakref import WeakKeyDictionary

from agent_actions.errors import mark_action_fatal
from agent_actions.record.state import RecordState
from agent_actions.storage.backend import DISPOSITION_SUCCESS
from agent_actions.utils.constants import VERDICT_KEY
from agent_actions.utils.content import is_verdict
from agent_actions.workflow.merge import split_from

if TYPE_CHECKING:
    from agent_actions.storage.backend import StorageBackend

logger = logging.getLogger(__name__)

CARRY_FORWARD_REASON = "disposition_gate:already_terminal"

_FAILURE_STATES = frozenset({RecordState.FAILED.value, RecordState.EXHAUSTED.value})

# The named records each action found in its input, and those of them in a file it then
# processed to the end, per run. Keyed by the run's backend, as utils/limits.py keys what
# each slice admitted: `agac retry` runs a workflow in the process that just finished one.
_FOUND_BY_REPAIR: WeakKeyDictionary[Any, dict[str, set[str]]] = WeakKeyDictionary()
_ANSWERED_BY_REPAIR: WeakKeyDictionary[Any, dict[str, set[str]]] = WeakKeyDictionary()
_CLEARED_BY_REPAIR: WeakKeyDictionary[Any, set[str]] = WeakKeyDictionary()
# Per action, the files an action above it replaced whole in this run, keyed the same way.
_REPLACED_ABOVE: WeakKeyDictionary[Any, dict[str, set[str]]] = WeakKeyDictionary()


class DispositionGate:
    """Per-record idempotency gate. Instantiate once per workflow run.

    The instance-level cache ensures one SQL query per action (not per file).
    Do NOT use a module-level cache — ``retry.py`` calls ``workflow.run()``
    in the same process after clearing dispositions, and a module-level cache
    would retain stale data from the first run.
    """

    def __init__(
        self,
        storage_backend: StorageBackend | None = None,
        repairing: Collection[str] = (),
    ) -> None:
        self._backend = storage_backend
        self._repairing = frozenset(repairing)
        self._terminal_ids_cache: dict[str, set[str]] = {}

    @property
    def repairing(self) -> frozenset[str]:
        """The records this run is repairing; empty when it is an ordinary run."""
        return self._repairing

    def carried_past_repair(
        self,
        action_name: str,
        relative_path: str | None,
        inputs: Collection[Any],
    ) -> set[str]:
        """Identities this action holds a row for that this run will not write again.

        The output is replaced whole, so a row not produced again must be handed
        back or narrowing the input deletes it. An action minting an identity per
        row holds none carrying any input's, so rows are resolved to their input
        through ``parent_source_guid`` — read as a producer only where it names one
        of *inputs* (the action's input before narrowing), since that field is the
        original pool ancestor once an input has itself been expanded — or through
        ``producer_source_guids`` where every input it lists is named.
        """
        if not self._repairing:
            return set()
        if not relative_path or self._backend is None:
            logger.warning(
                "Repairing '%s' without a stored path for its output: rows held for "
                "records the repair did not name cannot be carried and will be lost",
                action_name,
            )
            return set()

        records = [record for record in inputs if isinstance(record, dict)]
        held = {record["source_guid"] for record in records if record.get("source_guid")}
        # An ancestor standing in the input beside its own descendant no longer
        # identifies one input: a row of the descendant names it too, and guessing
        # hands those rows to a repair of the ancestor for the rewrite to drop.
        ancestors = {
            record["parent_source_guid"]
            for record in records
            if record.get("parent_source_guid") in held
        }
        named = held & self._repairing
        resolvable = named - ancestors
        blocked = named - resolvable

        carried: set[str] = set()
        # The unplaced rows a named record may have made: one that lists it among its
        # producers, or that lists none. A row made by other inputs is carried without
        # risk, whatever the named record's own row says.
        at_risk: set[str] = set()
        for row in self._stored_rows(action_name, relative_path):
            guid = row.get("source_guid")
            if not guid:
                continue
            producer = row.get("parent_source_guid")
            if guid in named or producer in resolvable:
                continue
            made_by = row.get("producer_source_guids")
            # A row minted here from named records alone is theirs, whatever its parent
            # says: below an upstream expansion that names an ancestor no input holds. A
            # row keeping an input's identity is never placed this way, since its list
            # leaves out the input that identity stands for.
            if guid not in held and made_by and named.issuperset(made_by):
                continue
            if producer in blocked or (guid not in held and producer not in held):
                if not made_by or named.intersection(made_by):
                    at_risk.add(guid)
            carried.add(guid)

        if at_risk and named:
            logger.warning(
                "Action '%s': %d stored row(s) cannot be attributed to an input of "
                "this run, so repairing %d record(s) carries them as untouched and "
                "duplicates any it regenerates. Each lists no producer, or was made "
                "from a named record together with records the repair did not name; "
                "the retry reference describes both",
                action_name,
                len(at_risk),
                len(named),
            )
        return carried

    def nameless_rows_past_repair(
        self, action_name: str, relative_path: str | None
    ) -> list[dict[str, Any]]:
        """Stored rows with no source_guid, to carry whole through this run's repair.

        A repair names records by source_guid, so it never re-runs the record such a row
        was refused for, and narrowing the input would otherwise delete the row.
        """
        if not self._repairing or not relative_path or self._backend is None:
            return []
        return nameless_rows(self._stored_rows(action_name, relative_path))

    def _stored_rows(self, action_name: str, relative_path: str) -> list[dict[str, Any]]:
        """Rows this action already holds in *relative_path*."""
        if self._backend is None:
            return []
        try:
            return self._backend.read_target_for_rewrite(action_name, relative_path)
        except FileNotFoundError:
            return []

    def filter(
        self,
        records: list[dict[str, Any]],
        action_name: str,
    ) -> tuple[list[dict[str, Any]], set[str]]:
        """Partition records into (to_process, carry_ids).

        Returns:
            to_process: records with no terminal disposition.
            carry_ids: source_guids with terminal dispositions.
        """
        if self._backend is None:
            return records, set()

        if action_name not in self._terminal_ids_cache:
            self._terminal_ids_cache[action_name] = self._backend.get_terminal_record_ids(
                action_name
            )

        terminal_ids = self._terminal_ids_cache[action_name]
        if not terminal_ids:
            return records, set()

        to_process: list[dict[str, Any]] = []
        carry_ids: set[str] = set()
        for record in records:
            rid = record.get("source_guid")
            if rid is None or rid not in terminal_ids:
                to_process.append(record)
            else:
                carry_ids.add(rid)

        if carry_ids:
            logger.info(
                "Action '%s': %d record(s) carried forward, %d to process",
                action_name,
                len(carry_ids),
                len(to_process),
            )

        return to_process, carry_ids


def positions_named_by_repair(
    records: Any,
    repairing: Collection[str],
    *,
    storage_backend: Any = None,
    action_name: str | None = None,
) -> list[int] | None:
    """Positions of the records a repair named, or None when nothing is being repaired.

    None rather than every position so a caller neither re-slices nor re-pairs the
    positionally-matched lists it holds when there is nothing to narrow.

    Positions rather than records because the callers hold more than one list per
    input — staged text beside staged records, pre-observe records beside scoped
    ones — and a repair has to take the same slice out of each. Lists that are not
    matched position-for-position are each asked separately.

    Given the run's backend and the action, notes what it found for ``found_by_repair``.
    """
    if not isinstance(records, list):
        return None
    if storage_backend is not None and action_name:
        noting = _noting(repairing, storage_backend)
        found = (r for r in records if isinstance(r, dict) and r.get("source_guid") in noting)
        _note(_FOUND_BY_REPAIR, storage_backend, action_name, found)
    if not repairing:
        return None
    return [
        index
        for index, record in enumerate(records)
        if isinstance(record, dict) and record.get("source_guid") in repairing
    ]


def note_answered_by_repair(
    records: Any,
    repairing: Collection[str],
    *,
    storage_backend: Any,
    action_name: str,
) -> None:
    """Note the named records among *records* as answered: their file was processed to the end.

    Called once the file returns, not where it is narrowed: a file that raises is caught
    and the walk carries on, so a record found in it was cleared and never re-decided.
    """
    if storage_backend is None or not isinstance(records, list):
        return
    noting = _noting(repairing, storage_backend)
    named = (r for r in records if isinstance(r, dict) and r.get("source_guid") in noting)
    _note(_ANSWERED_BY_REPAIR, storage_backend, action_name, named)


def note_cleared_by_repair(storage_backend: Any, record_ids: Iterable[str]) -> None:
    """Note the records a repair cleared, so what the run finds and answers for them is
    noted whether or not it narrows to them: a resume of a halt names no record."""
    if storage_backend is None:
        return
    _CLEARED_BY_REPAIR.setdefault(storage_backend, set()).update(record_ids)


def _noting(repairing: Collection[str], storage_backend: Any) -> frozenset[str]:
    return frozenset(repairing) | frozenset(_CLEARED_BY_REPAIR.get(storage_backend, ()))


def found_by_repair(storage_backend: Any, action_name: str) -> frozenset[str]:
    """The named records *action_name* found in its input during the run on this backend."""
    return _noted(_FOUND_BY_REPAIR, storage_backend, action_name)


def answered_by_repair(storage_backend: Any, action_name: str) -> frozenset[str]:
    """The named records found in a file *action_name* processed to the end in this run.

    A record a repair names and does not answer is one it cleared and did not re-decide.
    """
    return _noted(_ANSWERED_BY_REPAIR, storage_backend, action_name)


# What a run mints for a row whatever it holds: its identifiers, and the history's stamps.
# `lineage_sources` is the node ids in the lineage of each row a row was made from, and a
# descendant copies it; it is minted again for a row an action keeps, and like `lineage`,
# nothing reads it to compute a row.
_MINTED_PER_RUN: frozenset[str] = frozenset(
    {"target_id", "node_id", "lineage", "lineage_sources", "_state_history", "_delta_mode"}
)


def verdicts_read_by(configs: Iterable[Any]) -> Callable[[str], bool]:
    """Whether an action of *configs* may read the ``expect:`` verdict of the action named.

    A verdict is read through ``<action>.expect`` or ``<action>.*``, in any part of a config:
    an observe list, a guard or a prompt. A config that is not held may read each of them.
    """
    configs = list(configs)
    if not all(configs):
        return lambda name: True
    text = json.dumps(configs, default=str)
    named = set(_READS_A_VERDICT.findall(text))
    return lambda name: any(name == n or name.startswith(f"{n}_") for n in named)


def rows_written_again_unchanged(
    produced: list[dict[str, Any]],
    stored: list[dict[str, Any]],
    verdict_is_read: Callable[[str], bool] = lambda name: False,
) -> tuple[list[dict[str, Any]], frozenset[str]]:
    """*produced*, in order, with each row written again as it was stored put back as it was.

    What reads such a row was computed from it and still answers for it, so it keeps the
    identifiers it was stored under. A row is the one stored under its identity or, minted
    one no stored row holds, the stored row of an identity not written again holding what
    it holds, producers included; never one of several. It keeps the verdicts of this run:
    a rule that judges the same data another way makes no other data, but for an action
    below that reads the verdict (*verdict_is_read*). Returns the identities put back.
    """
    stored_per_guid = Counter(row.get("source_guid") or "" for row in stored)
    was_stored = {
        guid: row
        for row in stored
        if (guid := row.get("source_guid")) and stored_per_guid[guid] == 1
    }
    produced_per_guid = Counter(row.get("source_guid") or "" for row in produced)
    unchanged: set[str] = set()
    out: list[dict[str, Any] | None] = []
    for row in produced:
        guid = row.get("source_guid")
        was = was_stored.get(guid) if guid and produced_per_guid[guid] == 1 else None
        if guid and was is not None and _holds_the_same(row, was, verdict_is_read):
            out.append(_with_the_verdicts_of(row, was))
            unchanged.add(guid)
        else:
            out.append(None)

    minted = [
        at
        for at, row in enumerate(produced)
        if out[at] is None and row.get("source_guid") and row["source_guid"] not in stored_per_guid
    ]
    written_again = set(produced_per_guid)
    left = [
        row
        for row in stored
        if (guid := row.get("source_guid"))
        and guid not in written_again
        and stored_per_guid[guid] == 1
    ]
    left_per_content = Counter(_content_of(row, verdict_is_read) for row in left)
    minted_per_content = Counter(_content_of(produced[at], verdict_is_read) for at in minted)
    left_by_content = {_content_of(row, verdict_is_read): row for row in left}
    for at in minted:
        content = _content_of(produced[at], verdict_is_read)
        was = left_by_content.get(content)
        if was is not None and left_per_content[content] == minted_per_content[content] == 1:
            out[at] = _with_the_verdicts_of(produced[at], was)
            unchanged.add(was["source_guid"])

    rows = [was if was is not None else row for was, row in zip(out, produced, strict=True)]
    _correlate_apart_from_rows_put_back(rows, [was is not None for was in out])
    return rows, frozenset(unchanged)


def _correlate_apart_from_rows_put_back(rows: list[dict[str, Any]], put_back: list[bool]) -> None:
    """Give each row of *rows* not put back a correlation id no row put back holds.

    An expansion mints a row's id from its position, and a row put back keeps the id of
    its stored position: once rows move, a new row can take the id of a row kept, and a
    fan-in below merges the two records into one. The id derived instead is the same in
    every run and version branch that puts back the same rows.
    """
    kept = {
        cid
        for row, back in zip(rows, put_back, strict=True)
        if back and (cid := _correlation(row))
    }
    if not kept:
        return
    taken = {cid for row in rows if (cid := _correlation(row))}
    for at, row in enumerate(rows):
        cid = _correlation(row)
        if put_back[at] or cid not in kept:
            continue
        attempt = 1
        while (fresh := _derived_correlation(cid, attempt)) in taken:
            attempt += 1
        taken.add(fresh)
        rows[at] = {**row, "version_correlation_id": fresh}
        logger.debug(
            "Row %s took correlation id %s of a row put back; it holds %s instead",
            row.get("source_guid"),
            cid,
            fresh,
        )


def _correlation(row: dict[str, Any]) -> str | None:
    cid = row.get("version_correlation_id")
    return cid if isinstance(cid, str) and cid else None


def _derived_correlation(cid: str, attempt: int) -> str:
    digest = hashlib.sha256(f"{cid}:apart:{attempt}".encode()).hexdigest()
    return f"corr_{digest[:16]}"


def guard_skips_as_stored(
    produced: list[dict[str, Any]], stored: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """*produced*, in order, with each guard skip holding what its stored row holds put back.

    A skip answers nothing, so each run puts the record to the guard again and mints the
    row anew; put back, what is below it reads the row it was built on.
    """
    stored_per_guid = Counter(row.get("source_guid") or "" for row in stored)
    was_stored = {
        guid: row
        for row in stored
        if (guid := row.get("source_guid")) and stored_per_guid[guid] == 1
    }
    produced_per_guid = Counter(row.get("source_guid") or "" for row in produced)
    rows: list[dict[str, Any]] = []
    for row in produced:
        guid = row.get("source_guid") or ""
        was = was_stored.get(guid) if produced_per_guid[guid] == 1 else None
        skipped = row.get("_state") == RecordState.GUARD_SKIPPED.value
        rows.append(was if skipped and was is not None and _holds_the_same(row, was) else row)
    return rows


_READS_A_VERDICT = re.compile(r"([\w-]+)\.(?:expect\b|\*)")


def _without_verdicts(key: str, value: Any, is_read: Callable[[str], bool]) -> Any:
    """*value*, less each ``expect:`` verdict that no action reads when it is a row's content."""
    if key != "content" or not isinstance(value, dict):
        return value
    return {
        name: {k: v for k, v in fields.items() if k != VERDICT_KEY}
        if isinstance(fields, dict) and is_verdict(fields.get(VERDICT_KEY)) and not is_read(name)
        else fields
        for name, fields in value.items()
    }


def _with_the_verdicts_of(row: dict[str, Any], was: dict[str, Any]) -> dict[str, Any]:
    """*was*, which holds the data that *row* holds, with the verdicts of *row*."""
    content = row.get("content")
    return was if was.get("content") == content else {**was, "content": content}


def _holds_the_same(
    row: dict[str, Any],
    other: dict[str, Any],
    verdict_is_read: Callable[[str], bool] = lambda name: True,
) -> bool:
    mine, theirs = (
        {
            k: _without_verdicts(k, v, verdict_is_read)
            for k, v in r.items()
            if k not in _MINTED_PER_RUN
        }
        for r in (row, other)
    )
    return mine == theirs


# What a run mints anew for a row it mints an identity for, beside what it mints for any.
_MINTED_WITH_AN_IDENTITY: frozenset[str] = _MINTED_PER_RUN | {
    "source_guid",
    "version_correlation_id",
}


def _content_of(row: dict[str, Any], verdict_is_read: Callable[[str], bool]) -> str:
    """What *row* holds but for what a run mints for a row minted an identity."""
    return json.dumps(
        {
            k: _without_verdicts(k, v, verdict_is_read)
            for k, v in row.items()
            if k not in _MINTED_WITH_AN_IDENTITY
        },
        sort_keys=True,
        default=str,
    )


def note_replaced_above(
    storage_backend: Any, actions: Iterable[str], relative_path: str | None
) -> None:
    """Note that *relative_path* was replaced whole above each of *actions* in this run."""
    if storage_backend is None or not relative_path:
        return
    held = _REPLACED_ABOVE.setdefault(storage_backend, {})
    for action in actions:
        held.setdefault(action, set()).add(relative_path)


def replaced_above(storage_backend: Any, action_name: str, relative_path: str | None) -> bool:
    """Whether an action above *action_name* replaced *relative_path* whole in this run.

    A repair runs such a file as a plain run would: what the action holds for it was
    computed from rows that are gone, but for rows built on rows the replacement holds
    unchanged, whichever records the repair names, and the gate carries only those.
    """
    if storage_backend is None or not relative_path:
        return False
    return relative_path in _REPLACED_ABOVE.get(storage_backend, {}).get(action_name, ())


def _note(
    registry: WeakKeyDictionary[Any, dict[str, set[str]]],
    storage_backend: Any,
    action_name: str,
    records: Iterable[dict[str, Any]],
) -> None:
    noted = registry.setdefault(storage_backend, {}).setdefault(action_name, set())
    noted.update(record["source_guid"] for record in records)


def _noted(
    registry: WeakKeyDictionary[Any, dict[str, set[str]]],
    storage_backend: Any,
    action_name: str,
) -> frozenset[str]:
    if storage_backend is None:
        return frozenset()
    return frozenset(registry.get(storage_backend, {}).get(action_name, ()))


def every_answer_vouched_for(stored: Iterable[dict[str, Any]], answered: AbstractSet[str]) -> bool:
    """Whether each answer in *stored* is one its action still calls answered.

    *answered* is the records the action holds ``success`` for. A row's disposition is
    written under its own identity or under the input it names as producer, so either
    vouches for it. A reset clears every disposition and leaves the stored rows for the
    re-run to replace, so after one no stored answer is vouched for.
    """
    return all(
        row.get("_state") != RecordState.PROCESSED.value
        or row.get("source_guid") in answered
        or not answered.isdisjoint(row.get("producer_source_guids") or ())
        for row in stored
    )


def _answered_records(storage_backend: StorageBackend, action_name: str) -> set[str]:
    """The records *action_name* holds ``success`` for."""
    return {
        row["record_id"]
        for row in storage_backend.get_disposition(
            action_name, disposition=DISPOSITION_SUCCESS, snapshots=False
        )
    }


def source_guids_of(rows: Iterable[Any]) -> set[Any]:
    return {row.get("source_guid") for row in rows if isinstance(row, dict)}


def stored_answers_stand(
    storage_backend: StorageBackend,
    action_name: str,
    relative_path: str,
    offered: AbstractSet[Any] | None = None,
) -> bool:
    """Whether a run of *relative_path* that failed and answered nothing leaves it as stored.

    It does while the action still calls every answer stored there answered: they stand
    over a run that produced only failures. After a reset it calls none of them answered,
    and left in place they would be served as answers to the config the reset replaced,
    so the run writes the file as one that answered something would. It also writes a file
    that holds no answer yet: a batch does, and the actions below then say what they did
    not get. And one that holds an answer for a record that is not in *offered*, the
    source_guids of the file's input: it changed or left, and its answer goes with it. A
    repair, which reads a part of the input, gives None. A record that a guard skipped is
    no answer: this run put it to the guard again, and its old row would be served over
    what the run decided. A roll-up of this action names no record it was made from,
    so it stands.
    """
    try:
        stored = storage_backend.read_target_for_rewrite(action_name, relative_path)
        answered = _answered_records(storage_backend, action_name)
    except FileNotFoundError:
        return False
    except (OSError, sqlite3.Error) as e:
        # The store failed, not this file: lost per file, it would stay unwritten over
        # the answers a reset took back.
        mark_action_fatal(e)
        raise
    kept = (RecordState.PROCESSED.value, RecordState.GUARD_SKIPPED.value)
    if offered is not None and any(
        row.get("_state") in kept
        and row.get("aggregated_by") != action_name
        and offered.isdisjoint(
            [
                row.get("source_guid"),
                *split_from(row),
                *(row.get("producer_source_guids") or ()),
            ]
        )
        for row in stored
    ):
        return False
    answers = any(row.get("_state") == RecordState.PROCESSED.value for row in stored)
    return answers and every_answer_vouched_for(stored, answered)


def nameless_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows with no source_guid: those of records refused for arriving without one.

    No identity matching applies to them, so carrying one is all or nothing.
    """
    return [row for row in rows if not row.get("source_guid")]


def stored_rows_not_reproduced(
    stored: Iterable[dict[str, Any]],
    produced: Iterable[dict[str, Any]],
    *,
    batch_inputs: Collection[str] = (),
    filtered: Collection[str] = (),
    still_answered: Callable[[], AbstractSet[str]] | None = None,
) -> set[str]:
    """Identities in *stored* to write beside, or in place of, what *produced* holds.

    A row carries only if its input is in *batch_inputs* and unanswered this run, matched by
    producer (minted rows share no identity across runs) or by its own identity. *filtered*
    inputs hold no row beyond their tombstone. With no inputs recorded, everything unanswered
    carries. In a run with a failure, an input it wrote no answer for keeps none of its stored
    rows, as online writes only that row. A failed run that answered nothing leaves every
    stored answer standing, unless ``stored_answers_stand`` says otherwise (via *still_answered*).
    """
    stored = list(stored)
    answered: set[str] = set()
    rewritten: set[str] = set()
    failed = False
    not_answers: set[str] = set()
    for row in produced:
        guid = row.get("source_guid")
        if guid:
            rewritten.add(guid)
            if row.get("_state") != RecordState.PROCESSED.value:
                not_answers.add(guid)
        failed = failed or row.get("_state") in _FAILURE_STATES
        if row.get("_state") != RecordState.PROCESSED.value:
            continue
        # Producers are named during enrichment, before collection settles the state,
        # so an unsettled row can name an input it holds nothing for. Its own identity
        # is an input's only where it minted none of its own.
        if producers := (row.get("producer_source_guids") or ()):
            answered.update(producers)
        elif guid:
            answered.add(guid)

    refused = (
        failed
        and not answered
        and (still_answered is None or every_answer_vouched_for(stored, still_answered()))
    )
    inputs = frozenset(batch_inputs)
    excluded = frozenset(filtered)
    carry: set[str] = set()
    left: set[str] = set()
    filtered_out: set[str] = set()
    for row in stored:
        guid = row.get("source_guid")
        if not guid:
            continue
        stands = refused and row.get("_state") == RecordState.PROCESSED.value
        # A row the run rewrote under this identity replaces it whatever else it says,
        # or the carried copy is appended beside that one and the identity is written
        # twice.
        if guid in rewritten and not stands:
            continue
        producers = frozenset(row.get("producer_source_guids") or ())
        if len(producers) > 1:
            # Holds what each of several inputs gave it, so no one input accounts for it.
            carry.add(guid)
            continue
        answers_for = next(iter(producers), guid)
        if answers_for in answered:
            continue
        # Online writes only the failure for an input that failed, whatever else answered.
        if failed and not refused and answers_for in not_answers:
            continue
        if answers_for in excluded and not refused:
            filtered_out.add(guid)
        elif inputs and answers_for not in inputs and not stands:
            left.add(guid)
        else:
            carry.add(guid)
    # An identity still carried through another of its rows has lost nothing.
    left -= carry
    filtered_out -= carry

    if left:
        logger.info(
            "%d stored row(s) not carried forward: the inputs they answered for are not "
            "among the %d this run took, so they are not part of this run's output. An "
            "input that returns is answered again.",
            len(left),
            len(inputs),
        )
    if filtered_out:
        logger.info(
            "%d stored row(s) not carried forward: the inputs they answered for are among "
            "the %d this run's guard filtered, and a filtered input holds no row.",
            len(filtered_out),
            len(excluded),
        )
    return carry


_T = TypeVar("_T")


def sorted_by_input(
    items: Iterable[_T], inputs: Iterable[str | None], names: Callable[[_T], Iterable[str | None]]
) -> list[_T]:
    """*items* in the order of *inputs*, each placed by the first of its *names* found there;
    one with none comes last."""
    place: dict[str | None, int] = {}
    for i, guid in enumerate(inputs):
        place.setdefault(guid, i)
    return sorted(
        items,
        key=lambda item: next((place[n] for n in names(item) if n and n in place), len(place)),
    )


def _names(row: dict[str, Any]) -> list[str | None]:
    return [row.get("source_guid"), *split_from(row)]


def with_stored_rows_not_reproduced(
    produced: list[dict[str, Any]],
    action_name: str,
    relative_path: str,
    storage_backend: StorageBackend,
    *,
    batch_inputs: Collection[str] = (),
    filtered: Collection[str] = (),
) -> list[dict[str, Any]]:
    """*produced* and every stored row it does not replace, in the order of the input: the
    file to write. A repair names no inputs, so its rows take the places of the stored ones.

    *relative_path* is the file being written and the only file read: the rows go
    straight to the write, so gathering them across the action's other files puts those
    files' records into this one. A store this cannot read raises rather than returning
    *produced* alone, which would replace the file.
    """
    try:
        stored = storage_backend.read_target_for_rewrite(action_name, relative_path)
    except FileNotFoundError:
        # Nothing stored for this file yet, so nothing to carry.
        return produced

    carry_guids = stored_rows_not_reproduced(
        stored,
        produced,
        batch_inputs=batch_inputs,
        filtered=filtered,
        still_answered=lambda: _answered_records(storage_backend, action_name),
    )
    # A refused record's row, which no identity matches. A run with inputs recorded, or
    # one that refused such a record itself, wrote what it holds of them; one with none
    # recorded and none refused is a repair, which cannot name the record, or a store
    # from before inputs were recorded.
    unnamed = [] if batch_inputs or nameless_rows(produced) else nameless_rows(stored)
    if not carry_guids:
        return produced + unnamed

    # Re-reads the same file, which the reconstruction cache answers, to keep the
    # one-row-per-identity rule in the place that owns it. Its checkpoint fallback is
    # unreachable: a file with no stored rows has returned above.
    carry_records, _missing = build_carry_forward(
        carry_guids, action_name, relative_path, storage_backend
    )
    if carry_records:
        logger.info(
            "Merging %d carry-forward records into batch output for %s",
            len(carry_records),
            action_name,
        )

    # A carried row replaces what the run produced under its identity: a stored answer
    # standing over the row of a run that failed and answered nothing.
    carried = {row["source_guid"] for row in carry_records}
    kept = [row for row in produced if row.get("source_guid") not in carried]

    # No `_delta_mode` stamp: `read_target_for_rewrite` marks the rows stored whole, so
    # a row round-trips into the mode it had. Stamping "full" would re-store every
    # carried row whole, rewriting rows this run never reprocessed.
    order: Iterable[str | None] = batch_inputs or [name for row in stored for name in _names(row)]
    return sorted_by_input(kept + carry_records, order, _names) + unnamed


def answered_since_stored(
    storage_backend: StorageBackend, action_name: str, relative_path: str
) -> set[str]:
    """Records of *relative_path* answered after its stored file was last written.

    Writing a file clears its checkpoint rows, so one beside a stored file is a later
    answer than the row stored for that record: the run that gave it stopped before
    writing the file again, after an edit or an upstream change reset the action. The
    stored row is not the answer the record's disposition describes, so it is never
    carried; the checkpoint row stands in for it where ``checkpointed_answers`` finds one.
    """
    checkpointed = {
        guid
        for row in storage_backend.read_checkpoint_records(action_name, relative_path)
        if (guid := row.get("source_guid"))
    }
    if not checkpointed:
        return set()
    try:
        storage_backend.read_target_for_rewrite(action_name, relative_path)
    except FileNotFoundError:
        # Nothing stored to be older than them: the checkpoint rows are what is carried.
        return set()
    return checkpointed


def checkpointed_answers(
    storage_backend: StorageBackend,
    action_name: str,
    relative_path: str,
    record_ids: Collection[str],
) -> list[dict[str, Any]]:
    """The checkpoint row of each of *record_ids* that can stand as its answer, if any.

    One row per record, the strategy's output before enrichment and collection: the
    caller finishes it as the answer it was. A record with none is to be answered again,
    as is one ``build_carry_forward`` would not carry from its checkpoint either: one
    checkpointed with several rows (an expansion's, sharing their input's identity until
    enrichment).
    """
    wanted = frozenset(record_ids)
    if not wanted:
        return []
    rows = storage_backend.read_checkpoint_records(action_name, relative_path)
    rows_per_record = Counter(row.get("source_guid") for row in rows)
    left_out = {guid for guid, count in rows_per_record.items() if guid and count > 1}
    answerable = wanted - left_out
    return [row for row in rows if row.get("source_guid") in answerable]


def build_carry_forward(
    carry_ids: set[str],
    action_name: str,
    relative_path: str,
    storage_backend: StorageBackend,
    *,
    produced_by: Collection[str] = (),
    rewriting: Collection[str] = (),
) -> tuple[list[dict[str, Any]], set[str]]:
    """Read prior output for carry-forward records, returning (found, missing_ids).

    Reads the action's own prior output, so carried records keep its namespace. Missing
    ids must be re-queued by the caller, never dropped.

    *produced_by* names this run's INPUTS — the only ids resolvable through a row's
    ``producer_source_guids``, since ``carry_ids`` also holds stored-row ids where a
    repair named rows. *rewriting* names every identity this run writes a row under,
    wider than what it reprocesses; a row under one is reported as *missing* instead.

    A record checkpointed with several rows is reported *missing* too: an expansion's rows
    share their input's identity until enrichment mints one for each, and a checkpoint row
    is saved before that. Carried, they would keep that one identity, of which the carry
    keeps a single row.
    """
    answered_again: set[str] = set()
    try:
        prior_output = storage_backend.read_target_for_rewrite(action_name, relative_path)
    except FileNotFoundError:
        # No final output yet — check for checkpointed records from an
        # interrupted run.
        prior_output = storage_backend.read_checkpoint_records(action_name, relative_path)
        if not prior_output:
            logger.warning(
                "Prior output missing for %s/%s — all %d carry-forward records will be "
                "reprocessed",
                action_name,
                relative_path,
                len(carry_ids),
            )
            return [], carry_ids
        rows_per_record = Counter(row.get("source_guid") for row in prior_output)
        answered_again = {guid for guid, count in rows_per_record.items() if guid and count > 1}
        prior_output = [
            row for row in prior_output if row.get("source_guid") not in answered_again
        ]
        logger.info(
            "Action '%s': using %d checkpointed records for carry-forward",
            action_name,
            len(prior_output),
        )
        if asked := answered_again & carry_ids:
            logger.info(
                "Action '%s': %d checkpointed record(s) answered with several rows "
                "will be answered again",
                action_name,
                len(asked),
            )

    # Walked in stored order rather than over `carry_ids`, which is a set: these
    # rows are written straight back into the file they came from, so iterating the
    # set would reshuffle rows nobody asked this run to touch.
    #
    # Still one row per identity, and still the last of them: several stored rows can
    # share a source_guid, and the mapping this replaced kept whichever came last.
    # Which of them ought to survive a rewrite is 615's question, not this one, so the
    # answer is left exactly where it was.
    inputs_carried = frozenset(produced_by) & carry_ids
    rows = [
        (index, rid, frozenset(record.get("producer_source_guids") or ()))
        for index, record in enumerate(prior_output)
        if (rid := record.get("source_guid"))
    ]
    rewritten = frozenset(rewriting)
    # A row naming a carried input and anything else — reprocessed, gone, or re-identified
    # — can be neither carried nor rebuilt. Read off every stored row, guid-less included.
    straddles = any(
        (producers := frozenset(record.get("producer_source_guids") or ()))
        and producers & inputs_carried
        and not producers <= inputs_carried
        for record in prior_output
    )

    chosen: dict[str, int] = {}
    produced_indices: set[int] = set()
    producers_found: set[str] = set()
    for index, rid, producers in rows:
        # Both routes refuse a row the run is writing under, or the carried copy lands
        # beside the run's own and the identity is stored twice (#1082). The rule is the
        # row's, not the route's: nothing reaches it here today, and something may.
        if rid in carry_ids and rid not in rewritten:
            chosen[rid] = index
        # An action minting an identity per row holds none carrying its input's, so the
        # rows it produced are the only place that input is named.
        if producers and not straddles and producers <= inputs_carried and rid not in rewritten:
            produced_indices.add(index)
            producers_found |= producers
    # Indices, so a row matched both ways is written once and keeps its place. Then one
    # row per identity: a producer can name two rows sharing a guid, and both would
    # write a duplicate.
    last_for_guid: dict[str, int] = {}
    for index in sorted(set(chosen.values()) | produced_indices):
        last_for_guid[prior_output[index]["source_guid"]] = index
    found: list[dict[str, Any]] = [prior_output[index] for index in sorted(last_for_guid.values())]
    missing: set[str] = carry_ids - set(chosen) - producers_found
    if not_found := missing - answered_again:
        logger.warning(
            "Action '%s': %d carry-forward records not found in prior output — will reprocess",
            action_name,
            len(not_found),
        )

    return found, missing
