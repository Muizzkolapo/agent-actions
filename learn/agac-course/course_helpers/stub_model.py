"""A small local model server that speaks the OpenAI chat API, for offline lessons.

The sandbox mock answers every call, but its answers do not follow what a prompt asks.
Some lessons need answers that do follow it, such as a repair that uses a rule's hint,
or a better prompt that scores higher. This server stands in for a real model: a Python
function you give it decides each answer from the request's text.

agac reaches it through an ``endpoints:`` entry in ``agent_actions.yml``::

    endpoints:
      local:
        url: http://127.0.0.1:<port>/v1
        auth: none

and actions that set ``model_vendor: local``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# answer(prompt_text, schema_properties, model_name) -> a dict (JSON reply) or a str (raw text)
Answer = Callable[[str, dict[str, Any], str], "dict[str, Any] | str"]


def schema_default(properties: dict[str, Any]) -> dict[str, Any]:
    """A reply that fits the schema: the first enum value, 1, true, an empty list, or a text."""
    reply: dict[str, Any] = {}
    for name, spec in properties.items():
        spec = spec if isinstance(spec, dict) else {}
        if spec.get("enum"):
            reply[name] = spec["enum"][0]
        elif spec.get("type") in ("integer", "number"):
            reply[name] = 1
        elif spec.get("type") == "boolean":
            reply[name] = True
        elif spec.get("type") == "array":
            reply[name] = []
        else:
            reply[name] = f"{name} text"
    return reply


class StubModel:
    """One local server. ``calls`` keeps (model, prompt text) of every request, in order."""

    def __init__(self, answer: Answer | None = None) -> None:
        self.answer = answer or (lambda text, props, model: schema_default(props))
        self.calls: list[tuple[str, str]] = []
        self._server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        assert self._server is not None, "start() the server first"
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def endpoint_yaml(self, name: str = "local") -> str:
        """The ``endpoints:`` block that points agac at this server."""
        return f"endpoints:\n  {name}:\n    url: {self.url}\n    auth: none\n"

    def start(self) -> "StubModel":
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "StubModel":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def count(self, model: str | None = None) -> int:
        """How many calls the server answered, for one model or for all."""
        return sum(1 for m, _ in self.calls if model is None or m == model)


def _handler(stub: StubModel) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # keep the notebook output clean
            pass

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            model = str(body.get("model", ""))
            text = "\n".join(str(m.get("content") or "") for m in body.get("messages") or [])
            schema = ((body.get("response_format") or {}).get("json_schema") or {}).get("schema") or {}
            stub.calls.append((model, text))
            reply = stub.answer(text, schema.get("properties") or {}, model)
            content = reply if isinstance(reply, str) else json.dumps(reply)
            payload = {
                "id": "local-1",
                "object": "chat.completion",
                "created": 0,
                "model": model,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": len(text) // 4, "completion_tokens": len(content) // 4,
                          "total_tokens": (len(text) + len(content)) // 4},
            }
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler
