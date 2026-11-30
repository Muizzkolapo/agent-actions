"""An edit to `args` stays named when a run holds an action to a stamp from before
`args_hash`: a reopen after staged input changed, and a resume of a failed action.

The project and tools are those of ``test_tool_args_edits_survive_retries_and_copies``.
"""

import json

from tests.integration.test_a_tool_receives_the_args_its_action_names import (
    WORKFLOW,
    _no_record_limit,  # noqa: F401
    _project,
    _run,
)
from tests.integration.test_tool_args_edits_survive_retries_and_copies import (
    _config,
    _status,
    _with_tools,
)

EDITED = "stamp was edited since it completed (tool arguments)"


def _a_stamp_from_before_args(tmp_path, **stamp):
    root = _with_tools(_project(tmp_path, "", "    kind: tool\n    impl: args_flaky\n"))
    code, output = _run(root)
    assert code == 0, output
    status = json.loads(_status(root).read_text())
    status["stamp"].pop("args_hash")
    status["stamp"].get("answered_under", {}).pop("args_hash", None)
    status["stamp"].update(stamp)
    _status(root).write_text(json.dumps(status))
    _config(root).write_text(
        _config(root)
        .read_text()
        .replace("    impl: args_flaky\n", "    impl: args_flaky\n    args: { prefix: 'Z-' }\n")
    )
    return root


def test_a_reopen_after_new_staged_input_keeps_the_edit_named(tmp_path):
    root = _a_stamp_from_before_args(tmp_path)
    staging = root / "agent_workflow" / WORKFLOW / "agent_io" / "staging" / "pages.json"
    pages = json.loads(staging.read_text())
    staging.write_text(json.dumps([*pages, {"page_id": "p2", "page_content": "c"}]))
    code, output = _run(root, fresh=False)
    assert code == 0, output

    code, output = _run(root, fresh=False)

    assert code == 0, output
    assert EDITED in output


def test_a_resume_of_a_failed_action_keeps_the_edit_named(tmp_path):
    root = _a_stamp_from_before_args(tmp_path, status="failed")
    code, output = _run(root, fresh=False)
    assert code == 0, output

    code, output = _run(root, fresh=False)

    assert code == 0, output
    assert EDITED in output
