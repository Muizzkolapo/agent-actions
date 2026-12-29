"""Random conditions on random records: the engine agrees with a small evaluator written from
`docs/reference/execution/guards.md`, and a condition written in another way gives the same.

A longer run: `AGAC_FUZZ=100 pytest tests/property` (see `tests/_support/fuzz.py`).
"""

import json
import re

from hypothesis import given
from hypothesis import strategies as st

from agent_actions.input.preprocessing.filtering.evaluator import GuardEvaluator
from agent_actions.validation.preflight.guard_validation import validate_guard_conditions
from tests._support.fuzz import examples

TEXTS = ["", " ", "a", "A", "ab", "5", "-1", "1.0", "true", "null", "it's", 'say "a"', "a\nb"]
TEXTS += ["a\\nb", "AND", "é", "e\u0301", "ß", "İ", "日本", "\U0001f600", "50%", "a_b", "[", ", "]
# A few values come often, so that a condition meets what it asks for.
text = (
    st.sampled_from(["a", "ab", "5"])
    | st.sampled_from(TEXTS)
    | st.text(alphabet="aAb5 _%\\'\"é\n", max_size=4)
)
number = st.sampled_from([1, 5]) | st.sampled_from(
    [0, 1, -1, 5, 9, 10, 2**53 + 1, 0.1, 5.0, -0.0, 1e-7, 1.5e300]
)
scalar = st.none() | st.booleans() | number | text
value = scalar | st.lists(scalar, max_size=3) | st.fixed_dictionaries({}, optional={"x": scalar})
# `gone` never exists. `skipped` is an action that did not run on the record: a null namespace.
NAMES = ["x", "x", "y", "obj", "obj.x", "gone", "obj.gone", "is_in", "not_x"]
record = st.fixed_dictionaries(
    {
        "a": st.fixed_dictionaries({}, optional={n: value for n in ("x", "y", "is_in", "not_x")}),
        "b_1": st.fixed_dictionaries({"x": value}, optional={"obj": value}),
        "skipped": st.none(),
    }
)
field = st.sampled_from(
    [("field", f"{ns}.{name}") for ns in ("a", "b_1") for name in NAMES] + [("field", "skipped.x")]
)


def _written_out(values):
    return values.map(lambda v: ("literal", v))


literal = _written_out(scalar)
call = st.tuples(st.just("call"), st.sampled_from(["LENGTH", "UPPER", "LOWER", "TRIM"]), field)
operand = field | field | call | literal
compared = st.one_of(
    st.tuples(
        st.sampled_from(["==", "!=", "<", "<=", ">", ">="]), operand, field | literal | call
    ),
    st.tuples(
        st.sampled_from(["IN", "NOT IN"]),
        operand,
        _written_out(st.lists(scalar, max_size=3)) | field,
    ),
    st.tuples(
        st.sampled_from(["CONTAINS", "NOT CONTAINS"]),
        field,
        _written_out(text | number),
    ),
    st.tuples(st.sampled_from(["LIKE", "NOT LIKE"]), field, _written_out(text)),
    st.tuples(
        st.sampled_from(["BETWEEN", "NOT BETWEEN"]),
        operand,
        _written_out(
            st.lists(number, min_size=2, max_size=2) | st.lists(text, min_size=2, max_size=2)
        ),
    ),
    st.tuples(st.sampled_from(["IS NULL", "IS NOT NULL"]), field),
)
condition = st.recursive(
    compared | field,
    lambda inner: st.tuples(st.just("not"), inner)
    | st.tuples(st.sampled_from(["and", "or"]), inner, inner),
    max_leaves=5,
)

UNKNOWN = None  # The third truth value: the record has no such field.


def _read(record: dict, path: str) -> tuple[bool, object]:
    """Whether the record has the field, and its value."""
    held: object = record
    for name in path.split("."):
        if not isinstance(held, dict) or name not in held:
            return False, None
        held = held[name]
    return True, held


def _value(node: tuple, record: dict) -> tuple[bool, object]:
    if node[0] == "literal":
        return True, node[1]
    if node[0] == "field":
        return _read(record, node[1])
    known, held = _value(node[2], record)
    shown = "" if held is None else held if isinstance(held, str) else str(held)
    if node[1] == "LENGTH":
        return known, len(held) if isinstance(held, list | dict) else len(shown)
    return known, {"UPPER": shown.upper(), "LOWER": shown.lower(), "TRIM": shown.strip()}[node[1]]


def _written(node: tuple, value: object, other: object) -> object:
    """*value* as a condition reads it that writes *other*: a boolean is no number of it."""
    if isinstance(value, bool) and node[0] == "literal":
        if isinstance(other, int | float) and not isinstance(other, bool):
            return "a boolean, not a number"
    return value


def _orders(left: object, right: object) -> bool:
    """Only two numbers, two texts or two lists have an order; a boolean counts as 0 or 1
    beside the number of another field."""
    try:
        left < right  # type: ignore[operator]  # noqa: B015
    except TypeError:
        return False
    return True


def _like(value: object, pattern: str) -> bool:
    parts = {"%": ".*", "_": "."}
    regex = "".join(parts.get(c, re.escape(c)) for c in pattern)
    return bool(re.fullmatch(regex, str(value), re.DOTALL | re.IGNORECASE))


def holds(node: tuple, record: dict) -> bool | None:
    kind = node[0]
    if kind == "not":
        inner = holds(node[1], record)
        return UNKNOWN if inner is UNKNOWN else not inner
    if kind in ("and", "or"):
        sides = [holds(side, record) for side in node[1:]]
        decides = kind == "or"
        return decides if decides in sides else UNKNOWN if UNKNOWN in sides else not decides
    if kind == "field":
        known, held = _read(record, node[1])
        return bool(held) if known else UNKNOWN
    known, left = _value(node[1], record)
    if kind == "IS NULL":
        return left is None
    if kind == "IS NOT NULL":
        return left is not None
    also_known, right = _value(node[2], record)
    if not (known and also_known):
        return UNKNOWN
    if kind.endswith("CONTAINS") and isinstance(left, list):
        left = [_written(node[2], item, right) for item in left]
    elif not kind.endswith("CONTAINS"):
        if node[2][0] == "literal":
            left = _written(node[2], left, right)
        else:
            right = _written(node[1], right, left)
        if isinstance(right, list) and node[2][0] == "literal" and isinstance(left, bool):
            right = [item for item in right if isinstance(item, bool)]
            if not right and "BETWEEN" in kind:
                return kind == "NOT BETWEEN"
        elif isinstance(right, list) and node[2][0] != "literal":
            right = [_written(node[1], item, left) for item in right]
    if kind == "==":
        return left == right
    if kind == "!=":
        return left != right
    if kind in ("<", "<=", ">", ">="):
        if not _orders(left, right):
            return False
        return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[
            kind
        ]
    if kind.endswith("IN"):
        return isinstance(right, list) and (left in right) == (kind == "IN")
    if kind.endswith("CONTAINS"):
        if left is None:
            return False
        inside = right in left if isinstance(left, list) else str(right) in str(left)
        return inside == (kind == "CONTAINS")
    if kind.endswith("LIKE"):
        return (left is not None and _like(left, right)) == (kind == "LIKE")
    low, high = right
    inside = _orders(low, left) and _orders(left, high) and low <= left <= high
    return inside == (kind == "BETWEEN")


def _literal(value: object, pick) -> str:
    if value is None or isinstance(value, bool):
        word = {None: "null", True: "true", False: "false"}[value]
        return pick([word, word.upper(), word.title()])
    if isinstance(value, list):
        return "[" + pick([",", ", ", " , "]).join(_literal(v, pick) for v in value) + "]"
    if isinstance(value, str):
        quote = pick(['"', "'"])
        inside = value.replace("\\", "\\\\").replace(quote, "\\" + quote).replace("\n", "\\n")
        return quote + inside + quote
    return repr(value)


def written(node: tuple, pick) -> str:
    """The condition as text; *pick* chooses among spellings that mean the same."""
    space = lambda: pick([" ", "  ", "\n", "\t"])  # noqa: E731
    word = lambda w: space().join(pick([w, w.lower()]).split(" "))  # noqa: E731
    kind = node[0]
    if kind == "field":
        shown = node[1]
    elif kind == "literal":
        return _literal(node[1], pick)
    elif kind == "call":
        return f"{node[1]}({pick(['', ' '])}{node[2][1]})"
    elif kind == "not":
        inner = node[1]
        shown = written(inner, pick)
        shown = f"({shown})" if inner[0] in ("and", "or") or pick([True, False]) else f" {shown}"
        shown = f"{pick(['not', 'NOT'])}{shown}"
    elif kind in ("and", "or"):
        sides = [written(side, pick) for side in node[1:]]
        for i, side in enumerate(node[1:]):
            # `and` binds before `or`; both read from the left.
            if side[0] in (("or",) if kind == "and" else ()) or pick([True, False]):
                sides[i] = f"({sides[i]})"
        shown = f"{sides[0]}{space()}{word(kind.upper())}{space()}{sides[1]}"
    elif kind.startswith("IS"):
        shown = f"{written(node[1], pick)}{space()}{word(kind)}"
    elif kind.endswith("BETWEEN") and pick([True, False]):
        low, high = (_literal(v, pick) for v in node[2][1])
        parts = [written(node[1], pick), word(kind), low, word("AND"), high]
        shown = "".join(part + space() for part in parts).strip()
    else:
        between = space() if kind[0].isalpha() else pick(["", " "])
        left, right = written(node[1], pick), written(node[2], pick)
        shown = f"{left}{between}{word(kind)}{between}{right}"
    return f"({shown})" if pick([False, False, True]) else shown


def _engine(condition: str, record: dict) -> bool:
    guard = {"clause": condition, "behavior": "filter", "scope": "item"}
    return GuardEvaluator().evaluate(json.loads(json.dumps(record)), guard).should_execute


@examples(100)
@given(condition, record, st.data())
def test_a_condition_gives_what_the_guide_says_in_each_spelling(node, record, data):
    plain = written(node, lambda options: options[0])
    other = written(node, lambda options: data.draw(st.sampled_from(options)))
    expected = bool(holds(node, record))
    for spelling in (plain, other):
        refused = validate_guard_conditions({"act": {"guard": {"clause": spelling}}})
        assert not refused, (spelling, refused)
        assert _engine(spelling, record) == expected, (spelling, record)
