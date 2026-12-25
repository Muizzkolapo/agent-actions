"""An Anthropic request names API version 2023-06-01, on every SDK version.

Each SDK release sends a version of its own. The newer 2026-10-21 refuses temperature,
top_p and top_k on every model.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest.mock import patch

import pytest

from agent_actions.llm.providers import client_base
from agent_actions.llm.providers.anthropic.batch_client import AnthropicBatchClient
from agent_actions.llm.providers.anthropic.client import AnthropicClient
from agent_actions.validation.preflight.key_verifier import ProbeTarget, _probe_anthropic

_MESSAGE = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-4-5",
    "content": [{"type": "text", "text": "hi"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}

_BATCH = {
    "id": "msgbatch_1",
    "type": "message_batch",
    "processing_status": "in_progress",
    "request_counts": {
        "processing": 1,
        "succeeded": 0,
        "errored": 0,
        "canceled": 0,
        "expired": 0,
    },
    "created_at": "2026-12-24T00:00:00Z",
    "expires_at": "2026-12-25T00:00:00Z",
    "ended_at": None,
    "archived_at": None,
    "cancel_initiated_at": None,
    "results_url": None,
}


class _AnthropicServer:
    """Answers a message and a batch request; keeps each request's path, headers and body."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, Any, dict[str, Any]]] = []
        requests = self.requests

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._answer({}, {"data": [], "has_more": False})

            def do_POST(self) -> None:
                sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                self._answer(sent, _BATCH if self.path.endswith("/batches") else _MESSAGE)

            def _answer(self, sent: dict[str, Any], answer: dict[str, Any]) -> None:
                requests.append((self.path.partition("?")[0], self.headers, sent))
                body = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def anthropic_server(monkeypatch):
    server = _AnthropicServer()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    monkeypatch.setattr(client_base, "_client_cache", {})
    try:
        yield server
    finally:
        server.close()


def _ask_online(**settings: Any) -> None:
    config = {"model_name": "claude-haiku-4-5", "agent_type": "act", "temperature": 0.3}
    with patch(
        "agent_actions.output.response.response_builder.ResponseBuilder.record_usage_and_event"
    ):
        AnthropicClient.call_non_json("k", {**config, **settings}, "p", {"t": "x"})


def _versions(server: _AnthropicServer) -> list[str]:
    ((_, headers, _body),) = server.requests
    return headers.get_all("anthropic-version")


def test_an_online_request_with_a_temperature_names_the_version_that_takes_it(anthropic_server):
    _ask_online()

    ((path, _headers, body),) = anthropic_server.requests
    assert (path, body["temperature"]) == ("/v1/messages", 0.3)
    assert _versions(anthropic_server) == ["2023-06-01"]


def test_extra_headers_change_the_version_of_an_online_request(anthropic_server):
    _ask_online(vendor_params={"extra_headers": {"anthropic-version": "2026-10-21"}})

    assert _versions(anthropic_server) == ["2026-10-21"]


@pytest.mark.parametrize("api_key", ["k", None], ids=["given_key", "key_of_the_environment"])
def test_a_batch_request_with_a_temperature_names_the_version_that_takes_it(
    anthropic_server, tmp_path, api_key
):
    client = AnthropicBatchClient(api_key=api_key)
    tasks = client.prepare_tasks(
        [{"target_id": "r1", "content": {"t": "x"}, "prompt": "p"}],
        {"model_name": "claude-haiku-4-5", "json_mode": False, "temperature": 0.3},
    )

    client.submit_batch(tasks, "batch", str(tmp_path))

    ((path, _headers, body),) = anthropic_server.requests
    assert path == "/v1/messages/batches"
    assert body["requests"][0]["params"]["temperature"] == 0.3
    assert _versions(anthropic_server) == ["2023-06-01"]


def test_the_key_check_names_the_same_version(anthropic_server):
    assert _probe_anthropic(ProbeTarget(vendor="anthropic", api_key="k", base_url=None)).ok

    ((path, _headers, _body),) = anthropic_server.requests
    assert path == "/v1/models"
    assert _versions(anthropic_server) == ["2023-06-01"]
