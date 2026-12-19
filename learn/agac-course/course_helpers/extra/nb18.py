"""Helpers of notebook 18: a helpdesk database, SQL on it, a small ticket API, and a diagram."""

from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from course_helpers.diagrams import Edge, Node, flow

WORKFLOW_FILE = "agent_workflow/triage/agent_config/triage.yml"

LOCAL_SOURCE = """\
  data_source:
    type: local
    folder: ./staging
    file_type: [json]
"""


def helpdesk_db(path: Path, tickets: list[dict]) -> None:
    """Write the helpdesk's database: one table `tickets` with a row for each ticket."""
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE tickets (id TEXT PRIMARY KEY, channel TEXT, tier TEXT, subject TEXT, body TEXT)")
        db.executemany("INSERT INTO tickets VALUES (?, ?, ?, ?, ?)",
                       [(t["id"], t["channel"], t["tier"], t["subject"], t["body"]) for t in tickets])
    db.close()


def sql(path: Path, *statements: str, show: bool = True) -> list[tuple]:
    """Run SQL statements on a SQLite file, print each one, and return the rows of the last."""
    rows: list[tuple] = []
    db = sqlite3.connect(path)
    try:
        for statement in statements:
            if show:
                print("sqlite>", " ".join(statement.split()))
            rows = db.execute(statement).fetchall()
        db.commit()
    finally:
        db.close()
    return rows


def tables(path: Path) -> list[str]:
    """The names of the tables in a SQLite file, sorted."""
    return [r[0] for r in sql(path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name", show=False)]


def count(path: Path, table: str) -> int:
    return sql(path, f'SELECT COUNT(*) FROM "{table}"', show=False)[0][0]


def edit_workflow(project: Path, old: str, new: str) -> None:
    """Replace the text *old* by *new* in the workflow file, and print the change."""
    path = project / WORKFLOW_FILE
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"the workflow file does not contain: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def add_to_workflow(project: Path, text: str) -> None:
    """Add *text* at the end of the workflow file, and print it."""
    path = project / WORKFLOW_FILE
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n" + text, encoding="utf-8")
    print(text.rstrip())


def calls(usage: dict) -> int:
    return usage["total"]["calls"]


class TicketAPI:
    """A small web API on this machine that answers GET with a JSON list of tickets.

    It stands in for a helpdesk's REST API. ``hits`` keeps the path of each request.
    It listens on port 0, so the system gives it a free port.
    """

    def __init__(self, tickets: list[dict]) -> None:
        self.tickets = tickets
        self.hits: list[str] = []
        self._server: ThreadingHTTPServer | None = None

    def start(self) -> "TicketAPI":
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                api.hits.append(self.path)
                data = json.dumps(api.tickets).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    @property
    def url(self) -> str:
        assert self._server is not None, "start() the server first"
        return f"http://127.0.0.1:{self._server.server_address[1]}/tickets"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def data_path_diagram():
    nodes = [
        Node("db", "helpdesk.db\n(tickets)", "data"),
        Node("snap", "snapshot", "data"),
        Node("act", "classify", "llm"),
        Node("store", "store\ntriage.db", "store"),
        Node("out", "output tables\nin helpdesk.db", "data"),
    ]
    edges = [Edge("db", "snap", "read once"), Edge("snap", "act", "rows"),
             Edge("act", "store", "answers"), Edge("store", "out", "write")]
    return flow(nodes, edges, title="A database in, the store in the middle, tables out",
                note="read once: the first run, or --refresh-input. write: a real run, or agac export. "
                     "A sandbox run stops at the store.")


def key_lines(result, *patterns: str) -> None:
    """Print the command, the parts of its output that match *patterns*, and its exit code.

    agac wraps long messages; the patterns match the output with its line breaks joined.
    """
    print(f"$ {result.command}")
    shown: list[str] = []
    for pattern in patterns:
        for found in result.find(pattern):
            if found not in shown:          # a message can be both logged and printed
                shown.append(found)
                print(found)
    print(f"[exit code {result.code}]")


def count_where(path: Path, table: str, ticket: str, column: str = "id") -> int:
    """How many rows of *table* hold *ticket* in *column*."""
    return sql(path, f"SELECT COUNT(*) FROM \"{table}\" WHERE \"{column}\" = '{ticket}'", show=False)[0][0]
