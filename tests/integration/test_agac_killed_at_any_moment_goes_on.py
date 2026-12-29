"""`agac run` killed (SIGKILL) at moments a seed chooses: the next commands end the run, nothing
is lost, and nothing is bought twice but the answer or the batch that was on its way.

The moments: each write, rename and removal of a file, each commit of a database, and each
batch and answer that the provider gave and nobody read. `AGAC_KILL_SEED` gives a seed of an
earlier test run again, `AGAC_KILL_MOMENTS` how many moments to try (0: every one).
"""

import json
import os
import random
import re
import signal
import sqlite3
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from tests._support.agac_cli import run_agac

SEED = int(os.environ.get("AGAC_KILL_SEED") or random.randrange(10_000))
MOMENTS = int(os.environ.get("AGAC_KILL_MOMENTS", "8"))
TOPICS = ["a1", "a2", "a3"]
WORKFLOW = """\
name: orders
description: "Each kind of effect"
version: "0.1.0"
defaults:
  json_mode: true
  model_vendor: openai
  model_name: gpt-4o-mini
  api_key: OPENAI_API_KEY
  data_source:
    type: database
    connection: shop
    sql: SELECT id, topic FROM orders
actions:
  - name: extract
    intent: "Extract"
    run_mode: batch
    prompt: "ASK extract {{ source.topic }}"
    schema: { answer: string }
    context_scope: { observe: [source.topic] }
  - name: label
    dependencies: [extract]
    intent: "Label"
    run_mode: online
    prompt: "ASK label {{ source.topic }}"
    schema: { answer: string }
    context_scope: { observe: [source.topic, extract.answer] }
  - name: stamp
    dependencies: [label]
    kind: tool
    impl: stamp
    intent: "Stamp"
    schema: { answer: string }
    context_scope: { observe: [source.topic, label.answer] }
"""
TOOL = """\
from agent_actions import udf_tool


@udf_tool()
def stamp(data):
    return {"answer": "stamped " + data["label"]["answer"]}
"""
# Runs in the command before agac: it counts the moments, and kills the command at KILL_AT.
KILLER = """\
import os, signal, sqlite3, sys, threading

at, log = int(os.environ["KILL_AT"]), open(os.environ["KILL_LOG"], "a", buffering=1)
writes, own, seen = os.O_WRONLY | os.O_RDWR | os.O_CREAT, os.getpid(), [0]
log.write(f"pid {own}\\n")
lock = threading.Lock()


def moment(what):
    if os.getpid() != own:
        return
    with lock:
        seen[0] += 1
        log.write(f"{what}\\n")
        if seen[0] == at:
            os.kill(own, signal.SIGKILL)


def hook(event, args):
    if event == "open" and isinstance(args[0], str) and (args[2] or 0) & writes:
        if not args[0].startswith("/dev"):
            moment(f"open {args[0]}")
    elif event in ("os.rename", "os.remove", "os.mkdir", "os.rmdir"):
        moment(f"{event} {args[0]}")


def said(sql):
    if sql.lstrip().upper().startswith(("COMMIT", "END", "RELEASE")):
        moment(f"before {sql[:20]}")


def connect(*args, real=sqlite3.connect, **kwargs):
    connection = real(*args, **kwargs)
    connection.set_trace_callback(said)
    return connection


sqlite3.connect = connect
sys.addaudithook(hook)
"""


class Provider(ThreadingHTTPServer):
    """Files, batches and chat answers. It kills the command after its *kill_at*-th work."""

    def __init__(self, kill_at: int, log: Path) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.files: dict[str, bytes] = {}
        self.batches: list[dict] = []
        self.answers: list[str] = []
        self.done = False
        self.works, self.kill_at, self.log = 0, kill_at, log

    def worked(self) -> None:
        self.works += 1
        if self.works == self.kill_at:
            pid = re.findall(r"^pid (\d+)$", self.log.read_text(), re.MULTILINE)[-1]
            os.kill(int(pid), signal.SIGKILL)

    def bought(self) -> Counter[str]:
        """How often each question was answered, in a batch or online."""
        lines = [li for b in self.batches for li in self.files[b["input_file_id"]].splitlines()]
        return Counter([_asked(json.loads(line)["body"]) for line in lines] + self.answers)

    def view(self, batch: dict) -> dict:
        if self.done and batch["status"] == "in_progress":
            output = f"{batch['id']}-out"
            batch.update(status="completed", output_file_id=output)
            lines = [json.loads(li) for li in self.files[batch["input_file_id"]].splitlines()]
            self.files[output] = "\n".join(
                json.dumps(
                    {
                        "custom_id": line["custom_id"],
                        "response": {"status_code": 200, "body": _answer(_asked(line["body"]))},
                    }
                )
                for line in lines
            ).encode()
        return batch


def _asked(body: dict) -> str:
    found = re.search(r"ASK (\w+ \w+)", json.dumps(body["messages"]))
    assert found
    return found[1]


def _answer(asked: str) -> dict:
    message = {"role": "assistant", "content": json.dumps({"answer": asked})}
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
            api.worked()
            about = {"bytes": 1, "created_at": 1, "filename": "f", "purpose": "batch"}
            self._say({"id": file_id, "object": "file", "status": "processed", **about})
            return
        asked = json.loads(body)
        if self.path == "/chat/completions":
            question = _asked(asked)
            api.answers.append(question)
            api.worked()
            self._say(_answer(question))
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
        api.worked()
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


def _make(root: Path) -> None:
    (root / "agent_workflow/orders/agent_config").mkdir(parents=True)
    (root / "agent_workflow/orders/agent_io").mkdir()
    for name in ("tools", "schema"):
        (root / name).mkdir()
    (root / "agent_actions.yml").write_text(
        "default_agent_config: {model_name: mock}\nschema_path: schema\ntool_path: [tools]\n"
        "connections:\n  shop:\n    type: sqlite\n    path: shop.db\n"
    )
    (root / "tools/stamp.py").write_text(TOOL)
    (root / "agent_workflow/orders/agent_config/orders.yml").write_text(WORKFLOW)
    _shop(root, "CREATE TABLE orders (id INTEGER, topic TEXT)")
    for number, topic in enumerate(TOPICS, 1):
        _shop(root, f"INSERT INTO orders VALUES ({number}, '{topic}')")


def _shop(root: Path, statement: str) -> list:
    connection = sqlite3.connect(root / "shop.db")
    try:
        with connection:
            return connection.execute(statement).fetchall()
    finally:
        connection.close()


def _answers(root: Path, action: str) -> list[str]:
    field = f"content.{action}.answer"
    said = run_agac(root, "records", "-w", "orders", "-A", action, "--field", field)
    assert said.returncode == 0, said.stderr
    return sorted(json.loads(said.stdout))


def _run_until_it_ends(root: Path, kill_at: int = 0, kill_after_work: int = 0) -> dict:
    """The run, by one command after another, one of which is killed at its moment.

    *kill_at* counts over all commands, *kill_after_work* the answers of the provider.
    """
    _make(root)
    log = root.with_suffix(".log")
    log.touch()
    api = Provider(kill_after_work, log)
    threading.Thread(target=api.serve_forever, daemon=True).start()
    codes: list[int] = []
    said = ""
    try:
        while (not codes or codes[-1] != 0) and len(codes) < 6:
            before = _moments(log)
            env = {
                "OPENAI_API_KEY": "not-used",
                "OPENAI_BASE_URL": f"http://127.0.0.1:{api.server_address[1]}",
                "KILL_AT": str(max(kill_at - len(before), 0)),
                "KILL_LOG": str(log),
            }
            done = run_agac(root, "run", "-w", "orders", env=env, stand_in=KILLER)
            codes.append(done.returncode)
            said += done.stdout + done.stderr
            api.done = api.done or done.returncode == 4
    finally:
        api.shutdown()
        api.server_close()
    return {
        "codes": codes,
        "said": said,
        "moments": _moments(log),
        "works": api.works,
        "bought": api.bought(),
        "stamped": _answers(root, "stamp"),
        "labelled": _answers(root, "label"),
    }


def _moments(log: Path) -> list[str]:
    return [line for line in log.read_text().splitlines() if not line.startswith("pid ")]


def test_a_run_goes_on_after_a_kill_at_any_moment(tmp_path):
    whole = _run_until_it_ends(tmp_path / "whole")
    assert whole["codes"] == [4, 0], whole["said"]
    assert whole["stamped"] == [f"stamped label {topic}" for topic in TOPICS]
    assert whole["labelled"] == [f"label {topic}" for topic in TOPICS]
    assert set(whole["bought"].values()) == {1}
    sent = {name: 1 for name in whole["bought"] if name.startswith("extract")}

    every = [("kill_at", n + 1) for n in range(len(whole["moments"]))]
    after = [("kill_after_work", n + 1) for n in range(whole["works"])]
    chosen = every + after
    if MOMENTS:
        # Half of them where money is spent: they are few among the writes.
        dice, half = random.Random(SEED), min(MOMENTS // 2, len(after))
        chosen = dice.sample(every, MOMENTS - half) + dice.sample(after, half)
    print(f"AGAC_KILL_SEED={SEED}: {len(chosen)} of {len(every + after)} moments")
    for number, (how, moment) in enumerate(chosen):
        root = tmp_path / f"{number}"
        cut = _run_until_it_ends(root, **{how: moment})
        where = f"AGAC_KILL_SEED={SEED}, {how}={moment}, after {cut['moments'][-1:]}"
        if signal.SIGKILL not in {-code for code in cut["codes"]}:
            continue  # Threads change the number of moments a little: the last ones can miss.
        assert cut["codes"][-1] == 0, f"{where}: {cut['codes']} {cut['said']}"
        assert (cut["stamped"], cut["labelled"]) == (whole["stamped"], whole["labelled"]), where
        twice = cut["bought"] - whole["bought"]
        assert cut["bought"].keys() == whole["bought"].keys(), where
        # What was on its way is bought again: one online answer, or the batch.
        assert twice in ({}, *({name: 1} for name in twice), sent), (where, twice)
        history = json.loads((root / "artefact/runs.json").read_text())["executions"]
        assert "running" not in {run["status"] for run in history}, where
