"""Comparison, logical, and function operators for WHERE clause evaluation."""

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any


class OperatorType(Enum):
    """Types of operators."""

    COMPARISON = "comparison"
    LOGICAL = "logical"
    FUNCTION = "function"


@dataclass
class OperatorInfo:
    """Metadata about an operator (used by parser for grammar construction)."""

    name: str
    symbol: str
    operator_type: OperatorType
    precedence: int
    associativity: str  # "left", "right", "none"
    arity: int  # 1 for unary, 2 for binary
    description: str


def _safe_compare(op):
    """Wrap a relational comparison so TypeError → False."""

    def wrapper(left: Any, right: Any = None) -> bool:
        try:
            result: bool = op(left, right)
            return result
        except TypeError:
            return False

    return wrapper


def _sql_like(left: Any, right: Any = None) -> bool:
    """SQL LIKE pattern matching (case-insensitive)."""
    if left is None or right is None:
        return False
    text = str(left)
    # A line break is a character of the text as any other: it ends no match. A model
    # often ends its text with one, so the pattern may leave the last one out.
    ends = [len(text), len(text) - 1] if text.endswith("\n") else [len(text)]
    # Each part between two `%` at its first place, with no going back: one regex of the
    # whole pattern tries every place of every part, which takes minutes on a long text.
    first, *middle = str(right).split("%")
    if not middle:
        return any(_like_part(first).fullmatch(text, 0, end) for end in ends)
    last = middle.pop()
    found = _like_part(first).match(text)
    for part in middle:
        if found is None:
            return False
        found = _like_part(part).search(text, found.end())
    if found is None:
        return False
    # Each character of a part stands for one character of the text.
    starts = [(end - len(last), end) for end in ends if end - len(last) >= found.end()]
    return any(_like_part(last).fullmatch(text, start, end) for start, end in starts)


def _like_part(part: str) -> re.Pattern[str]:
    return re.compile(re.escape(part).replace("_", "."), re.IGNORECASE | re.DOTALL)


def _contains(left: Any, right: Any) -> bool:
    """Whether a list holds *right* as one of its items, or a text holds it as a part.

    The text of a list would also match a part of an item ("unimportant" for "important"),
    and the quotes and commas between the items.
    """
    return right in left if isinstance(left, list | tuple) else str(right) in str(left)


def _validate_range(range_val: Any) -> bool:
    return isinstance(range_val, list | tuple) and len(range_val) == 2


OPERATORS: dict[str, Any] = {
    # Equality
    "EQ": lambda left, right=None: left == right,
    "NE": lambda left, right=None: left != right,
    # Relational (TypeError → False)
    "LT": _safe_compare(lambda left, right: left < right),
    "LE": _safe_compare(lambda left, right: left <= right),
    "GT": _safe_compare(lambda left, right: left > right),
    "GE": _safe_compare(lambda left, right: left >= right),
    # Membership
    "IN": lambda left, right=None: left in right
    if isinstance(right, list | tuple | set)
    else False,
    "NOT_IN": lambda left, right=None: (
        left not in right if isinstance(right, list | tuple | set) else False
    ),
    # String
    "CONTAINS": lambda left, right=None: _contains(left, right) if left is not None else False,
    "NOT_CONTAINS": lambda left, right=None: (
        not _contains(left, right) if left is not None else False
    ),
    # Pattern
    "LIKE": _sql_like,
    "NOT_LIKE": lambda left, right=None: not _sql_like(left, right),
    # Range
    "BETWEEN": lambda left, right=None: (
        _safe_compare(lambda value, bounds: bounds[0] <= value <= bounds[1])(left, right)
        if _validate_range(right)
        else False
    ),
    "NOT_BETWEEN": lambda left, right=None: (
        not _safe_compare(lambda value, bounds: bounds[0] <= value <= bounds[1])(left, right)
        if _validate_range(right)
        else False
    ),
    # Null (unary — right unused for uniform call signature)
    "IS_NULL": lambda left, right=None: left is None,  # pyright: ignore[reportUnusedVariable]
    "IS_NOT_NULL": lambda left, right=None: left is not None,  # pyright: ignore[reportUnusedVariable]
}


def _length(args: list[Any]) -> int:
    if len(args) != 1:
        raise ValueError("LENGTH function requires exactly 1 argument")
    arg = args[0]
    if arg is None:
        return 0
    if isinstance(arg, list | tuple | dict | str):
        return len(arg)
    return len(str(arg))


def _upper(args: list[Any]) -> str:
    if len(args) != 1:
        raise ValueError("UPPER function requires exactly 1 argument")
    return str(args[0]).upper() if args[0] is not None else ""


def _lower(args: list[Any]) -> str:
    if len(args) != 1:
        raise ValueError("LOWER function requires exactly 1 argument")
    return str(args[0]).lower() if args[0] is not None else ""


def _trim(args: list[Any]) -> str:
    if len(args) != 1:
        raise ValueError("TRIM function requires exactly 1 argument")
    return str(args[0]).strip() if args[0] is not None else ""


FUNCTIONS: dict[str, Any] = {
    "LENGTH": _length,
    "UPPER": _upper,
    "LOWER": _lower,
    "TRIM": _trim,
}


OPERATOR_INFO: dict[str, OperatorInfo] = {
    # Comparison
    "EQ": OperatorInfo("EQ", "==", OperatorType.COMPARISON, 7, "left", 2, "Equality comparison"),
    "NE": OperatorInfo("NE", "!=", OperatorType.COMPARISON, 7, "left", 2, "Not equal comparison"),
    "LT": OperatorInfo("LT", "<", OperatorType.COMPARISON, 6, "left", 2, "Less than comparison"),
    "LE": OperatorInfo(
        "LE", "<=", OperatorType.COMPARISON, 6, "left", 2, "Less than or equal comparison"
    ),
    "GT": OperatorInfo(
        "GT", ">", OperatorType.COMPARISON, 6, "left", 2, "Greater than comparison"
    ),
    "GE": OperatorInfo(
        "GE", ">=", OperatorType.COMPARISON, 6, "left", 2, "Greater than or equal comparison"
    ),
    "IN": OperatorInfo("IN", "IN", OperatorType.COMPARISON, 7, "left", 2, "In array/list"),
    "NOT_IN": OperatorInfo(
        "NOT_IN", "NOT IN", OperatorType.COMPARISON, 7, "left", 2, "Not in array/list"
    ),
    "CONTAINS": OperatorInfo(
        "CONTAINS", "CONTAINS", OperatorType.COMPARISON, 7, "left", 2, "Text or list contains"
    ),
    "NOT_CONTAINS": OperatorInfo(
        "NOT_CONTAINS",
        "NOT CONTAINS",
        OperatorType.COMPARISON,
        7,
        "left",
        2,
        "Text or list does not contain",
    ),
    "LIKE": OperatorInfo(
        "LIKE", "LIKE", OperatorType.COMPARISON, 7, "left", 2, "SQL LIKE pattern matching"
    ),
    "NOT_LIKE": OperatorInfo(
        "NOT_LIKE",
        "NOT LIKE",
        OperatorType.COMPARISON,
        7,
        "left",
        2,
        "SQL NOT LIKE pattern matching",
    ),
    "BETWEEN": OperatorInfo(
        "BETWEEN", "BETWEEN", OperatorType.COMPARISON, 7, "left", 2, "Between range"
    ),
    "NOT_BETWEEN": OperatorInfo(
        "NOT_BETWEEN", "NOT BETWEEN", OperatorType.COMPARISON, 7, "left", 2, "Not between range"
    ),
    "IS_NULL": OperatorInfo(
        "IS_NULL", "IS NULL", OperatorType.COMPARISON, 8, "none", 1, "Is null/None"
    ),
    "IS_NOT_NULL": OperatorInfo(
        "IS_NOT_NULL", "IS NOT NULL", OperatorType.COMPARISON, 8, "none", 1, "Is not null/None"
    ),
    # Logical
    "AND": OperatorInfo("AND", "AND", OperatorType.LOGICAL, 3, "left", 2, "Logical AND"),
    "OR": OperatorInfo("OR", "OR", OperatorType.LOGICAL, 2, "left", 2, "Logical OR"),
    "NOT": OperatorInfo("NOT", "NOT", OperatorType.LOGICAL, 9, "right", 1, "Logical NOT"),
    # Functions
    "LENGTH": OperatorInfo(
        "LENGTH", "LENGTH", OperatorType.FUNCTION, 10, "none", 1, "Get length of value"
    ),
    "UPPER": OperatorInfo(
        "UPPER", "UPPER", OperatorType.FUNCTION, 10, "none", 1, "Convert to uppercase"
    ),
    "LOWER": OperatorInfo(
        "LOWER", "LOWER", OperatorType.FUNCTION, 10, "none", 1, "Convert to lowercase"
    ),
    "TRIM": OperatorInfo("TRIM", "TRIM", OperatorType.FUNCTION, 10, "none", 1, "Trim whitespace"),
}


def list_operators(operator_type: OperatorType | None = None) -> list[OperatorInfo]:
    """List all operators, optionally filtered by type."""
    ops = list(OPERATOR_INFO.values())
    if operator_type is not None:
        ops = [info for info in ops if info.operator_type == operator_type]
    return sorted(ops, key=lambda x: (x.operator_type.value, x.precedence, x.name))
