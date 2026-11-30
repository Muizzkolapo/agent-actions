"""Edits to a tool's `args` stay visible, and each call gets its own copy of them.

- Each record's call gets a fresh copy of a list in `args`, so what one call adds does not
  reach the next, and the stored stamp keeps the digest of the args as written.
- A YAML date and the same text quoted are different args, so a change between them is an edit.
- A retry that keeps a stamp written before `args_hash` existed stores the empty digest, not
  "not computed", so a later edit to `args` is still named.

The project is the one of ``test_a_tool_receives_the_args_its_action_names``; the tools here
are added beside its tools.
"""

import json

from tests._support.agac_cli import run_agac
from tests.integration.test_a_tool_receives_the_args_its_action_names import (
    WORKFLOW,
    _no_record_limit,  # noqa: F401
    _project,
    _run,
    _seen,
)

TOOLS = """import json
from pathlib import Path
from typing import Any

from agent_actions import udf_tool

ROOT = Path(__file__).resolve().parents[2]


def _saw(tool: str, **kwargs: Any) -> None:
    with (ROOT / "seen.jsonl").open("a") as handle:
        handle.write(json.dumps({"tool": tool, **kwargs}, default=repr) + "\\n")


@udf_tool()
def args_gather(data: dict[str, Any], seen_ids: list) -> dict[str, Any]:
    _saw("args_gather", seen_ids=list(seen_ids))
    seen_ids.append(data["source"]["page_id"])
    return {"o": data["source"]["page_id"]}


@udf_tool()
def args_since(data: dict[str, Any], since: Any) -> dict[str, Any]:
    _saw("args_since", since=since)
    return {"o": data["source"]["page_id"]}


@udf_tool()
def args_flaky(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    if data["source"]["page_id"] == "p1" and (ROOT / "fail_p1").exists():
        raise RuntimeError("p1 fails while fail_p1 exists")
    _saw("args_flaky", prefix=prefix)
    return {"o": prefix + data["source"]["page_id"]}
"""


def _with_tools(root):
    (root / "tools" / WORKFLOW / "more.py").write_text(TOOLS)
    return root


def _config(root):
    return root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"


def _status(root):
    return root / "agent_workflow" / WORKFLOW / "agent_io" / ".agent_status.json"


def test_each_call_gets_its_own_copy_of_a_list_in_args(tmp_path):
    root = _with_tools(
        _project(
            tmp_path, "    args: { seen_ids: [] }\n", "    kind: tool\n    impl: args_gather\n"
        )
    )

    code, output = _run(root)
    assert code == 0, output
    code, output = _run(root, fresh=False)

    assert code == 0, output
    assert [s["seen_ids"] for s in _seen(root) if s["tool"] == "args_gather"] == [[], []]
    assert "edited since it completed" not in output


def test_a_date_quoted_as_text_is_an_edit_of_the_args(tmp_path):
    root = _with_tools(
        _project(
            tmp_path, "    args: { since: 2024-01-02 }\n", "    kind: tool\n    impl: args_since\n"
        )
    )
    code, output = _run(root)
    assert code == 0, output
    _config(root).write_text(
        _config(root).read_text().replace("since: 2024-01-02", "since: '2024-01-02'")
    )

    code, output = _run(root, fresh=False)

    assert code == 0, output
    assert "stamp was edited since it completed (tool arguments)" in output


def test_a_retry_over_a_stamp_from_before_args_still_names_a_later_edit(tmp_path):
    root = _with_tools(_project(tmp_path, "", "    kind: tool\n    impl: args_flaky\n"))
    (root / "fail_p1").write_text("")
    _run(root)
    status = json.loads(_status(root).read_text())
    status["stamp"].pop("args_hash")
    status["stamp"].get("answered_under", {}).pop("args_hash", None)
    _status(root).write_text(json.dumps(status))
    (root / "fail_p1").unlink()

    result = run_agac(root, "retry", "-a", WORKFLOW)

    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(_status(root).read_text())["stamp"]["args_hash"] == ""
    _config(root).write_text(
        _config(root)
        .read_text()
        .replace("    impl: args_flaky\n", "    impl: args_flaky\n    args: { prefix: 'Z-' }\n")
    )
    code, output = _run(root, fresh=False)
    assert code == 0, output
    assert "stamp was edited since it completed (tool arguments)" in output
