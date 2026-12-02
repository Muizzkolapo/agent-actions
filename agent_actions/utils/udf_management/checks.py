"""Check tools agac ships: FILE tools that measure one field across all the records of a file.

Each record keeps its identity and gets the check's output (``CHECK_OUTPUT_FIELDS``). When
the measured value is outside its limit, ``on_fail: fail`` (the default) raises, so the
records of the file fail and the actions after the check do not run on them;
``on_fail: warn`` logs a warning and writes ``passed: false``.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any, Literal

from agent_actions.errors import ConfigurationError

logger = logging.getLogger(__name__)

OnFail = Literal["fail", "warn"]

# Each record's output of a check: whether the file passed, the measured value and its limit.
CHECK_OUTPUT_FIELDS: list[dict[str, Any]] = [
    {"id": "passed", "type": "boolean", "required": True},
    {"id": "value", "type": "number", "required": True},
    {"id": "limit", "type": "number", "required": True},
]

DISTINCT = "agac.check_distinct"
DISTRIBUTION = "agac.check_distribution"
LENGTH_SPREAD = "agac.check_length_spread"

# Each check's numeric args: (lowest, highest or None).
_BOUNDS: dict[str, dict[str, tuple[float, float | None]]] = {
    DISTINCT: {"min_ratio": (0, 1), "first_words": (1, None)},
    DISTRIBUTION: {"max_share": (0, 1)},
    LENGTH_SPREAD: {"max_ratio": (1, None)},
}
_CHOICES: dict[str, dict[str, tuple[str, ...]]] = {
    DISTINCT: {"on_fail": ("fail", "warn")},
    DISTRIBUTION: {"on_fail": ("fail", "warn")},
    LENGTH_SPREAD: {"on_fail": ("fail", "warn"), "unit": ("words", "chars")},
}


class CheckFailedError(Exception):
    """A check tool measured a value outside its limit."""


def args_problem(tool: str, args: Mapping[str, Any]) -> str | None:
    """What is wrong with the values of check *tool*'s *args*, or ``None``.

    Names and missing args are the signature check's; this checks the values it cannot.
    """
    field = args.get("field")
    if "field" in args and (not isinstance(field, str) or "." not in field.strip(".")):
        return f"'field' must be a field reference such as 'write.summary', not {field!r}"
    for name, (low, high) in _BOUNDS[tool].items():
        value = args.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            return f"'{name}' must be a number, not {value!r}"
        if name == "first_words" and not isinstance(value, int):
            return f"'first_words' must be a whole number, not {value!r}"
        if value < low or (high is not None and value > high):
            bound = f"between {low} and {high}" if high is not None else f"at least {low}"
            return f"'{name}' must be {bound}, not {value!r}"
    for name, allowed in _CHOICES[tool].items():
        if name in args and args[name] not in allowed:
            return f"'{name}' must be {' or '.join(repr(a) for a in allowed)}, not {args[name]!r}"
    return None


def unobserved_field(field: str, observe: list[str] | None) -> bool:
    """Whether a check action with *observe* is not handed the field *field* refers to."""
    if observe is None:
        return False  # With no observe, a FILE tool is handed every field.
    refs = [ref for ref in observe if isinstance(ref, str)]
    namespace = field.split(".", 1)[0]
    return field not in refs and f"{field}?" not in refs and f"{namespace}.*" not in refs


def _require_valid(tool: str, args: Mapping[str, Any]) -> None:
    problem = args_problem(tool, args)
    if problem:
        raise ConfigurationError(f"The check tool '{tool}': {problem}", context={"tool": tool})


def _values(data: Any, field: str, tool: str) -> list[Any]:
    """The value of the field *field* refers to in each item, under the key the item shows.

    The key is the reference itself when two observed fields share the field's name, else
    the field's name.
    """
    if not isinstance(data, list):
        raise ConfigurationError(
            f"The check tool '{tool}' reads the records of a file; set 'granularity: file'",
            context={"tool": tool},
        )
    candidates = [field, field.split(".", 1)[1]]
    values = []
    for index, item in enumerate(data):
        key = next((k for k in candidates if isinstance(item, dict) and k in item), None)
        if key is None:
            shown = sorted(item) if isinstance(item, dict) else []
            raise ConfigurationError(
                f"The check tool '{tool}': record {index} holds no '{field}'. Observe it "
                f"on the check action; the record holds {', '.join(shown) or 'no field'}.",
                context={"tool": tool, "field": field, "record_index": index},
            )
        values.append(item[key])
    return values


def _text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # 1 and 1.0 are one value.
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)


def _verdict(
    tool: str,
    field: str,
    data: list[Any],
    *,
    passed: bool,
    value: float,
    limit: float,
    measured: str,
    on_fail: str,
) -> Any:
    """Each record's output, or ``CheckFailedError`` when the check failed under ``fail``."""
    from agent_actions.utils.udf_management.registry import FileUDFResult

    message = f"{tool} on {field} over {len(data)} record(s): {measured}"
    if passed:
        logger.info("%s; passed", message)
    elif on_fail == "warn":
        logger.warning("%s; outside the limit (on_fail: warn)", message)
    else:
        raise CheckFailedError(f"{message}; outside the limit")
    output = {"passed": passed, "value": round(value, 4), "limit": limit}
    return FileUDFResult([{"source_index": i, "data": dict(output)} for i in range(len(data))])


def check_distinct(
    data: list[Any],
    *,
    field: str,
    min_ratio: float,
    first_words: int | None = None,
    on_fail: OnFail = "fail",
) -> Any:
    """Fail when too few records hold a distinct value of *field*.

    Text is compared without case or extra whitespace; *first_words* compares only that
    many leading words, which finds records that all open the same way.
    """
    _require_valid(
        DISTINCT,
        {"field": field, "min_ratio": min_ratio, "first_words": first_words, "on_fail": on_fail},
    )
    keys = []
    for value in _values(data, field, DISTINCT):
        words = _text(value).casefold().split()
        keys.append(" ".join(words[:first_words] if first_words else words))
    distinct = len(set(keys))
    ratio = distinct / len(keys) if keys else 1.0
    return _verdict(
        DISTINCT,
        field,
        data,
        passed=ratio >= min_ratio,
        value=ratio,
        limit=min_ratio,
        measured=f"{distinct} distinct value(s), ratio {ratio:.2f} (min_ratio {min_ratio})",
        on_fail=on_fail,
    )


def check_distribution(
    data: list[Any],
    *,
    field: str,
    max_share: float,
    on_fail: OnFail = "fail",
) -> Any:
    """Fail when one value of *field* is held by more than *max_share* of the records."""
    _require_valid(DISTRIBUTION, {"field": field, "max_share": max_share, "on_fail": on_fail})
    counts = Counter(_text(value) for value in _values(data, field, DISTRIBUTION))
    top, count = counts.most_common(1)[0] if counts else (None, 0)
    share = count / len(data) if data else 0.0
    return _verdict(
        DISTRIBUTION,
        field,
        data,
        passed=share <= max_share,
        value=share,
        limit=max_share,
        measured=f"the most common value {top!r} is {share:.2f} of them (max_share {max_share})",
        on_fail=on_fail,
    )


def check_length_spread(
    data: list[Any],
    *,
    field: str,
    max_ratio: float,
    unit: Literal["words", "chars"] = "words",
    on_fail: OnFail = "fail",
) -> Any:
    """Fail when the longest value of *field* is more than *max_ratio* times the shortest."""
    _require_valid(
        LENGTH_SPREAD,
        {"field": field, "max_ratio": max_ratio, "unit": unit, "on_fail": on_fail},
    )
    texts = [_text(value) for value in _values(data, field, LENGTH_SPREAD)]
    lengths = [len(t.split()) if unit == "words" else len(t) for t in texts]
    shortest, longest = (min(lengths), max(lengths)) if lengths else (0, 0)
    # An empty value counts as length 1, so the ratio stays a finite number.
    ratio = max(longest, 1) / max(shortest, 1)
    return _verdict(
        LENGTH_SPREAD,
        field,
        data,
        passed=ratio <= max_ratio,
        value=ratio,
        limit=max_ratio,
        measured=f"lengths {shortest} to {longest} {unit}, ratio {ratio:.2f} "
        f"(max_ratio {max_ratio})",
        on_fail=on_fail,
    )


CHECK_TOOLS: dict[str, Callable[..., Any]] = {
    DISTINCT: check_distinct,
    DISTRIBUTION: check_distribution,
    LENGTH_SPREAD: check_length_spread,
}
