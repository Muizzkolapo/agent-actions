"""`args` that cannot reach a tool are refused before the run: on a built-in tool, under the
record parameter's name even when the tool takes **kwargs, and at File granularity.

The project and its tools are those of the test beside this one.
"""

from tests.integration.test_a_tool_receives_the_args_its_action_names import (
    _no_record_limit,  # noqa: F401
    _project,
    _run,
    _seen,
)


def test_args_on_a_builtin_tool_is_refused_at_load(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-' }\n",
        "    kind: mcp\n    server: dbt\n    tool: get_lineage\n"
        "    arguments: { model: source.page_id }\n",
    )
    (root / "agent_actions.yml").write_text(
        (root / "agent_actions.yml").read_text()
        + "mcp_servers:\n  dbt:\n    command: /bin/false\n"
    )

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp' sets 'args', which a built-in tool does not take" in output
    assert _seen(root) == []


def test_the_record_parameter_name_is_refused_when_the_tool_takes_kwargs(tmp_path):
    root = _project(
        tmp_path,
        "    args: { prefix: 'P-', data: x }\n",
        "    kind: tool\n    impl: args_stamp_any\n",
    )

    code, output = _run(root)

    assert code != 0
    assert "Action 'stamp': args names 'data', which tool 'args_stamp_any' does not take" in output
    assert _seen(root) == []


def test_a_file_tool_missing_a_required_arg_is_refused_before_the_run(tmp_path):
    root = _project(tmp_path, "    args: { prefix: 'P-' }\n")
    config = root / "agent_workflow" / "tool_args" / "agent_config" / "tool_args.yml"
    config.write_text(config.read_text().replace("    args: { label: batch-7 }\n", ""))

    code, output = _run(root)

    assert code != 0
    assert "Action 'collect': tool 'args_collect' needs 'label'" in output
    assert _seen(root) == []
