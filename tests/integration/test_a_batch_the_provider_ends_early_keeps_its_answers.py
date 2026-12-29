"""The answers of a batch its provider ended early are kept, and only the rest is sent again.

A batch that expires, is cancelled or fails with part of its requests answered bills those
answers and keeps them in its output file. agac read nothing of it and sent every request
again, so the customer paid for them twice. Each pass is an `agac run` through the CLI with
the vendor's SDK against a local server that stands in for the Batch API.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterator
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from tests._support.agac_cli import run_agac

WORKFLOW = "labels"
PAGES = ["p1", "p2", "p3", "p4"]
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
# 1000 tokens in at $2 a million and 100 out at $10 a million, at half price in a batch.
COST_OF_ONE = 0.0015


class _Provider(ThreadingHTTPServer):
    """*ends* holds how each batch ends, in the order sent: its status and how many of its
    requests are answered. One past the list completes."""

    def __init__(self, *ends: tuple[str, int]) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.ends = ends
        self.deleted: set[str] = set()
        self.files: dict[str, list[dict]] = {}
        self.sent: list[list[dict]] = []

    @property
    def env(self) -> dict[str, str]:
        url = f"http://127.0.0.1:{self.server_address[1]}"
        return {
            "OPENAI_API_KEY": "not-used",
            "OPENAI_BASE_URL": f"{url}/openai/v1",
            "GROQ_API_KEY": "not-used",
            "GROQ_BASE_URL": url,
        }

    def pages_sent(self) -> list[list[str]]:
        return [
            sorted(re.search(r"page (p\d)", json.dumps(line["body"])).group(1) for line in lines)
            for lines in self.sent
        ]

    def batch(self, number: int, *, just_sent: bool = False) -> dict:
        lines = self.sent[number]
        batch = {
            "id": f"batch-{number}",
            "object": "batch",
            "endpoint": "/v1/chat/completions",
            "input_file_id": f"in-{number}",
            "completion_window": "24h",
            "created_at": number,
            "status": "in_progress",
        }
        if just_sent:
            return batch
        ended = self.ends[number] if number < len(self.ends) else ("completed", len(lines))
        batch["status"], answered = ended
        counts = {"total": len(lines), "completed": answered, "failed": 0}
        batch["request_counts"] = counts
        if answered:
            batch["output_file_id"] = f"out-{number}"
            self.files[f"out-{number}"] = [_answered(line) for line in lines[:answered]]
        return batch


def _answered(line: dict) -> dict:
    message = {"role": "assistant", "content": json.dumps({"label": "ok"})}
    body = {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": USAGE,
    }
    return {
        "custom_id": line["custom_id"],
        "response": {"status_code": 200, "body": body},
        "error": None,
    }


class _Handler(BaseHTTPRequestHandler):
    server: _Provider

    def _answer(self, body: bytes | dict, status: int = 200) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["content-length"])).decode()
        if self.path.endswith("/files"):
            lines = re.findall(r'^\{"custom_id".*\}\r?$', raw, re.M)
            name = f"in-{len(self.server.files)}"
            self.server.files[name] = [json.loads(line) for line in lines]
            file = {"id": name, "object": "file", "bytes": 1, "created_at": 1}
            self._answer({**file, "filename": "i", "purpose": "batch", "status": "processed"})
            return
        self.server.sent.append(self.server.files[json.loads(raw)["input_file_id"]])
        self._answer(self.server.batch(len(self.server.sent) - 1, just_sent=True))

    def do_GET(self) -> None:
        if self.server.deleted & set(self.path.split("/")):
            error = {"message": "No such File object", "type": "invalid_request_error"}
            self._answer({"error": error}, 404)
        elif self.path.endswith("/content"):
            lines = self.server.files[self.path.split("/")[-2]]
            self._answer("\n".join(json.dumps(line) for line in lines).encode())
        elif "/batches/" in self.path:
            self._answer(self.server.batch(int(self.path.rsplit("-", 1)[1])))
        else:
            self._answer({"object": "list", "data": [], "has_more": False})

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def provider() -> Iterator:
    servers = []

    def serve(*ends: tuple[str, int]) -> _Provider:
        servers.append(_Provider(*ends))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
        return servers[-1]

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def _project(base: Path, *, vendor: str = "openai", more: str = "") -> Path:
    root = base / "project"
    directory = root / "agent_workflow" / WORKFLOW
    (directory / "agent_config").mkdir(parents=True)
    (directory / "agent_io" / "staging").mkdir(parents=True)
    (root / "schema").mkdir()
    prices = "{input: 2, output: 10, batch_discount: 0.5, as_of: 2026-12-01}"
    (root / "agent_actions.yml").write_text(
        f"default_agent_config: {{model_name: m}}\nschema_path: schema\nprices:\n  m: {prices}\n"
    )
    (directory / "agent_config" / f"{WORKFLOW}.yml").write_text(
        f"name: {WORKFLOW}\ndescription: Labels\nversion: '0.1.0'\n"
        f"defaults:\n  json_mode: true\n  model_vendor: {vendor}\n  model_name: m\n"
        f"  api_key: {vendor.upper()}_API_KEY\n"
        "  data_source: { type: local, folder: ./staging, file_type: [json] }\n"
        "actions:\n  - name: label\n    intent: Label\n    run_mode: batch\n"
        '    prompt: "Label page {{ source.page }}."\n'
        "    schema: { label: string }\n    context_scope: { observe: [source.page] }\n" + more
    )
    pages = [{"page": page} for page in PAGES]
    (directory / "agent_io" / "staging" / "pages.json").write_text(json.dumps(pages))
    (root / "budget.json").write_text(json.dumps({"budget_version": 1, "usd": 100}))
    return root


class _Pass:
    def __init__(self, root: Path, provider: _Provider) -> None:
        done = run_agac(root, "run", "-w", WORKFLOW, env=provider.env)
        self.code = done.returncode
        self.output = done.stdout + done.stderr


def _records(root: Path) -> dict[str, list[str]]:
    """The stored rows' pages by state, and the disposition of each record."""
    db = root / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    with closing(SQLiteBackend(str(db), workflow_name=WORKFLOW)) as store:
        store.initialize()
        found: dict[str, list[str]] = {}
        for row in store.get_disposition("label"):
            if row["record_id"] != "__node__":
                found.setdefault(row["disposition"], []).append(row["record_id"])
        return found


@pytest.mark.parametrize("vendor", ["openai", "groq"])
@pytest.mark.parametrize("status", ["expired", "cancelled", "failed"])
def test_only_the_requests_without_an_answer_are_sent_again(tmp_path, provider, vendor, status):
    root, api = _project(tmp_path, vendor=vendor), provider((status, 3))
    assert _Pass(root, api).code == 4

    ended = _Pass(root, api)
    assert ended.code == 1, ended.output
    assert "before it answered 1 of 4 requests" in " ".join(ended.output.split())
    kept = _records(root)
    assert {name: len(ids) for name, ids in kept.items()} == {"success": 3, "failed": 1}

    resent = _Pass(root, api)
    assert resent.code == 4, resent.output
    assert api.pages_sent() == [PAGES, ["p4"]]
    done = _Pass(root, api)
    assert done.code == 0, done.output
    assert len(api.sent) == 2
    records = _records(root)
    assert set(records) == {"success"}
    assert sorted(records["success"]) == sorted(kept["success"] + kept["failed"])


def test_a_batch_that_ended_with_no_answer_is_sent_again_whole(tmp_path, provider):
    root, api = _project(tmp_path), provider(("expired", 0))
    _Pass(root, api)
    ended = _Pass(root, api)
    assert ended.code == 1, ended.output
    assert _Pass(root, api).code == 4
    assert api.pages_sent() == [PAGES, PAGES]


def test_agac_retry_sends_only_the_requests_without_an_answer(tmp_path, provider):
    root, api = _project(tmp_path), provider(("expired", 2))
    _Pass(root, api)
    _Pass(root, api)
    retried = run_agac(root, "retry", "-w", WORKFLOW, env=api.env)
    assert retried.returncode == 4, retried.stdout + retried.stderr
    assert api.pages_sent() == [PAGES, ["p3", "p4"]]


def test_an_action_with_retry_sends_the_rest_in_the_same_pass(tmp_path, provider):
    """The retry batch that expires too keeps its answers as well."""
    more = "    retry: { enabled: true, max_attempts: 4 }\n"
    root = _project(tmp_path, more=more)
    api = provider(("expired", 1), ("expired", 2))
    codes = [_Pass(root, api) for _ in range(4)]
    assert [done.code for done in codes] == [4, 4, 4, 0], codes[-1].output
    first, second, third = api.pages_sent()
    assert (first, second, len(third)) == (PAGES, ["p2", "p3", "p4"], 1)
    assert set(_records(root)) == {"success"}


def test_a_repair_round_does_not_hide_the_requests_without_an_answer(tmp_path, provider):
    """The file waits for its repair round; the requests not reached are sent after it."""
    more = (
        "    expect:\n      repair: auto\n      max_iterations: 2\n      expectations:\n"
        "        - id: sized\n          type: word_count_between\n          field: label\n"
        "          params: { min: 5, max: 9 }\n"
    )
    root, api = _project(tmp_path, more=more), provider(("expired", 3))
    assert _Pass(root, api).code == 4
    repairing = _Pass(root, api)
    assert repairing.code == 4, repairing.output
    ended = _Pass(root, api)
    assert ended.code == 1, ended.output
    _Pass(root, api)
    assert api.pages_sent() == [PAGES, ["p1", "p2", "p3"], ["p4"]]


@pytest.mark.parametrize("vendor", ["openai", "groq"])
@pytest.mark.parametrize("deleted", ["out-0", "batch-0"])
def test_results_that_the_provider_deleted_are_said_to_be_gone(
    tmp_path, provider, vendor, deleted
):
    root, api = _project(tmp_path, vendor=vendor), provider()
    assert _Pass(root, api).code == 4
    api.deleted.add(deleted)

    gone = _Pass(root, api)
    said = " ".join(gone.output.split())
    if deleted == "batch-0":
        assert "The provider does not know batch batch-0" in said, gone.output
        assert "Give the key that sent it" in said, gone.output
        return
    assert "✗ label The provider no longer has the results of batch batch-0" in said, gone.output
    assert "Retry the run to send its requests again; they are paid again" in said, gone.output

    api.deleted.clear()
    assert _Pass(root, api).code == 4
    assert api.pages_sent() == [PAGES, PAGES]
    assert _Pass(root, api).code == 0


REPAIRED = (
    "    expect:\n      repair: auto\n      max_iterations: 2\n      expectations:\n"
    "        - id: sized\n          type: word_count_between\n          field: label\n"
    "          params: { min: 5, max: 9 }\n"
)


def _until_done(root, api, limit: int = 8) -> list[int]:
    codes: list[int] = []
    while len(codes) < limit and (not codes or codes[-1] not in (0, 3)):
        codes.append(_Pass(root, api).code)
    return codes


def test_a_repair_batch_whose_results_are_gone_holds_nothing_up(tmp_path, provider):
    """Its round counts as spent, and the answers of the main batch are stored."""
    root, api = _project(tmp_path, more=REPAIRED), provider()
    assert [_Pass(root, api).code for _ in range(2)] == [4, 4]
    api.deleted.add("out-1")

    gone = _Pass(root, api)
    assert gone.code == 1, gone.output
    assert "no longer has the results of batch batch-1" in " ".join(gone.output.split())
    assert _until_done(root, api)[-1] == 0
    assert len(_records(root)["success"]) == 4
    assert len(api.sent) == 2


def test_a_retry_batch_whose_results_are_gone_is_sent_again(tmp_path, provider):
    more = "    retry: { enabled: true, max_attempts: 3 }\n"
    root, api = _project(tmp_path, more=more), provider(("expired", 3))
    assert [_Pass(root, api).code for _ in range(2)] == [4, 4]
    api.deleted.add("out-1")

    assert _Pass(root, api).code == 1
    assert _until_done(root, api)[-1] == 0
    assert api.pages_sent() == [PAGES, ["p4"], ["p4"]]
    assert len(_records(root)["success"]) == 4


def test_a_file_that_no_batch_holds_is_sent_once_the_status_is_lost(tmp_path, provider):
    root, api = _project(tmp_path), provider()
    assert _Pass(root, api).code == 4
    io_dir = root / "agent_workflow" / WORKFLOW / "agent_io"
    (io_dir / ".agent_status.json").unlink()
    (io_dir / "staging" / "more.json").write_text(json.dumps([{"page": "p7"}, {"page": "p8"}]))

    assert _until_done(root, api)[-1] == 0
    assert api.pages_sent() == [PAGES, ["p7", "p8"]]
    assert {name: len(ids) for name, ids in _records(root).items()} == {"success": 6}


@pytest.mark.parametrize("option", [("--record", "r1"), ("--from", "label")])
def test_a_retry_of_a_named_record_does_not_run_the_workflow(tmp_path, provider, option):
    root, api = _project(tmp_path), provider()
    assert _Pass(root, api).code == 4
    retried = run_agac(root, "retry", "-w", WORKFLOW, *option, env=api.env)
    said = " ".join((retried.stdout + retried.stderr).split())
    assert retried.returncode == 4, said
    assert "Nothing to retry, but batch job(s) are still open for: label" in said
    assert set(_records(root)) == {"deferred"}


def test_a_request_not_reached_is_no_rule_that_failed(tmp_path, provider):
    """`on_exhausted: raise` is for a rule that failed; the rest is sent by the next run."""
    more = REPAIRED.replace("min: 5", "min: 1").replace(
        "repair: auto\n", "repair: auto\n      on_exhausted: raise\n"
    )
    root, api = _project(tmp_path, more=more), provider(("expired", 3))
    ended = [_Pass(root, api) for _ in range(2)][-1]
    assert ended.code == 1, ended.output
    assert "before it answered 1 of 4 requests" in " ".join(ended.output.split())
    assert _until_done(root, api)[-1] == 0
    assert api.pages_sent() == [PAGES, ["p4"]]
    assert set(_records(root)) == {"success"}


def test_a_repair_batch_that_ends_early_takes_no_answer_away(tmp_path, provider):
    root = _project(tmp_path, more=REPAIRED)
    api = provider(("completed", 4), ("expired", 2))
    codes = [_Pass(root, api) for _ in range(3)]
    assert [done.code for done in codes] == [4, 4, 0], codes[-1].output
    assert len(api.sent) == 2
    assert len(_records(root)["success"]) == 4
    shown = run_agac(root, "records", "-w", WORKFLOW, "--field", "content.label.label")
    assert json.loads(shown.stdout) == ["ok"] * 4


@pytest.mark.parametrize("given", ["flag", "variable", "variable-not-stored"])
def test_a_retry_that_collects_keeps_the_limit_of_the_run(tmp_path, provider, given):
    flag = given == "flag"
    root, api = _project(tmp_path), provider()
    (root / "tools").mkdir()
    (root / "tools" / "read.py").write_text(
        "from agent_actions import udf_tool\n\n\n@udf_tool()\ndef read(data):\n"
        '    return {"page": data["source"]["page"]}\n'
    )
    project = root / "agent_actions.yml"
    project.write_text(project.read_text() + "tool_path: [tools]\n")
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    read = (
        "actions:\n  - name: read\n    intent: Read\n    kind: tool\n    impl: read\n"
        "    schema: { page: string }\n    context_scope: { observe: [source.page] }\n"
    )
    batch = config.read_text().replace("source.page", "read.page")
    batch = batch.replace("    intent: Label\n", "    intent: Label\n    dependencies: [read]\n")
    config.write_text(batch.replace("actions:\n", read))
    options = ("--record-limit", "2") if flag else ()
    env = api.env if flag else {**api.env, "AGAC_RECORD_LIMIT": "2"}
    limited = run_agac(root, "run", "-w", WORKFLOW, *options, env=env)
    assert limited.returncode == 4, limited.stdout + limited.stderr
    if given == "variable-not-stored":
        db = _io(root) / "store" / f"{WORKFLOW}.db"
        with closing(SQLiteBackend(str(db), workflow_name=WORKFLOW)) as store:
            store.initialize()
            store.delete_metadata("run_options")

    retried = run_agac(root, "retry", "-w", WORKFLOW, env=api.env)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert api.pages_sent() == [["p1", "p2"]]
    assert len(_records(root)["success"]) == 2


def test_a_retry_names_an_open_batch_of_an_action_that_was_removed(tmp_path, provider):
    more = (
        "  - name: other\n    intent: Label\n    run_mode: batch\n"
        '    prompt: "Other {{ source.page }}: page {{ source.page }}"\n'
        "    schema: { label: string }\n    context_scope: { observe: [source.page] }\n"
    )
    root, api = _project(tmp_path, more=more), provider()
    assert _Pass(root, api).code == 4
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(config.read_text().replace(more, ""))
    assert _Pass(root, api).code == 0

    for option in ((), ("--from", "label")):
        retried = run_agac(root, "retry", "-w", WORKFLOW, *option, env=api.env)
        said = " ".join(retried.stdout.split())
        assert retried.returncode == 0, said + retried.stderr
        assert "open for other, which this workflow does not run any more" in said
        assert "Nothing to retry" in said


def _io(root: Path) -> Path:
    return root / "agent_workflow" / WORKFLOW / "agent_io"


@pytest.mark.parametrize("staged_first", [True, False])
def test_records_staged_after_a_lost_status_file_are_answered(tmp_path, provider, staged_first):
    root, api = _project(tmp_path), provider()
    assert _Pass(root, api).code == 4
    (_io(root) / ".agent_status.json").unlink()
    if not staged_first:
        assert _Pass(root, api).code == 0
    (_io(root) / "staging" / "more.json").write_text(json.dumps([{"page": "p7"}]))

    assert _until_done(root, api)[-1] == 0

    assert api.pages_sent() == [PAGES, ["p7"]]
    assert "was edited since" not in " ".join(_Pass(root, api).output.split())


def test_a_lost_status_file_and_a_file_limit_send_no_failed_request_again(
    tmp_path, provider, monkeypatch
):
    root, api = _project(tmp_path), provider()

    def answered(line, real=_answered):
        out = real(line)
        if "page p2" in json.dumps(line["body"]):
            out["response"]["body"]["choices"][0]["message"]["content"] = "not json"
        return out

    monkeypatch.setitem(globals(), "_answered", answered)
    (_io(root) / "staging" / "z.json").write_text(json.dumps([{"page": "p7"}]))
    run = ("run", "-w", WORKFLOW, "--file-limit", "1")
    assert run_agac(root, *run, env=api.env).returncode == 4
    (_io(root) / ".agent_status.json").unlink()

    codes = [run_agac(root, *run, env=api.env).returncode for _ in range(2)]

    assert (codes, api.pages_sent()) == ([3, 3], [PAGES])


@pytest.mark.parametrize("removed", [True, False], ids=["removed", "switched-off"])
def test_abandoning_drops_the_first_batch_of_an_action_taken_out(tmp_path, provider, removed):
    more = (
        "  - name: other\n    intent: Label\n    run_mode: batch\n"
        '    prompt: "Other: page {{ source.page }}"\n'
        "    schema: { label: string }\n    context_scope: { observe: [source.page] }\n"
    )
    root, api = _project(tmp_path, more=more), provider()
    assert _Pass(root, api).code == 4
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    out = more.replace("  - name: other\n", "  - name: other\n    is_operational: false\n")
    config.write_text(config.read_text().replace(more, "" if removed else out))

    fresh = ("run", "-w", WORKFLOW, "--fresh")
    dropped = run_agac(root, *fresh, "--abandon-in-flight", env=api.env)
    assert dropped.returncode == 4, dropped.stdout + dropped.stderr
    assert _Pass(root, api).code == 0

    retried = run_agac(root, "retry", "-w", WORKFLOW, env=api.env)
    assert "are open for" not in " ".join(retried.stdout.split())
    again = run_agac(root, *fresh, env=api.env)
    assert again.returncode == 4, again.stdout + again.stderr


def test_a_batch_that_ends_early_stops_no_other_branch(tmp_path, provider):
    action = (
        "  - name: {name}\n    intent: Read\n    kind: tool\n    impl: read\n{reads}"
        "    schema: {{ page: string }}\n    context_scope: {{ observe: [{field}] }}\n"
    )
    first = action.format(name="first", reads="", field="source.page")
    then = action.format(name="then", reads="    dependencies: [first]\n", field="first.page")
    root, api = _project(tmp_path, more=first + then), provider(("expired", 3))
    (root / "tools").mkdir()
    (root / "tools" / "read.py").write_text(
        "from agent_actions import udf_tool\n\n\n@udf_tool()\ndef read(data):\n"
        '    return {"page": (data.get("first") or data["source"])["page"]}\n'
    )
    project = root / "agent_actions.yml"
    project.write_text(project.read_text() + "tool_path: [tools]\n")
    status = _io(root) / ".agent_status.json"
    assert _Pass(root, api).code == 4
    statuses = json.loads(status.read_text())
    status.write_text(json.dumps({**statuses, "then": {"status": "pending"}}))

    ended = _Pass(root, api)

    assert ended.code == 1, ended.output
    statuses = json.loads(status.read_text())
    assert (statuses["label"]["status"], statuses["then"]["status"]) == ("failed", "completed")
    assert _until_done(root, api)[-1] == 0
    assert api.pages_sent() == [PAGES, ["p4"]]
