"""The editor reads `impl: agac.check_distinct` as a tool agac ships, not an unresolved one."""

from pathlib import Path

import pytest

from agent_actions.tooling.lsp.diagnostics import collect_diagnostics
from agent_actions.tooling.lsp.indexer import build_index
from agent_actions.utils.udf_management.checks import CHECK_TOOLS

WORKFLOW = """name: wf
actions:
  - name: write
    prompt: $wf.write
  - name: check
    kind: tool
    granularity: file
    dependencies: [write]
    impl: {impl}
    args: {{ field: write.text, min_ratio: 0.5 }}
    context_scope:
      observe: [write.text]
"""


@pytest.mark.parametrize("impl", [*sorted(CHECK_TOOLS), "Agac.Check_Distinct"])
def test_a_check_tool_is_not_an_unresolved_tool(tmp_path: Path, impl: str):
    root = tmp_path / "proj"
    workflow = root / "agent_workflow" / "wf"
    (workflow / "agent_config").mkdir(parents=True)
    (root / "agent_actions.yml").write_text("tool_path: [tools]\nschema_path: schema\n")
    config = workflow / "agent_config" / "wf.yml"
    config.write_text(WORKFLOW.format(impl=impl))

    messages = [d.message for d in collect_diagnostics(config, build_index(root))]

    assert not [m for m in messages if "Unresolved tool" in m], messages
