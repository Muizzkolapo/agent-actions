"""What a session says when its server stops or closes its input, and what it closes."""

import sys

import pytest

from agent_actions.llm.providers.mcp.session import McpError, McpSession

ANSWER_ONE = (
    "import json, sys\n"
    "line = sys.stdin.readline()\n"
    "print(json.dumps({'jsonrpc': '2.0', 'id': json.loads(line)['id'], 'result': {}}),"
    " flush=True)\n"
)


def _answer(lines: int) -> str:
    return ANSWER_ONE * lines


@pytest.mark.parametrize("order", ["as it comes", "seen stopped", "found at the write"])
def test_a_server_that_stops_after_initialize_is_named_by_the_next_request(
    tmp_path, monkeypatch, order
):
    server = McpSession("dead", sys.executable, ["-c", _answer(1)], cwd=tmp_path)
    if order != "as it comes":
        notify = McpSession._notify

        def slow_notify(self, method):
            self._process.wait()
            if order == "found at the write":
                self._process.poll = lambda: None
            notify(self, method)

        monkeypatch.setattr(McpSession, "_notify", slow_notify)

    try:
        with pytest.raises(
            McpError, match=r"^MCP server 'dead' did not answer tools/list: it stopped$"
        ):
            server.start()
    finally:
        server.close()


def test_a_server_that_closes_its_input_and_runs_on_is_not_said_to_have_stopped(tmp_path):
    stop = tmp_path / "stop"
    script = (
        "import json, os, sys, time\n"
        "sys.stdin.readline()\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': 1, 'result': {}}), flush=True)\n"
        "sys.stdin.readline()\n"
        "sys.stdin.readline()\n"
        "os.close(0)\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': 2, 'result': {'tools': []}}), flush=True)\n"
        f"while not os.path.exists({str(stop)!r}):\n"
        "    time.sleep(0.02)\n"
    )
    server = McpSession("deaf", sys.executable, ["-c", script], cwd=tmp_path)

    try:
        server.start()
        with pytest.raises(McpError) as raised:
            server.call_tool("lookup", {}, timeout=5)
        assert server._process.poll() is None
        said = str(raised.value)
        assert said.startswith(
            "MCP server 'deaf' did not take tools/call: it closed its input while still running"
        )
        assert "Broken pipe" in said
    finally:
        stop.touch()
        server.close()


def test_closing_a_session_whose_server_exited_closes_its_pipes(tmp_path):
    server = McpSession("dead", sys.executable, ["-c", "import sys; sys.exit(3)"], cwd=tmp_path)
    with pytest.raises(McpError, match="did not answer initialize: it stopped"):
        server.start()
    server._process.wait()

    server.close()

    assert server._process.returncode == 3
    assert server._process.stdin.closed
    assert server._process.stdout.closed
