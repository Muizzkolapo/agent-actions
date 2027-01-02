"""AST nodes for WHERE clause parsing and evaluation."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from agent_actions.prompt.context.null_namespace import is_null_namespace
from agent_actions.utils.dict import get_nested_value

from .operators import FUNCTIONS, OPERATORS

logger = logging.getLogger(__name__)


class MissingFieldError(ValueError):
    """Raised when a guard condition references a field that doesn't exist in the data.

    ``is_config_error`` marks a dotless reference against namespaced content:
    the condition names a field without its namespace prefix, so it can never
    resolve for any record.  Decided from the shape of the context, never from
    whether one record carries the field — otherwise the same broken guard
    would filter some records and pass others.
    """

    def __init__(self, *args: object, is_config_error: bool = False) -> None:
        super().__init__(*args)
        self.is_config_error = is_config_error


class GuardSemanticError(ValueError):
    """Raised when a guard condition has a structural problem.

    Example: unquoted string literal on comparison RHS. Distinct from
    MissingFieldError (data-level) because semantic errors are
    deterministic — they fail for every record, not just records missing
    a field. Operand type mismatches warn instead of raising: the same
    condition can be valid for one record's data and not another's.
    """

    pass


def _is_null_or_empty_namespace(ns_value: Any) -> bool:
    """Return True if namespace value is null (NullNamespace/None) or empty dict."""
    return is_null_namespace(ns_value) or (isinstance(ns_value, dict) and not ns_value)


def _is_unknown(node: Any, data: Any) -> bool:
    """Whether *node* cannot be decided because it reads through a null namespace.

    A field in a skipped or failed upstream's namespace has no value, not a value
    of None, and SQL's ``NULL != 'x'`` and ``NOT UNKNOWN`` are not true. Only
    IS NULL / IS NOT NULL see such a field; AND / OR stay unknown unless the other
    operand decides them on its own.
    """
    if isinstance(node, FieldNode):
        if "." not in node.field_path or not isinstance(data, dict):
            return False
        top_key = node.field_path.split(".", 1)[0]
        return top_key in data and _is_null_or_empty_namespace(data[top_key])
    if isinstance(node, FunctionNode):
        return any(_is_unknown(arg, data) for arg in node.arguments)
    if isinstance(node, ComparisonNode):
        if node.operator in (ComparisonOperator.IS_NULL, ComparisonOperator.IS_NOT_NULL):
            return False
        return _is_unknown(node.left, data) or _is_unknown(node.right, data)
    if isinstance(node, LogicalNode):
        if node.operator == LogicalOperator.NOT:
            return _is_unknown(node.left, data)
        left_unknown = _is_unknown(node.left, data)
        if node.right is None:
            return left_unknown
        right_unknown = _is_unknown(node.right, data)
        if not (left_unknown or right_unknown):
            return False
        if left_unknown and right_unknown:
            return True
        known = node.right if left_unknown else node.left
        absorbing = node.operator == LogicalOperator.OR
        try:
            return bool(evaluate_node(known, data)) != absorbing
        except MissingFieldError:
            return True
    return False


def value_type_family(value: Any) -> str | None:
    """Coarse type family used to detect never-comparable operand pairs."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list | tuple):
        return "array"
    if isinstance(value, dict):
        return "object"
    return None


def families_never_comparable(value: str | None, literal: str | None) -> bool:
    """Whether the type of a *value* and that of the *literal* it is compared with make ==, !=
    and ordering comparisons type-determined rather than data-determined.

    ``true`` stays comparable to a number: a database with no booleans holds 1 and 0. A
    number in a condition is no boolean. An unknown family never triggers — this must only
    fire on certain mismatches.
    """
    if value is None or literal is None or value == literal:
        return False
    return (value, literal) != ("number", "boolean")


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _apart(value: Any, literal: Any) -> tuple[Any, Any]:
    """*value* and the *literal* that a condition compares it with, so that no boolean equals
    a number of the condition: Python takes true for 1, and a count of true is no count of 1.
    """
    if isinstance(value, list | tuple) and _is_number(literal):
        return [item for item in value if not isinstance(item, bool)], literal
    if isinstance(value, bool):
        if isinstance(literal, list | tuple):
            return value, [None if _is_number(item) else item for item in literal]
        if _is_number(literal):
            return None, literal
    return value, literal


_TYPE_CHECKED_OPERATOR_NAMES = frozenset({"EQ", "NE", "LT", "LE", "GT", "GE"})

_TYPE_MISMATCH_SEEN: set[tuple[str, str, str, str]] = set()
_TYPE_MISMATCH_SEEN_MAX = 1024

_UNRESOLVABLE_SEEN: set[str] = set()
_UNRESOLVABLE_SEEN_MAX = 1024


def _reset_type_mismatch_warnings() -> None:
    _TYPE_MISMATCH_SEEN.clear()
    _UNRESOLVABLE_SEEN.clear()


def _warn_unresolvable_operand(node: "LogicalNode", error: "MissingFieldError") -> None:
    """Announce an operand the other side had to decide for.

    Returning the right answer quietly would still hide a broken guard — the
    condition works today only because the surviving operand happens to settle
    it, and stops working the moment that changes.  Deduped per clause: guards
    run once per record, so an undeduped warning is one line per record.
    """
    clause = format_node(node)
    if clause in _UNRESOLVABLE_SEEN or len(_UNRESOLVABLE_SEEN) >= _UNRESOLVABLE_SEEN_MAX:
        return
    _UNRESOLVABLE_SEEN.add(clause)
    logger.warning(
        "Guard condition %s: an operand could not be resolved, so the other "
        "operand decided the result. Fix the reference — %s",
        clause,
        error,
    )


def _warn_comparison_type_mismatch(
    node: "ComparisonNode", left_value: Any, right_value: Any
) -> None:
    """Warn once per (field, operator, families) when a field/literal comparison
    can only ever resolve one way because the operand types never compare.

    Silent cross-type comparisons make ``on_false: filter`` guards drop every
    record with no signal; the result is left untouched (strict, no coercion) —
    this only adds the missing announcement.
    """
    if node.operator.name not in _TYPE_CHECKED_OPERATOR_NAMES:
        return
    if isinstance(node.left, FieldNode) and isinstance(node.right, LiteralNode):
        field_node, field_value, literal_value = node.left, left_value, right_value
    elif isinstance(node.right, FieldNode) and isinstance(node.left, LiteralNode):
        field_node, field_value, literal_value = node.right, right_value, left_value
    else:
        return
    if field_value is None or literal_value is None:
        return

    field_family = value_type_family(field_value)
    literal_family = value_type_family(literal_value)
    if not families_never_comparable(field_family, literal_family):
        return

    key = (field_node.field_path, node.operator.name, str(field_family), str(literal_family))
    if key in _TYPE_MISMATCH_SEEN or len(_TYPE_MISMATCH_SEEN) >= _TYPE_MISMATCH_SEEN_MAX:
        return
    _TYPE_MISMATCH_SEEN.add(key)

    message = (
        f"Condition '{format_node(node)}': type mismatch — field "
        f"'{field_node.field_path}' has a {field_family} value ({field_value!r}) "
        f"but is compared to a {literal_family} literal ({literal_value!r}); "
        f"the outcome is decided by the types, not the data."
    )
    if field_family == "string" and literal_family in ("boolean", "number"):
        quoted = (
            str(literal_value).lower() if isinstance(literal_value, bool) else str(literal_value)
        )
        message += (
            f" If the field is stored as a string, quote the literal "
            f'(e.g. {field_node.field_path} {node.operator.value} "{quoted}").'
        )
    logger.warning(message)


def _field_exists(data: Any, field_path: str) -> bool:
    """Check if a field path exists in the data (distinguishes None value from missing)."""
    keys = field_path.split(".")
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        else:
            return False
    return True


class NodeType(Enum):
    """Types of AST nodes in the WHERE clause tree."""

    COMPARISON = "comparison"
    LOGICAL = "logical"
    FIELD = "field"
    LITERAL = "literal"
    FUNCTION = "function"


class LogicalOperator(Enum):
    """Logical operators for combining expressions."""

    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class ComparisonOperator(Enum):
    """Comparison operators for field comparisons."""

    EQ = "=="  # Equal
    NE = "!="  # Not equal
    LT = "<"  # Less than
    LE = "<="  # Less than or equal
    GT = ">"  # Greater than
    GE = ">="  # Greater than or equal
    IN = "IN"  # In array
    NOT_IN = "NOT IN"  # Not in array
    CONTAINS = "CONTAINS"  # A text holds a part, a list an item
    NOT_CONTAINS = "NOT CONTAINS"  # The opposite
    LIKE = "LIKE"  # SQL-like pattern matching
    NOT_LIKE = "NOT LIKE"  # SQL-like pattern not matching
    BETWEEN = "BETWEEN"  # Between two values
    NOT_BETWEEN = "NOT BETWEEN"  # Not between two values
    IS_NULL = "IS NULL"  # Is null/None
    IS_NOT_NULL = "IS NOT NULL"  # Is not null/None


@dataclass
class ASTNode:
    """Base class for all AST nodes."""

    node_type: NodeType


@dataclass
class FieldNode(ASTNode):
    """Represents a field reference (e.g., 'user.name' or 'score')."""

    node_type: NodeType
    field_path: str

    def __init__(self, field_path: str, node_type: NodeType = NodeType.FIELD):
        super().__init__(node_type)
        self.field_path = field_path


@dataclass
class LiteralNode(ASTNode):
    """Represents a literal value (string, number, boolean, array, null)."""

    node_type: NodeType
    value: Any

    def __init__(self, value: Any, node_type: NodeType = NodeType.LITERAL):
        super().__init__(node_type)
        self.value = value


@dataclass
class ComparisonNode(ASTNode):
    """Represents a comparison operation (field operator value)."""

    node_type: NodeType
    left: ASTNode
    operator: ComparisonOperator
    right: ASTNode | None = None  # Optional for unary operators like IS NULL

    def __init__(
        self,
        left: ASTNode,
        operator: ComparisonOperator,
        right: ASTNode | None = None,
        node_type: NodeType = NodeType.COMPARISON,
    ):
        super().__init__(node_type)
        self.left = left
        self.operator = operator
        self.right = right


@dataclass
class LogicalNode(ASTNode):
    """Represents a logical operation (AND, OR, NOT)."""

    node_type: NodeType
    operator: LogicalOperator
    left: ASTNode
    right: ASTNode | None = None  # Optional for unary operators like NOT

    def __init__(
        self,
        operator: LogicalOperator,
        left: ASTNode,
        right: ASTNode | None = None,
        node_type: NodeType = NodeType.LOGICAL,
    ):
        super().__init__(node_type)
        self.operator = operator
        self.left = left
        self.right = right


@dataclass
class FunctionNode(ASTNode):
    """Represents a function call in the WHERE clause."""

    node_type: NodeType
    function_name: str
    arguments: list[ASTNode]

    def __init__(
        self, function_name: str, arguments: list[ASTNode], node_type: NodeType = NodeType.FUNCTION
    ):
        super().__init__(node_type)
        self.function_name = function_name
        self.arguments = arguments


def evaluate_node(  # noqa: C901
    node: ASTNode,
    data: dict[str, Any],
    functions: dict[str, Callable[..., Any]] | None = None,
) -> Any:
    """Recursively evaluate an AST node against data."""
    if isinstance(node, FieldNode):
        value = get_nested_value(data, node.field_path)
        if value is None and not _field_exists(data, node.field_path):
            # For dotted paths (ns.field), check if the top-level namespace exists
            # but is None (guard-skipped/filtered) or empty dict (upstream failed).
            # Return None instead of raising — the field is "expected absent."
            if "." in node.field_path and isinstance(data, dict):
                top_key = node.field_path.split(".", 1)[0]
                if top_key in data:
                    ns_value = data[top_key]
                    if _is_null_or_empty_namespace(ns_value):
                        return None

            available = (
                ", ".join(sorted(data.keys())) if isinstance(data, dict) else "(non-dict data)"
            )
            msg = (
                f"Guard condition references field '{node.field_path}' which does not exist "
                f"in the data. Available top-level fields: {available}"
            )
            # Suggest dot-notation paths if the field exists as a sub-field
            suggestions = (
                [
                    f"{top_key}.{node.field_path}"
                    for top_key, top_val in data.items()
                    if isinstance(top_val, dict) and node.field_path in top_val
                ]
                if isinstance(data, dict)
                else []
            )
            if suggestions:
                msg += f". Did you mean: {', '.join(suggestions)}?"
            # A dotless reference against namespaced content can never resolve,
            # for any record. Deciding this from `suggestions` instead would key
            # on whether *this* record happens to carry the field, so one broken
            # guard would filter some records and pass others.
            is_flat_reference = "." not in node.field_path and (
                isinstance(data, dict) and any(isinstance(v, dict) for v in data.values())
            )
            raise MissingFieldError(msg, is_config_error=is_flat_reference)
        return value

    if isinstance(node, LiteralNode):
        return node.value

    if isinstance(node, ComparisonNode):
        try:
            left_value = evaluate_node(node.left, data, functions)
        except MissingFieldError:
            if node.operator == ComparisonOperator.IS_NULL:
                return True
            if node.operator == ComparisonOperator.IS_NOT_NULL:
                return False
            raise

        op_fn = OPERATORS.get(node.operator.name)
        if not op_fn:
            raise ValueError(f"Unknown comparison operator: {node.operator}")

        if node.operator in (ComparisonOperator.IS_NULL, ComparisonOperator.IS_NOT_NULL):
            right_value = None
        elif node.right is None:
            raise ValueError(f"Binary operator {node.operator} requires a right operand")
        else:
            try:
                right_value = evaluate_node(node.right, data, functions)
            except MissingFieldError as e:
                # A dotted field is a reference this record lacks, as on the left; only
                # an undotted one is taken for an unquoted string.
                if isinstance(node.right, FieldNode) and "." not in node.right.field_path:
                    field_name = node.right.field_path
                    left_repr = node.left.field_path if isinstance(node.left, FieldNode) else "..."
                    raise GuardSemanticError(
                        f"'{field_name}' is not a known field. "
                        f"Did you mean to compare against a string value? "
                        f'Use quotes: {left_repr} {node.operator.value} "{field_name}"'
                    ) from e
                raise

        if _is_unknown(node, data):
            return False

        _warn_comparison_type_mismatch(node, left_value, right_value)
        if isinstance(node.right, LiteralNode):
            # CONTAINS reads the text of a boolean, and only a list has items to compare.
            if "CONTAINS" not in node.operator.name or isinstance(left_value, list | tuple):
                left_value, right_value = _apart(left_value, right_value)
        elif isinstance(node.left, LiteralNode):
            right_value, left_value = _apart(right_value, left_value)
        try:
            return op_fn(left_value, right_value)
        except (TypeError, ValueError):
            return False

    if isinstance(node, LogicalNode):
        if node.operator == LogicalOperator.NOT:
            if _is_unknown(node, data):
                return False
            return not evaluate_node(node.left, data, functions)
        if node.operator not in (LogicalOperator.AND, LogicalOperator.OR):
            raise ValueError(f"Unknown logical operator: {node.operator}")

        # SQL-style guards follow SQL's three-valued logic: an operand that
        # cannot be resolved is UNKNOWN, not an immediate failure, because the
        # surviving operand may still decide the result on its own.
        unknown: MissingFieldError | None = None
        try:
            left_result = evaluate_node(node.left, data, functions)
        except MissingFieldError as e:
            if e.is_config_error:
                raise
            unknown = e
        else:
            decided = left_result if node.operator == LogicalOperator.OR else not left_result
            if decided:
                return node.operator == LogicalOperator.OR

        if node.right is None:
            raise ValueError(f"{node.operator.name} operator requires a right operand")
        right_result = evaluate_node(node.right, data, functions)

        if unknown is None:
            return right_result

        decided = right_result if node.operator == LogicalOperator.OR else not right_result
        if decided:
            _warn_unresolvable_operand(node, unknown)
            return node.operator == LogicalOperator.OR
        raise unknown

    if isinstance(node, FunctionNode):
        args = [evaluate_node(arg, data, functions) for arg in node.arguments]
        all_funcs = {**FUNCTIONS, **(functions or {})}
        if node.function_name not in all_funcs:
            # Deterministic for every record, same as the bare-identifier-RHS case below:
            # GuardSemanticError bypasses passthrough_on_error, where a plain ValueError
            # would let every record through as if the guard had never been written.
            raise GuardSemanticError(f"Function '{node.function_name}' is not registered")
        func = all_funcs[node.function_name]
        try:
            # Built-in functions expect a list arg; custom functions expect *args
            if func is FUNCTIONS.get(node.function_name):
                return func(args)
            return func(*args)
        except ValueError as e:
            raise GuardSemanticError(str(e)) from e

    raise ValueError(f"Unknown node type: {type(node)}")


def _format_literal_value(value: Any) -> str:
    """Format a literal value for string representation."""
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return f'"{value}"'
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, list | tuple):
        items = [_format_literal_value(item) for item in value]
        return f"[{', '.join(items)}]"
    return str(value)


def format_node(node: ASTNode) -> str:
    """Recursively format an AST node to a string representation."""
    if isinstance(node, FieldNode):
        return node.field_path

    if isinstance(node, LiteralNode):
        return _format_literal_value(node.value)

    if isinstance(node, ComparisonNode):
        left_str = format_node(node.left)
        if node.operator in (ComparisonOperator.IS_NULL, ComparisonOperator.IS_NOT_NULL):
            return f"{left_str} {node.operator.value}"
        if node.right is None:
            raise ValueError(f"Binary operator {node.operator.value} requires a right operand")
        right_str = format_node(node.right)
        return f"{left_str} {node.operator.value} {right_str}"

    if isinstance(node, LogicalNode):
        left_str = format_node(node.left)
        if node.operator == LogicalOperator.NOT:
            return f"NOT ({left_str})"
        if node.right is None:
            raise ValueError(f"Binary operator {node.operator.value} requires a right operand")
        right_str = format_node(node.right)
        return f"({left_str} {node.operator.value} {right_str})"

    if isinstance(node, FunctionNode):
        args_str = ", ".join(format_node(arg) for arg in node.arguments)
        return f"{node.function_name}({args_str})"

    raise ValueError(f"Unknown node type: {type(node)}")


class WhereClauseAST:
    """Container for a WHERE clause AST with evaluation capabilities."""

    def __init__(self, root: ASTNode):
        self.root = root

    def evaluate(
        self, data: dict[str, Any], functions: dict[str, Callable[..., Any]] | None = None
    ) -> bool:
        """Evaluate the WHERE clause against the given data."""
        result: bool = evaluate_node(self.root, data, functions)
        return result

    def __str__(self) -> str:
        return format_node(self.root)
