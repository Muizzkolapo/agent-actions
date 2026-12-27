"""The metric table of two runs of one action: what moved, by how much, and by chance or not.

Each metric gets one value for each pair of records (``diff.compare`` pairs them), a
paired test, and a place in a ``ComparisonReport``, the versioned JSON every renderer reads.
"""

from __future__ import annotations

import copy
import difflib
import json
import logging
import math
import statistics as plain
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Any

import numpy as np

from agent_actions.traces import statistics as stats
from agent_actions.traces.diff import Pair
from agent_actions.traces.query import ANSWERED, answer_state
from agent_actions.traces.user_metrics import UserMetric

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MIN_PAIRS = 20
ALPHA = 0.05
CORRECTION = "benjamini-hochberg"
# A text field is a label when it has at most this many distinct values across both runs,
# each a short word or phrase on one line; free text is measured by its length.
LABEL_LIMIT = 10
LABEL_LENGTH = 40
# The most pairs whose text similarity a text metric's median_similarity reads.
SIMILARITY_SAMPLE = 500

BOOLEAN = "boolean"
LABEL = "label"
NUMBER = "number"
TEXT = "text"

# Which way is good. A metric with no direction is reported as up or down, never fails.
HIGHER_IS_BETTER = "higher_is_better"
LOWER_IS_BETTER = "lower_is_better"
NO_DIRECTION = "none"
DIRECTIONS = {"answer.empty": LOWER_IS_BETTER, "answer.parse_error": LOWER_IS_BETTER}
RULES = "rule."
# rule.all: every error rule passed. A rule with this id has no metric of its own.
ALL_RULES = "all"

# Writers attach the record's expect: verdict to its answer under this key.
VERDICT_KEY = "expect"

# Non-inferiority: is a change in the bad direction smaller than the margin?
NON_INFERIOR = "non-inferior"
INFERIOR = "inferior"
INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class MetricSettings:
    """What a ``compare:`` entry sets for one metric; ``None`` keeps the default."""

    direction: str | None = None
    margin: float | None = None
    kind: str | None = None


@dataclass(frozen=True)
class CompareSettings:
    """How a comparison runs: the ``compare:`` block and the schema's field kinds, as data.

    ``metrics`` and ``exclude`` are keyed by full metric name (see ``metric_names.metric_name``);
    ``kinds`` maps a field to the kind its schema declares.
    """

    exclude: frozenset[str] = frozenset()
    metrics: dict[str, MetricSettings] = field(default_factory=dict)
    margin: float | None = None
    alpha: float = ALPHA
    min_pairs: int = MIN_PAIRS
    correction: str = CORRECTION
    kinds: dict[str, str] = field(default_factory=dict)
    # The @compare_metric metrics the action names, by full name (metric.<name>).
    user_metrics: dict[str, UserMetric] = field(default_factory=dict)

    def kind_of(self, field_name: str) -> str | None:
        own = self.metrics.get(f"field.{field_name}")
        return (own.kind if own else None) or self.kinds.get(field_name)


@dataclass(frozen=True)
class Metric:
    """One row of the table.

    ``a`` and ``b`` summarize each run: a rate for a boolean, a mean for a number or a
    text length, the most common value for a label. ``note`` says why a metric of enough
    pairs in all has no test: too few pairs hold a value on both sides. ``change`` names a
    significant change: better or worse with a direction, else up or down. ``verdict`` is
    the non-inferiority verdict against the report's margin, for a rate with a direction.
    """

    name: str
    kind: str
    description: str
    pairs: int
    changed: float
    a: Any
    b: Any
    effect: float
    effect_name: str
    interval: tuple[float, float] | None = None
    p: float | None = None
    p_corrected: float | None = None
    significant: bool = False
    detail: dict[str, Any] = field(default_factory=dict)
    note: str | None = None
    direction: str = NO_DIRECTION
    change: str | None = None
    verdict: str | None = None
    pairs_to_decide: int | None = None


@dataclass(frozen=True)
class ComparisonReport:
    action: str
    a: dict[str, str | None]
    b: dict[str, str | None]
    pairs: int
    metrics: list[Metric]
    skipped: list[dict[str, str]]
    schema_version: int = SCHEMA_VERSION
    min_pairs: int = MIN_PAIRS
    alpha: float = ALPHA
    correction: str = CORRECTION
    resamples: int = stats.RESAMPLES
    seed: int = stats.SEED
    margin: float | None = None
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """The report as plain JSON types, as a renderer or a CI script reads it."""
        document: dict[str, Any] = json.loads(json.dumps(asdict(self), allow_nan=False))
        return document


@dataclass(frozen=True)
class _Side:
    """What one trace's answer gives the metrics."""

    empty: bool
    parse_error: bool
    length: int
    fields: dict[str, Any]
    # An answer of several objects (one call, several records): its fields are not measured.
    several: bool = False
    # Each rule's outcome by id ({"passed", "skipped", "definition_hash", ...}), and whether
    # every error rule passed; empty and None when the answer carries no verdict.
    rules: dict[str, dict[str, Any]] = field(default_factory=dict)
    overall_pass: bool | None = None
    # What a @compare_metric function gets: the parsed answer (no verdict) and context.
    answer: Any = None
    # The stored context as text: parsed only for a @compare_metric that reads it.
    context_text: str | None = None

    def context(self) -> Any:
        if not self.context_text:
            return None
        try:
            return json.loads(self.context_text)
        except (ValueError, RecursionError):
            return self.context_text


def build_report(
    action: str,
    a: tuple[str, str | None],
    b: tuple[str, str | None],
    pairs: list[Pair],
    margin: float | None = None,
    settings: CompareSettings | None = None,
) -> ComparisonReport:
    """The metrics of the pairs found in both runs, tested, corrected and ranked.

    ``margin`` (in points of a rate: 0.03 is 3 points) gives each rate with a direction a
    non-inferiority verdict; given, it wins over ``settings.margin``.
    """
    settings = settings or CompareSettings()
    if margin is not None:
        settings = replace(settings, margin=margin)
    least = settings.min_pairs
    both = [(_side(pair.a), _side(pair.b)) for pair in pairs if pair.a and pair.b]
    metrics: list[Metric] = []
    skipped: list[dict[str, str]] = []
    if both:
        metrics.append(
            _boolean("answer.empty", "Answers with no words, or no response", both, _empty, least)
        )
        metrics.append(
            _boolean(
                "answer.parse_error",
                "Answers the model wrote that could not be read as JSON",
                both,
                _broken,
                least,
            )
        )
        metrics.append(
            _number(
                "answer.length",
                "Answer length in characters",
                [(left.length, right.length) for left, right in both],
                least,
            )
        )
        metrics.extend(_rule_metrics(both, least))
        if any(ALL_RULES in side.rules for pair in both for side in pair):
            skipped.append(
                {
                    "name": f"rule {ALL_RULES}",
                    "reason": f"its id is the name of {RULES}{ALL_RULES}, every rule passed: "
                    "give the rule another id to compare it",
                }
            )
        for name in _field_names(both):
            if f"field.{name}" in settings.exclude:
                skipped.append({"name": f"field.{name}", "reason": "left out by compare.exclude"})
                continue
            metric, reason = _field_metric(name, both, settings)
            if metric is not None:
                metrics.append(metric)
            else:
                skipped.append({"name": f"field.{name}", "reason": reason})
        for full, user in settings.user_metrics.items():
            if full in settings.exclude:
                continue
            metric, reason = _user_metric(full, user, both, least)
            if metric is not None:
                metrics.append(metric)
            else:
                skipped.append({"name": full, "reason": reason})
        several = sum(side.several for pair in both for side in pair)
        if several:
            skipped.append(
                {
                    "name": "fields of answers with several objects",
                    "reason": f"{several} answers are lists of several objects, whose fields "
                    "have no automatic metric",
                }
            )
    left_out = [metric.name for metric in metrics if metric.name in settings.exclude]
    metrics = [metric for metric in metrics if metric.name not in settings.exclude]
    skipped += [{"name": name, "reason": "left out by compare.exclude"} for name in left_out]
    if len(both) >= least:
        metrics = [
            replace(
                metric,
                note=f"{metric.pairs} pairs hold a value on both sides; a test needs {least}",
            )
            if metric.pairs < least
            else metric
            for metric in metrics
        ]
    judged = []
    for metric in _corrected(metrics, settings.alpha, settings.correction):
        own = settings.metrics.get(metric.name) or MetricSettings()
        defined = settings.user_metrics.get(metric.name)
        direction = own.direction or (defined.direction if defined else _direction(metric.name))
        if metric.kind == LABEL and direction != NO_DIRECTION:
            # A label's distance is never below 0: it has no good or bad way to move.
            metric = replace(metric, detail={**metric.detail, "direction_ignored": True})
            direction = NO_DIRECTION
        metric = replace(metric, direction=direction)
        # The default margin is in points of a rate; a number takes one of its own.
        default = settings.margin if metric.kind == BOOLEAN else None
        judged.append(_judged(metric, own.margin if own.margin is not None else default))
    note = None
    if len(both) < least:
        note = (
            f"{len(both)} pairs: too few for a test (at least {least}). "
            "The effects are shown without intervals or p-values"
        )
    return ComparisonReport(
        action=action,
        a={"name": a[0], "label": a[1]},
        b={"name": b[0], "label": b[1]},
        pairs=len(both),
        metrics=judged,
        skipped=skipped,
        min_pairs=least,
        alpha=settings.alpha,
        correction=settings.correction,
        note=note,
        margin=settings.margin,
    )


def _side(trace: dict[str, Any] | None) -> _Side:
    assert trace is not None
    text = trace.get("response_text")
    value: Any = None
    decoded = False
    if text is not None:
        try:
            value = json.loads(text)
            decoded = True
        except (ValueError, RecursionError):
            logger.debug(
                "Answer of %s is not JSON; it counts as a parse error", trace.get("record_id")
            )
    items = value if isinstance(value, list) else [value]
    # A provider stores an answer it could not parse as {"raw_response", "_parse_error"};
    # with no raw text the model wrote nothing, which is an empty answer, not a parse error.
    unread = [item for item in items if isinstance(item, dict) and "_parse_error" in item]
    wrote = any(str(item.get("raw_response") or "").strip() for item in unread)
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    truncated = isinstance(value, dict) and value.get("__truncated__") is True
    readable = isinstance(value, dict) and not truncated and not unread
    fields = dict(value) if readable else {}
    verdict = fields.get(VERDICT_KEY)
    rules: dict[str, dict[str, Any]] = {}
    overall_pass = None
    if isinstance(verdict, dict) and "overall_pass" in verdict:
        del fields[VERDICT_KEY]
        overall_pass = bool(verdict["overall_pass"])
        rules = {
            str(outcome["id"]): outcome
            for outcome in verdict.get("outcomes") or []
            if isinstance(outcome, dict) and "id" in outcome
        }
    length = trace.get("response_length")
    return _Side(
        # A verdict is metadata: an answer that holds nothing else is empty.
        empty=(bool(unread) and not wrote)
        or answer_state(trace) != ANSWERED
        or (overall_pass is not None and not fields),
        parse_error=wrote or (text is not None and not decoded),
        length=int(length) if length is not None else len(text or ""),
        fields=fields,
        several=isinstance(value, list) and sum(isinstance(i, dict) for i in value) > 1,
        rules=rules,
        overall_pass=overall_pass,
        answer=fields if readable else value,
        context_text=trace.get("llm_context"),
    )


def _direction(name: str) -> str:
    if name.startswith(RULES):
        return HIGHER_IS_BETTER
    return DIRECTIONS.get(name, NO_DIRECTION)


def _rule_metrics(both: list[tuple[_Side, _Side]], least: int) -> list[Metric]:
    """``rule.all`` (every error rule passed) and one pass rate for each expect: rule.

    A pair counts for a rule when both answers checked it; a rule skipped on either side
    (it could not be checked) leaves that pair out.
    """
    metrics = []
    verdicts = [(left, right) for left, right in both if left.overall_pass is not None]
    verdicts = [(left, right) for left, right in verdicts if right.overall_pass is not None]
    if verdicts:
        metrics.append(
            _boolean(
                f"{RULES}{ALL_RULES}",
                "Records that passed every error rule",
                [(left.overall_pass, right.overall_pass) for left, right in verdicts],
                bool,
                least,
            )
        )
    ids: dict[str, None] = {}
    for left, right in verdicts:
        ids.update(dict.fromkeys(left.rules))
        ids.update(dict.fromkeys(right.rules))
    # A rule named ALL_RULES would take the name of rule.all; build_report skips it.
    ids.pop(ALL_RULES, None)
    for rule in ids:
        checked = [
            (left.rules[rule], right.rules[rule])
            for left, right in verdicts
            if _checked(left.rules.get(rule)) and _checked(right.rules.get(rule))
        ]
        if not checked:
            continue
        first = checked[0][0]
        metric = _boolean(
            f"{RULES}{rule}",
            f"Rule {rule} ({first.get('type', '?')}, {first.get('severity', '?')})",
            [(bool(left["passed"]), bool(right["passed"])) for left, right in checked],
            bool,
            least,
        )
        hashes = {outcome.get("definition_hash") for pair in checked for outcome in pair} - {None}
        if len(hashes) > 1:
            metric = replace(metric, detail={**metric.detail, "definition_changed": True})
        metrics.append(metric)
    return metrics


def _checked(outcome: dict[str, Any] | None) -> bool:
    return outcome is not None and not (outcome.get("skipped") and not outcome.get("passed"))


def _empty(side: _Side) -> bool:
    return side.empty


def _broken(side: _Side) -> bool:
    return side.parse_error


def _field_names(both: list[tuple[_Side, _Side]]) -> list[str]:
    names: dict[str, None] = {}
    for left, right in both:
        names.update(dict.fromkeys(left.fields))
        names.update(dict.fromkeys(right.fields))
    return list(names)


def _field_metric(
    name: str, both: list[tuple[_Side, _Side]], settings: CompareSettings
) -> tuple[Metric | None, str]:
    values = [
        (left.fields[name], right.fields[name])
        for left, right in both
        if _measurable(left.fields.get(name)) and _measurable(right.fields.get(name))
    ]
    if not values:
        return None, "no pair has a value on both sides"
    seen = [value for pair in values for value in pair]
    description = f"Field {name}"
    full = f"field.{name}"
    least = settings.min_pairs
    declared = settings.kind_of(name)
    kind = declared or _inferred_kind(seen)
    if kind is None:
        if any(isinstance(value, dict | list) for value in seen):
            return None, "holds lists or objects, which have no automatic metric"
        return None, "holds values of more than one type"
    if not all(_fits(value, kind) for value in seen):
        return None, f"declared {kind}, but holds values that are not"
    return _of_kind(full, description, values, kind, least)


def _of_kind(
    full: str, description: str, values: list[tuple[Any, Any]], kind: str, least: int
) -> tuple[Metric | None, str]:
    if kind == BOOLEAN:
        return _boolean(full, description, values, bool, least), ""
    if kind == NUMBER:
        metric = _number(full, description, values, least)
        if not _finite(metric):
            return None, "its values are too large to compare"
        return metric, ""
    if kind == LABEL:
        # An enum of numbers is a label too; its values are coded as text.
        labels = [(str(left), str(right)) for left, right in values]
        return _label(full, description, labels, least), ""
    return _text(full, description, values, least), ""


def _user_metric(
    full: str, user: UserMetric, both: list[tuple[_Side, _Side]], least: int
) -> tuple[Metric | None, str]:
    """A @compare_metric metric: its function scores each side of each pair.

    A pair where the function raises, or returns no value, is left out; the count of
    errors is in ``detail`` and the first one names what went wrong.
    """
    values: list[tuple[Any, Any]] = []
    errors = 0
    first_error = ""
    for left, right in both:
        try:
            scored = tuple(user.measure(_metric_record(side)) for side in (left, right))
        except Exception as e:
            errors += 1
            first_error = first_error or f"{type(e).__name__}: {e}"
            continue
        if all(_measurable(value) for value in scored):
            values.append((scored[0], scored[1]))
    if not values:
        if errors:
            return None, f"it raised in {errors} pairs, first: {first_error}"
        return None, "it returned no value in any pair"
    if not all(_fits(value, user.kind) for pair in values for value in pair):
        return None, f"it is a {user.kind} metric, but returned values that are not"
    metric, reason = _of_kind(full, user.description, values, user.kind, least)
    if metric is not None and errors:
        detail = {**metric.detail, "errors": errors, "first_error": first_error}
        metric = replace(metric, detail=detail)
    return metric, reason


def _metric_record(side: _Side) -> dict[str, Any]:
    """What a @compare_metric function gets, as its own copy: a function that changes
    its record changes no other's. A context too deep to copy reaches it as its text,
    as one too deep to parse does."""
    try:
        return copy.deepcopy({"answer": side.answer, "context": side.context()})
    except RecursionError:
        return {"answer": copy.deepcopy(side.answer), "context": side.context_text}


def _inferred_kind(seen: list[Any]) -> str | None:
    """The kind the values show, where no schema or compare: entry declares one."""
    if all(isinstance(value, bool) for value in seen):
        return BOOLEAN
    if all(_fits(value, NUMBER) for value in seen):
        return NUMBER
    if all(isinstance(value, str) for value in seen):
        short = all(len(value) <= LABEL_LENGTH and "\n" not in value for value in seen)
        return LABEL if short and len(set(seen)) <= LABEL_LIMIT else TEXT
    return None


def _fits(value: Any, kind: str) -> bool:
    if kind == BOOLEAN:
        return isinstance(value, bool)
    if kind == NUMBER:
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind == LABEL:
        return isinstance(value, str | int | float | bool)
    return isinstance(value, str)


def _measurable(value: Any) -> bool:
    """A value a metric can use: present, and a number only when it is a finite float."""
    if value is None:
        return False
    if isinstance(value, int | float) and not isinstance(value, bool):
        try:
            return math.isfinite(float(value))
        except OverflowError:
            return False
    return True


def _boolean(
    name: str,
    description: str,
    pairs: list[tuple[Any, Any]],
    value: Callable[[Any], bool],
    least: int,
) -> Metric:
    a = np.array([value(left) for left, _ in pairs], dtype=float)
    b = np.array([value(right) for _, right in pairs], dtype=float)
    p = stats.mcnemar(a.astype(bool).tolist(), b.astype(bool).tolist())
    interval = _interval(b - a, name, least)
    return Metric(
        name=name,
        kind=BOOLEAN,
        description=description,
        pairs=len(a),
        changed=float((a != b).mean()),
        a=float(a.mean()),
        b=float(b.mean()),
        effect=float(b.mean() - a.mean()),
        effect_name="change in rate (B - A)",
        interval=interval,
        p=p if interval else None,
    )


def _number(name: str, description: str, pairs: list[tuple[float, float]], least: int) -> Metric:
    a = np.array([left for left, _ in pairs], dtype=float)
    b = np.array([right for _, right in pairs], dtype=float)
    # Values near the float limit overflow to inf here; the caller skips such a metric.
    with np.errstate(over="ignore", invalid="ignore"):
        differences = b - a
        interval = _interval(differences, name, least)
        return Metric(
            name=name,
            kind=NUMBER,
            description=description,
            pairs=len(a),
            changed=float((differences != 0).mean()),
            a=float(a.mean()),
            b=float(b.mean()),
            effect=float(differences.mean()),
            effect_name="mean change (B - A)",
            interval=interval,
            p=stats.sign_flip(differences, stats.generator(name)) if interval else None,
            detail={"median_change": float(np.median(differences))},
        )


def _label(name: str, description: str, pairs: list[tuple[str, str]], least: int) -> Metric:
    labels = sorted({value for pair in pairs for value in pair})
    code = {label: index for index, label in enumerate(labels)}
    a = np.array([code[left] for left, _ in pairs])
    b = np.array([code[right] for _, right in pairs])
    # No interval: the distance is never below 0, so a bootstrap interval would leave out
    # 0 even for a chance change. The permutation test alone says whether it is real.
    tested = len(a) >= least
    return Metric(
        name=name,
        kind=LABEL,
        description=description,
        pairs=len(a),
        changed=float((a != b).mean()),
        a=_most_common([left for left, _ in pairs]),
        b=_most_common([right for _, right in pairs]),
        effect=float(stats.distribution_distance(a[None, :], b[None, :])[0]),
        effect_name="distance between the label shares (0 to 1)",
        p=stats.label_permutation(a, b, stats.generator(name)) if tested else None,
        detail={
            "a": {label: int((a == code[label]).sum()) for label in labels},
            "b": {label: int((b == code[label]).sum()) for label in labels},
        },
    )


def _text(name: str, description: str, pairs: list[tuple[str, str]], least: int) -> Metric:
    metric = _number(name, description, [(len(left), len(right)) for left, right in pairs], least)
    # difflib is the cost of a text metric; past SIMILARITY_SAMPLE pairs the median is
    # taken over a seeded sample, from a generator of its own so the tests' draws keep.
    chosen = pairs
    if len(pairs) > SIMILARITY_SAMPLE:
        rng = stats.generator(f"{name}#similarity")
        chosen = [pairs[i] for i in rng.choice(len(pairs), SIMILARITY_SAMPLE, replace=False)]
    similarity = [
        1.0 if left == right else difflib.SequenceMatcher(None, left, right).ratio()
        for left, right in chosen
    ]
    return replace(
        metric,
        kind=TEXT,
        changed=sum(left != right for left, right in pairs) / len(pairs),
        effect_name="mean length change in characters (B - A)",
        detail={**metric.detail, "median_similarity": plain.median(similarity)},
    )


def _interval(differences: np.ndarray, name: str, least: int) -> tuple[float, float] | None:
    """The bootstrap interval of the mean change, B - A, of each pair."""
    if len(differences) < least:
        return None
    return stats.bootstrap_mean(differences, stats.generator(name))


def _finite(metric: Metric) -> bool:
    numbers = [metric.a, metric.b, metric.effect, *(metric.interval or ())]
    return all(isinstance(n, int | float) and math.isfinite(n) for n in numbers)


def _most_common(values: list[str]) -> str:
    return max(sorted(set(values)), key=values.count)


def _judged(metric: Metric, margin: float | None) -> Metric:
    """Name a significant change, and give a metric with a direction and a margin its verdict."""
    up = metric.effect > 0
    change = None
    if metric.significant:
        if metric.direction == NO_DIRECTION:
            change = "up" if up else "down"
        else:
            change = "better" if up == (metric.direction == HIGHER_IS_BETTER) else "worse"
    if margin is None or metric.direction == NO_DIRECTION or metric.interval is None:
        return replace(metric, change=change)
    # Turn the effect so that a positive change is good, then compare it with -margin.
    sign = 1 if metric.direction == HIGHER_IS_BETTER else -1
    low, high = sorted((sign * metric.interval[0], sign * metric.interval[1]))
    if low > -margin:
        return replace(metric, change=change, verdict=NON_INFERIOR)
    if high < -margin:
        return replace(metric, change=change, verdict=INFERIOR)
    # The interval narrows with the square root of the pairs: about this many decide it.
    gap = abs(sign * metric.effect + margin)
    needed = math.ceil(metric.pairs * ((high - low) / 2 / gap) ** 2) if gap else None
    return replace(metric, change=change, verdict=INCONCLUSIVE, pairs_to_decide=needed)


def _corrected(metrics: list[Metric], alpha: float, correction: str) -> list[Metric]:
    """Correct the p-values for the number of metrics, then rank them.

    The tested metrics come first, by corrected p-value, then the untested in their order.
    """
    tested = [metric for metric in metrics if metric.p is not None]
    p_values = [metric.p for metric in tested if metric.p is not None]
    corrected = (
        stats.holm(p_values) if correction == "holm" else stats.benjamini_hochberg(p_values)
    )
    ranked = sorted(
        (
            replace(metric, p_corrected=value, significant=value < alpha)
            for metric, value in zip(tested, corrected, strict=True)
        ),
        key=lambda metric: (metric.p_corrected, metric.name),
    )
    return ranked + [metric for metric in metrics if metric.p is None]


# The changed records of one metric that a renderer lists; the largest changes come first.
CHANGED_LIMIT = 200


class UnknownMetricError(ValueError):
    """The report of these runs has no metric of that name."""


@dataclass(frozen=True)
class ChangedRecord:
    source: str
    a: Any
    b: Any


@dataclass(frozen=True)
class ChangedRecords:
    """The records whose value of one metric differs between the runs.

    ``pairs`` and ``changed`` count the pairs as the report's metric does; ``records``
    holds the first ``CHANGED_LIMIT`` changed ones, the largest number change first.
    """

    metric: str
    kind: str
    pairs: int
    changed: int
    records: list[ChangedRecord]

    def as_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = json.loads(json.dumps(asdict(self), allow_nan=False))
        return document


def changed_records(
    pairs: list[Pair],
    name: str,
    settings: CompareSettings | None = None,
    limit: int = CHANGED_LIMIT,
) -> ChangedRecords:
    """The records behind one row of ``build_report``: each pair whose value of ``name`` moved.

    Raises ``UnknownMetricError`` for a name the report of these pairs has no metric for.
    """
    settings = settings or CompareSettings()
    if name in settings.exclude:
        raise UnknownMetricError(f"{name} is left out by compare.exclude")
    found = [pair for pair in pairs if pair.a and pair.b]
    both = [(_side(pair.a), _side(pair.b)) for pair in found]
    values, kind = _metric_values(name, both, settings)
    same = (lambda a, b: str(a) == str(b)) if kind == LABEL else (lambda a, b: a == b)
    moved = [(index, a, b) for index, a, b in values if not same(a, b)]
    if kind == NUMBER:
        moved.sort(key=lambda entry: -abs(float(entry[2]) - float(entry[1])))
    return ChangedRecords(
        metric=name,
        kind=kind,
        pairs=len(values),
        changed=len(moved),
        records=[ChangedRecord(found[index].source, a, b) for index, a, b in moved[:limit]],
    )


def _metric_values(
    name: str, both: list[tuple[_Side, _Side]], settings: CompareSettings
) -> tuple[list[tuple[int, Any, Any]], str]:
    """Each pair's value of the metric ``name`` (pair index, A, B), and the metric's kind."""
    indexed = list(enumerate(both))
    if name == "answer.empty":
        return [(i, left.empty, right.empty) for i, (left, right) in indexed], BOOLEAN
    if name == "answer.parse_error":
        return [(i, left.parse_error, right.parse_error) for i, (left, right) in indexed], BOOLEAN
    if name == "answer.length":
        return [(i, left.length, right.length) for i, (left, right) in indexed], NUMBER
    verdicts = [
        (i, left, right)
        for i, (left, right) in indexed
        if left.overall_pass is not None and right.overall_pass is not None
    ]
    if name == f"{RULES}{ALL_RULES}" and verdicts:
        return [(i, left.overall_pass, right.overall_pass) for i, left, right in verdicts], BOOLEAN
    if name.startswith(RULES) and name != f"{RULES}{ALL_RULES}":
        rule = name[len(RULES) :]
        checked = [
            (i, bool(left.rules[rule]["passed"]), bool(right.rules[rule]["passed"]))
            for i, left, right in verdicts
            if _checked(left.rules.get(rule)) and _checked(right.rules.get(rule))
        ]
        if checked:
            return checked, BOOLEAN
    if name.startswith("field."):
        field_name = name[len("field.") :]
        values = [
            (i, left.fields[field_name], right.fields[field_name])
            for i, (left, right) in indexed
            if _measurable(left.fields.get(field_name))
            and _measurable(right.fields.get(field_name))
        ]
        seen = [value for _, a, b in values for value in (a, b)]
        kind = settings.kind_of(field_name) or _inferred_kind(seen)
        if values and kind is not None and all(_fits(value, kind) for value in seen):
            return values, kind
    user = settings.user_metrics.get(name)
    if user is not None:
        scored: list[tuple[int, Any, Any]] = []
        for i, (left, right) in indexed:
            try:
                a, b = (
                    user.measure(copy.deepcopy({"answer": side.answer, "context": side.context()}))
                    for side in (left, right)
                )
            except Exception:
                logger.debug("Metric %s raised on pair %d", name, i, exc_info=True)
                continue
            if _measurable(a) and _measurable(b):
                scored.append((i, a, b))
        if scored and all(_fits(value, user.kind) for _, a, b in scored for value in (a, b)):
            return scored, user.kind
    raise UnknownMetricError(f"The comparison has no metric {name}")
