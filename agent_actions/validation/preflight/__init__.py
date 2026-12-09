"""
Pre-flight validation package for unified batch/online validation.
"""

# Static type checking
from agent_actions.validation.static_analyzer import (
    StaticTypeError,
    StaticTypeWarning,
    StaticValidationResult,
    WorkflowStaticAnalyzer,
    analyze_workflow,
)

__all__ = [
    # Static type checking (compile-time validation)
    "WorkflowStaticAnalyzer",
    "analyze_workflow",
    "StaticValidationResult",
    "StaticTypeError",
    "StaticTypeWarning",
]
