"""A terminal tool may return text, a sandbox run can stub it, and `outputs:` cannot export it.

- A sink often returns a path or a reply body. Parsed as JSON, the text failed every record
  after the side effect had happened, and a retry repeated the side effect.
- A sandbox run is offline: a stubbed sink must do nothing, at either granularity.
- A terminal action stores no output of its own, so an `outputs:` entry for it would write a
  table with no columns of the action.

The project and tools are those of ``test_a_terminal_tool_is_a_sink``.
"""

from tests._support.agac_cli import run_agac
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

TEXT = """

@udf_tool()
def sink_says_path(data: dict[str, Any]) -> str:
    _saw("sink_says_path")
    return "/tmp/written.csv"


@udf_tool(granularity=Granularity.FILE)
def sink_says_done(data: list[dict[str, Any]]) -> str:
    _saw("sink_says_done")
    return "done"
"""


def _with_text_tools(root):
    tools = root / "tools" / WORKFLOW / "tools.py"
    tools.write_text(tools.read_text() + TEXT)
    return root


def _sandbox(root, stubbed):
    (root / f"sandbox.{WORKFLOW}.yml").write_text(f"actions:\n  {stubbed}: {{ stub: true }}\n")
    result = run_agac(root, "run", "-a", WORKFLOW, "--sandbox", "--fresh")
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def test_a_record_tool_that_returns_text_passes_its_records_on(tmp_path):
    root = _with_text_tools(
        _project(tmp_path, TAG + RECORD_NOTIFY.replace("sink_notify", "sink_says_path"))
    )

    code, output = _run(root)

    assert code == 0, output
    assert len(_seen(root)) == 2
    assert [word for word in NOISE if word in output] == [], output


def test_a_file_tool_that_returns_text_passes_its_records_on(tmp_path):
    export = FILE_EXPORT.replace("sink_export", "sink_says_done").replace(
        "    args: { label: batch-7 }\n", ""
    )
    root = _with_text_tools(_project(tmp_path, TAG + export))

    code, output = _run(root)

    assert code == 0, output
    assert len(_seen(root)) == 1


def test_a_sandbox_run_stubs_a_terminal_record_tool(tmp_path):
    root = _project(tmp_path, TAG + RECORD_NOTIFY)

    code, output = _sandbox(root, "notify")

    assert code == 0, output
    assert _seen(root) == []


def test_a_sandbox_run_stubs_a_terminal_file_tool(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT)

    code, output = _sandbox(root, "export")

    assert code == 0, output
    assert _seen(root) == []


def test_an_outputs_entry_for_a_terminal_action_is_refused_at_load(tmp_path):
    root = _project(tmp_path, TAG + FILE_EXPORT)
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(
        config.read_text() + "outputs:\n  - { action: export, connection: db, table: items }\n"
    )

    code, output = _run(root)

    assert code != 0
    assert "outputs: action 'export' is terminal, so it stores no output to write" in output


def test_a_passthrough_on_a_terminal_action_is_refused_at_load(tmp_path):
    root = _project(
        tmp_path,
        TAG
        + FILE_EXPORT.replace(
            "    context_scope: { observe: [tag.t] }\n",
            "    context_scope: { observe: [tag.t], passthrough: [tag.t] }\n",
        ),
    )

    code, output = _run(root)

    assert code != 0
    assert (
        "Action 'export' is terminal, so it passes on no output: remove its passthrough" in output
    )
