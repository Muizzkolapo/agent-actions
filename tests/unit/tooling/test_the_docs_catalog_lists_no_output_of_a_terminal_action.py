"""The docs catalog, built from the workflow file by the docs parser, lists no output field for
a terminal action: it stores none. The project is that of ``test_a_terminal_tool_is_a_sink``."""

import json

from agent_actions.tooling.docs.generator import generate_docs
from tests.integration.test_a_terminal_tool_is_a_sink import FILE_EXPORT, TAG, WORKFLOW, _project


def test_the_catalog_lists_no_output_of_a_terminal_action(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT)
    site = tmp_path / "site"

    assert generate_docs(str(root), site)

    actions = json.loads((site / "catalog.json").read_text())["workflows"][WORKFLOW]["actions"]
    assert actions["export"]["terminal"] is True
    assert not actions["export"].get("outputs")
    assert not actions["export"].get("output_fields")
    assert "t" in actions["tag"]["outputs"]
