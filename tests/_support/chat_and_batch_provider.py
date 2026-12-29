"""A stand-in for a provider with chat and batches."""

import json
import re
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse


class Provider(ThreadingHTTPServer):
    """Files, batches and chat answers.

    *asked* gives the question of a request, and *answer* the object that the model answers it
    with, or its text when that is no JSON.
    """

    def __init__(
        self,
        asked: Callable[[dict], str],
        answer: Callable[[str], dict | str],
    ) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.files: dict[str, bytes] = {}
        self.batches: list[dict] = []
        self.done = False
        self.asked, self.answer = asked, answer

    def view(self, batch: dict) -> dict:
        if self.done and batch["status"] == "in_progress":
            batch["status"] = "completed"
            lines = []
            for line in map(json.loads, self.files[batch["input_file_id"]].splitlines()):
                response = {"status_code": 200, "body": self.completion(self.asked(line["body"]))}
                lines.append(json.dumps({"custom_id": line["custom_id"], "response": response}))
            batch["output_file_id"] = f"{batch['id']}-answers"
            self.files[batch["output_file_id"]] = "\n".join(lines).encode()
        return batch

    def completion(self, question: str) -> dict:
        said = self.answer(question)
        content = said if isinstance(said, str) else json.dumps(said)
        message = {"role": "assistant", "content": content}
        return {
            "id": "c",
            "object": "chat.completion",
            "created": 1,
            "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }


class _Handler(BaseHTTPRequestHandler):
    server: Provider

    def _say(self, body: dict | bytes) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass  # The command was killed.

    def do_POST(self) -> None:
        api = self.server
        body = self.rfile.read(int(self.headers["content-length"]))
        if self.path == "/files":
            found = re.search(r"boundary=(\S+)", self.headers["content-type"])
            assert found
            part = next(p for p in body.split(f"--{found[1]}".encode()) if b"filename=" in p)
            file_id = f"file-{len(api.files)}"
            api.files[file_id] = part.split(b"\r\n\r\n", 1)[1].removesuffix(b"\r\n")
            about = {"bytes": 1, "created_at": 1, "filename": "f", "purpose": "batch"}
            self._say({"id": file_id, "object": "file", "status": "processed", **about})
            return
        asked = json.loads(body)
        if self.path == "/chat/completions":
            self._say(api.completion(api.asked(asked)))
            return
        batch = {
            "id": f"batch-{len(api.batches)}",
            "object": "batch",
            "created_at": 1000 + len(api.batches),
            "status": "in_progress",
            "completion_window": "24h",
            "endpoint": asked["endpoint"],
            "input_file_id": asked["input_file_id"],
            "metadata": asked.get("metadata"),
        }
        api.batches.append(batch)
        self._say(batch)

    def do_GET(self) -> None:
        api = self.server
        path = urlparse(self.path).path
        if path == "/batches":
            held = [api.view(batch) for batch in reversed(api.batches)]
            self._say({"object": "list", "data": held, "has_more": False})
        elif path.startswith("/batches/"):
            wanted = path.rsplit("/", 1)[1]
            self._say(api.view(next(b for b in api.batches if b["id"] == wanted)))
        else:
            self._say(api.files[path.split("/")[2]])

    def log_message(self, *args: object) -> None:
        pass
