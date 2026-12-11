"""Static workflow analysis for compile-time type checking."""

from .data_flow_graph import (
    ActionKind,
    DataFlowEdge,
    DataFlowGraph,
    DataFlowNode,
    InputRequirement,
    InputSchema,
    OutputSchema,
)
from .errors import (
    ErrorSeverity,
    FieldLocation,
    StaticTypeError,
    StaticTypeIssue,
    StaticTypeWarning,
    StaticValidationResult,
)
from .reference_extractor import ReferenceExtractor
from .schema_extractor import SchemaExtractor
from .schema_structure_validator import SchemaStructureValidator
from .type_checker import StaticTypeChecker
from .workflow_static_analyzer import (
    WorkflowStaticAnalyzer,
    analyze_workflow,
    apply_guard_nullable_schema_fixes,
)

__all__ = [
    # Main entry points
    "WorkflowStaticAnalyzer",
    "analyze_workflow",
    "apply_guard_nullable_schema_fixes",
    # Graph components
    "DataFlowGraph",
    "DataFlowNode",
    "DataFlowEdge",
    "OutputSchema",
    "InputSchema",
    "InputRequirement",
    "ActionKind",
    # Extractors
    "SchemaExtractor",
    "ReferenceExtractor",
    # Type checker
    "StaticTypeChecker",
    # Schema structure validator
    "SchemaStructureValidator",
    # Field flow analyzer
    # Errors
    "StaticValidationResult",
    "StaticTypeError",
    "StaticTypeWarning",
    "StaticTypeIssue",
    "FieldLocation",
    "ErrorSeverity",
    # Conflict detector
]
