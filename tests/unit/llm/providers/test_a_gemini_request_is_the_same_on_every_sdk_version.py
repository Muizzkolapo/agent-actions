"""A Gemini request reaches the same API, and fails the same way, on google-genai 1.x to 3.x.

google-genai 3 calls the v1 API by default where 1.x and 2.x called v1beta, and sends its
requests through httpx2, whose transport errors are not httpx's.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from unittest.mock import patch

import httpx2
import pytest
from google.genai import errors as genai_errors

from agent_actions.errors import NetworkError
from agent_actions.llm.providers import client_base
from agent_actions.llm.providers.error_wrapper import VendorErrorMapping, wrap_vendor_error
from agent_actions.llm.providers.gemini.batch_client import GeminiBatchClient
from agent_actions.llm.providers.gemini.client import GeminiClient
from agent_actions.processing.recovery.retry import is_retriable_error

_REQUEST = httpx2.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models")

HTTPX2_TRANSPORT_FAILURES = [
    httpx2.ConnectError("refused", request=_REQUEST),
    httpx2.ReadError("read failed", request=_REQUEST),
    httpx2.RemoteProtocolError("closed mid-response", request=_REQUEST),
    httpx2.ReadTimeout("read timed out", request=_REQUEST),
]


def _ids(failure: Exception) -> str:
    return type(failure).__name__


@pytest.mark.parametrize("failure", HTTPX2_TRANSPORT_FAILURES, ids=_ids)
def test_an_httpx2_transport_failure_is_a_retriable_network_error(failure):
    wrapped = wrap_vendor_error(failure, "m", VendorErrorMapping(vendor_name="gemini"))

    assert isinstance(wrapped, NetworkError)
    assert is_retriable_error(wrapped)


@pytest.mark.parametrize("failure", HTTPX2_TRANSPORT_FAILURES, ids=_ids)
def test_a_gemini_batch_status_check_lost_in_httpx2_is_asked_again(failure):
    client = GeminiBatchClient(api_key="test")

    def fetch_status(batch_id: str) -> str:
        raise failure

    client._fetch_status = fetch_status
    with pytest.raises(ConnectionError) as raised:
        client.check_status("batch-1")

    assert raised.value.__cause__ is failure


def test_a_gemini_batch_status_the_server_cannot_answer_is_asked_again():
    error = genai_errors.ServerError(503, {"error": {"code": 503, "message": "", "status": ""}})
    client = GeminiBatchClient(api_key="test")

    def fetch_status(batch_id: str) -> str:
        raise error

    client._fetch_status = fetch_status
    with pytest.raises(ConnectionError):
        client.check_status("batch-1")


class _GeminiServer:
    """Answers every generateContent request with one JSON answer; keeps each path."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        paths = self.paths

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                paths.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {"role": "model", "parts": [{"text": '{"a": 1}'}]},
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1},
                    }
                ).encode()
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
def gemini_server(monkeypatch):
    server = _GeminiServer()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", server.url)
    monkeypatch.setattr(client_base, "_client_cache", {})
    try:
        yield server
    finally:
        server.close()


def test_an_online_gemini_request_calls_the_v1beta_api(gemini_server):
    config = {"model_name": "gemini-x", "agent_type": "act", "json_mode": True}
    with patch(
        "agent_actions.output.response.response_builder.ResponseBuilder.record_usage_and_event"
    ):
        GeminiClient.call_json("k", config, "p", {"t": "x"}, None)

    assert gemini_server.paths == ["/v1beta/models/gemini-x:generateContent"]
