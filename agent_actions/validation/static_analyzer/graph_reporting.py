"""Read-only views of the analyzer's data flow graph: schemas, summaries, execution order."""

from typing import TYPE_CHECKING, Any

from agent_actions.utils.constants import SPECIAL_NAMESPACES

from .data_flow_graph import (
    DataFlowGraph,
    DataFlowNode,
)


class GraphReportingMixin:
    graph: DataFlowGraph
    _built: bool

    if TYPE_CHECKING:

        def _build_graph(self) -> None: ...

    def get_graph(self) -> DataFlowGraph:
        """Return the data flow graph for inspection.

        Returns:
            The built DataFlowGraph
        """
        if not self._built:
            self._build_graph()
        return self.graph

    def _get_execution_order(self) -> list[str]:
        """Get execution order; raises ValueError if a cycle is detected."""
        return self.graph.topological_sort()

    def _build_agent_references(self, node: DataFlowNode) -> list[dict[str, str]]:
        """Build references list for an action node."""
        return [
            {"agent": req.source_agent, "field": req.field_path}
            for req in node.input_requirements
            if req.source_agent not in SPECIAL_NAMESPACES
        ]

    def _build_agent_info(self, node: DataFlowNode) -> dict[str, Any]:
        """Build action info dictionary for a node."""
        return {
            "name": node.name,
            "kind": node.agent_kind.value,
            "output_fields": sorted(node.output_schema.available_fields),
            "dependencies": sorted(node.dependencies),
            "references": self._build_agent_references(node),
        }
