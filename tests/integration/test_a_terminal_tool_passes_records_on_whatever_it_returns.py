"""A terminal tool passes its records on unchanged whatever it returns, cannot be read even
through a version merge, cannot be a built-in, and leaves older digests as they were.

The project and tools are those of ``test_a_terminal_tool_is_a_sink``.
"""

import json

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.workflow.executor import _compute_output_settings_hash
from tests.integration.test_a_terminal_tool_is_a_sink import (
    FILE_EXPORT,
    NOISE,
    RECORD_NOTIFY,
    TAG,
    WORKFLOW,
    _no_record_limit,  # noqa: F401
    _project,
    _run,
    _seen,
)

RETURNING = """

@udf_tool()
def sink_returns_a_dict(data: dict[str, Any]) -> dict[str, Any]:
    _saw("sink_returns_a_dict")
    return {"extra": "LEAK"}


@udf_tool(granularity=Granularity.FILE)
def sink_returns_rows(data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    _saw("sink_returns_rows")
    return [{"extra": "LEAK"}]
"""

VERSIONED_NOTIFY = """  - name: notify
    kind: tool
    impl: sink_notify
    terminal: true
    dependencies: [tag]
    versions: { range: [1, 2] }
    intent: "Notify"
    context_scope: { observe: [tag.t] }
"""


def _with_returning_tools(root):
    tools = root / "tools" / WORKFLOW / "tools.py"
    tools.write_text(tools.read_text() + RETURNING)
    return root


def _stored(root, action):
    store = root / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    return SQLiteBackend.create_readonly(store).read_target(action, "pages.json")


def test_a_record_tool_that_returns_a_dict_stores_none_of_it(tmp_path):
    root = _with_returning_tools(
        _project(tmp_path, TAG + RECORD_NOTIFY.replace("sink_notify", "sink_returns_a_dict"))
    )

    code, output = _run(root)

    assert code == 0, output
    assert len(_seen(root)) == 2
    stored = _stored(root, "notify")
    assert [record["content"]["notify"] for record in stored] == [{}, {}]
    assert [word for word in NOISE if word in output] == [], output


def test_a_file_tool_that_returns_rows_stores_none_of_them(tmp_path):
    export = FILE_EXPORT.replace("sink_export", "sink_returns_rows").replace(
        "    args: { label: batch-7 }\n", ""
    )
    root = _with_returning_tools(_project(tmp_path, TAG + export))

    code, output = _run(root)

    assert code == 0, output
    stored = _stored(root, "export")
    assert [record["content"]["export"] for record in stored] == [{}, {}]
    assert "LEAK" not in json.dumps(stored)


def test_a_merge_of_a_versioned_terminal_action_is_refused_before_the_run(tmp_path):
    merged = """  - name: merged
    kind: tool
    impl: sink_tag
    dependencies: [tag]
    version_consumption: { source: notify, pattern: merge }
    intent: "Merge"
    schema: { t: string }
    context_scope: { observe: [tag.t] }
"""
    root = _project(tmp_path, TAG + VERSIONED_NOTIFY + merged)

    code, output = _run(root)

    assert code != 0
    assert "Action 'merged' depends on 'notify', which is terminal" in output


def test_terminal_on_a_built_in_tool_is_refused_at_load(tmp_path):
    lookup = """  - name: look
    kind: mcp
    server: dbt
    tool: get_lineage
    arguments: { model: source.page_id }
    terminal: true
    dependencies: [tag]
    intent: "Look up"
    context_scope: { observe: [tag.t] }
"""
    root = _project(tmp_path, TAG + lookup)
    config = root / "agent_actions.yml"
    config.write_text(config.read_text() + "mcp_servers:\n  dbt:\n    command: /bin/false\n")

    code, output = _run(root)

    assert code != 0
    assert "Action 'look' sets 'terminal', which a built-in tool does not take" in output


def test_the_digest_of_an_action_without_terminal_is_the_one_before_terminal_existed():
    tool = {"kind": "tool", "granularity": "file", "on_empty": "warn", "expect": None}

    assert _compute_output_settings_hash(tool) == "73f4d056131e2144"
