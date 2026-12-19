"""Score an action's answers from what a run stored: its ``expect:`` verdicts and gold labels.

Only error-level rules count: a ``warn`` or ``info`` rule never gates a record, so a
prompt is not tuned toward it. A record that was asked for and has no answer fails
every rule and every gold field, so a prompt that breaks some calls never scores
higher by losing them.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from agent_actions.storage.backend import StorageBackend

VERDICT_KEY = "expect"
NO_ANSWER_RULE = "no_answer"
_PAGE = 500


@dataclass(frozen=True)
class RecordScore:
    record_id: str
    key: str
    answer: dict[str, Any] | None
    failed: tuple[tuple[str, str], ...]
    rules_passed: int
    rules_total: int
    gold_misses: Mapping[str, tuple[Any, Any]] = field(default_factory=dict)
    gold_checked: int = 0

    @property
    def clean(self) -> bool:
        return not self.failed and not self.gold_misses


@dataclass(frozen=True)
class Score:
    records: tuple[RecordScore, ...]
    with_gold: bool

    @property
    def rule_rate(self) -> float:
        total = sum(r.rules_total for r in self.records)
        return sum(r.rules_passed for r in self.records) / total if total else 0.0

    @property
    def gold_rate(self) -> float | None:
        if not self.with_gold:
            return None
        checked = sum(r.gold_checked for r in self.records)
        missed = sum(len(r.gold_misses) for r in self.records)
        return 1 - missed / checked if checked else None

    @property
    def value(self) -> float:
        gold = self.gold_rate
        value = (self.rule_rate + gold) / 2 if gold is not None else self.rule_rate
        # Two equal scores summed from different rates can differ in the last bit.
        return round(value, 9)

    def summary(self) -> dict[str, Any]:
        gold = self.gold_rate
        return {
            "score": round(self.value, 3),
            "rules": round(self.rule_rate, 3),
            "gold": None if gold is None else round(gold, 3),
            "clean_records": sum(1 for r in self.records if r.clean),
            "records": len(self.records),
        }


def stored_rows(backend: StorageBackend, action: str) -> Iterator[dict[str, Any]]:
    """Every row *action* stored, file by file, as ``agac records`` reads them."""
    offset = 0
    while True:
        page = backend.preview_target(action, limit=_PAGE, offset=offset)
        if page.get("error"):
            raise ValueError(page["error"])
        if not page["records"]:
            return
        yield from page["records"]
        offset += len(page["records"])


def answered_rows(rows: Iterable[dict[str, Any]], action: str) -> dict[str, dict[str, Any]]:
    """The rows that hold an answer of *action*, by record id (``source_guid``)."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        guid = row.get("source_guid")
        content = row.get("content")
        if not guid or not isinstance(content, dict):
            continue
        if isinstance(content.get(action), dict):
            found.setdefault(str(guid), row)
    return found


def record_key(row: Mapping[str, Any] | None, guid: str, key_field: str) -> str:
    """How a person names the record: its ``source.<key_field>`` value, else its id."""
    content = (row or {}).get("content")
    source = content.get("source") if isinstance(content, dict) else None
    if isinstance(source, dict) and source.get(key_field) not in (None, ""):
        return str(source[key_field])
    return guid


def error_outcomes(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The error-level rule outcomes an answer's verdict holds, skipped ones left out."""
    verdict = answer.get(VERDICT_KEY)
    if not isinstance(verdict, dict):
        return []
    return [
        outcome
        for outcome in verdict.get("outcomes") or []
        if isinstance(outcome, dict)
        and not outcome.get("skipped")
        and outcome.get("severity", "error") == "error"
    ]


def score_records(
    rows: Iterable[dict[str, Any]],
    action: str,
    record_ids: Sequence[str],
    rule_count: int,
    *,
    gold: Mapping[str, Mapping[str, Any]] | None = None,
    key_field: str = "id",
) -> Score:
    """Score the answers of *record_ids* among *rows*; one with no answer fails everything.

    *rule_count* is how many error-level rules a record is checked against when it has
    no verdict to count them from. *gold* maps a record's key (its ``source.<key_field>``,
    else its id) to the field values it should get.
    """
    answered = answered_rows(rows, action)
    gold = gold or {}
    scored = []
    for guid in dict.fromkeys(record_ids):
        row = answered.get(guid)
        key = record_key(row, guid, key_field)
        want = dict(gold.get(key) or gold.get(guid) or {})
        if row is None:
            missing = RecordScore(
                guid,
                key,
                None,
                ((NO_ANSWER_RULE, "the run stored no answer for this record"),),
                0,
                max(rule_count, 1),
                {name: (None, value) for name, value in want.items()},
                len(want),
            )
            scored.append(missing)
            continue
        answer = {k: v for k, v in row["content"][action].items() if k != VERDICT_KEY}
        outcomes = error_outcomes(row["content"][action])
        failed = tuple(
            (str(o.get("id")), str(o.get("detail") or "")) for o in outcomes if not o.get("passed")
        )
        misses = {name: (answer.get(name), value) for name, value in want.items()}
        misses = {name: pair for name, pair in misses.items() if pair[0] != pair[1]}
        scored.append(
            RecordScore(
                guid,
                key,
                answer,
                failed,
                len(outcomes) - len(failed),
                len(outcomes),
                misses,
                len(want),
            )
        )
    return Score(tuple(scored), with_gold=bool(gold))
