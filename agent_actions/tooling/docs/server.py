"""Documentation HTTP server for agent-actions workflows."""

import json
import logging
import re
import sys
import urllib.parse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import click

from agent_actions.config.path_config import resolve_project_root

logger = logging.getLogger(__name__)


class DocsServer(ThreadingHTTPServer):
    """Serves each request on its own thread.

    A browser fetches catalog.json and runs.json together and drains a large
    response gradually. Handling one request at a time meant the server blocked
    writing the first response into a socket the client had not finished reading,
    and the second request was never reached — on a project whose catalog runs to
    tens of megabytes the page never left its loading state.
    """

    daemon_threads = True

    def handle_error(self, request, client_address):
        """A client that closes mid-download is routine, not a server error."""
        error = sys.exc_info()[1]
        if isinstance(error, ConnectionError):
            logger.debug("Client %s closed the connection: %s", client_address, error)
            return
        super().handle_error(request, client_address)


# A workflow, action or run as the Compare runs view sends it: a name, never a path, so
# a run side is read from the store and never as a saved run file on disk.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@+ -]{0,199}")
COMPARE_PATH = "/api/compare"
# The records behind one metric of the comparison (adds ``metric`` to its parameters).
RECORDS_PATH = "/api/compare/records"
# The prompt tunings of the project (``agac tune``), for the Tuning view.
TUNE_PATH = "/api/tune"


class DocsRequestHandler(SimpleHTTPRequestHandler):
    """Serve the static site, artefact data and the run comparison (``COMPARE_PATH``)."""

    def __init__(
        self,
        *args,
        docs_site_dir: Path,
        artefact_dir: Path,
        project_root: Path | None = None,
        **kwargs,
    ):
        self.docs_site_dir = docs_site_dir
        self.artefact_dir = artefact_dir
        self.project_root = project_root
        # Must set directory before calling super().__init__
        super().__init__(*args, directory=str(docs_site_dir), **kwargs)

    def do_GET(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        if url.path not in (COMPARE_PATH, RECORDS_PATH, TUNE_PATH):
            super().do_GET()
            return
        if not self._from_this_server():
            self._send_json(403, {"error": "Cannot compare: the request is not from this server"})
            return
        if url.path == TUNE_PATH:
            self._send_tunings()
            return
        records = url.path == RECORDS_PATH
        query = urllib.parse.parse_qs(url.query)
        keys = ("workflow", "action", "a", "b") + (("metric",) if records else ())
        given = {key: (query.get(key) or [""])[0].strip() for key in keys}
        bad = [key for key, value in given.items() if not _NAME.fullmatch(value) or ".." in value]
        if bad or self.project_root is None:
            reason = f"give a name for {', '.join(bad)}" if bad else "no project to read"
            self._send_json(400, {"error": f"Cannot compare: {reason}"})
            return
        from agent_actions.cli.trace_compare import changed_records_of, compare_runs

        sides = (given["workflow"], given["action"], given["a"], given["b"])
        store = None
        if (query.get("tune") or [""])[0] == "1":
            store = self._tuning_store(
                given["workflow"], given["action"], (query.get("sandbox") or [""])[0] == "1"
            )
            if store is None:
                self._send_json(400, {"error": "Cannot compare: no tuning of this action"})
                return
        try:
            if records:
                document = changed_records_of(
                    *sides, given["metric"], self.project_root, store=store
                ).as_dict()
            else:
                document = compare_runs(*sides, self.project_root, store=store).as_dict()
        except click.ClickException as e:
            self._send_json(400, {"error": e.format_message()})
            return
        except Exception as e:
            logger.warning("Comparison of %s failed", given, exc_info=True)
            self._send_json(500, {"error": f"The comparison failed: {e}"})
            return
        self._send_json(200, document)

    def _send_tunings(self) -> None:
        if self.project_root is None:
            self._send_json(400, {"error": "Cannot list tunings: no project to read"})
            return
        from agent_actions.tune.report import list_tunings

        try:
            tunings = list_tunings(self.project_root)
        except Exception as e:
            logger.warning("Listing the tunings failed", exc_info=True)
            self._send_json(500, {"error": f"Listing the tunings failed: {e}"})
            return
        self._send_json(200, {"tunings": tunings})

    def _tuning_store(self, workflow: str, action: str, in_sandbox: bool) -> Path | None:
        """The store that holds the held-back runs of the last tuning of *action*."""
        from agent_actions.tune.report import holdout_store, tuning_folder

        assert self.project_root is not None
        folder = tuning_folder(self.project_root, workflow, action, in_sandbox)
        if folder is None:
            return None
        store = holdout_store(folder, workflow, in_sandbox)
        return store if store.is_file() else None

    def _from_this_server(self) -> bool:
        """Whether the request names this server as its host, and any origin is this server.

        A web page can send a request to 127.0.0.1, and with DNS rebinding read the answer;
        its Host or Origin then names another site.
        """
        port = getattr(self.server, "server_port", None)
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host", "").lower() in hosts and (
            origin is None or origin.lower() in {f"http://{host}" for host in hosts}
        )

    def _send_json(self, status: int, document: dict) -> None:
        body = json.dumps(document, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def translate_path(self, path: str) -> str:
        """Map URL path to filesystem path, guarding against path traversal."""
        # Decode URL and remove query string
        path = urllib.parse.unquote(path)
        path = path.split("?")[0].split("#")[0]
        path = path.lstrip("/")

        # Route artefact requests to user's directory
        if path.startswith("artefact/") or path == "artefact":
            relative = path[len("artefact") :].lstrip("/")
            root = self.artefact_dir
            if relative:
                target = (root / relative).resolve()
            else:
                return str(root)
            return self._guard_path(target, root)

        # Route everything else to docs_site
        root = self.docs_site_dir
        if path:
            target = (root / path).resolve()
            return self._guard_path(target, root)
        return str(root)

    @staticmethod
    def _guard_path(target: Path, root: Path) -> str:
        """Return *target* as a string if it is inside *root*, else empty string (→ 404)."""
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return ""
        return str(target)

    def log_message(self, format, *args):
        """Suppress default logging for cleaner output."""


def serve_docs(
    port: int = 8000, artefact_path: str | None = None, project_root: Path | None = None
) -> bool:
    """Start HTTP server to serve documentation."""
    base = resolve_project_root(project_root)

    # Find docs_site directory (in package)
    docs_site_dir = Path(__file__).parent / "docs_site"

    if not docs_site_dir.exists():
        logger.error("docs_site directory not found at %s", docs_site_dir)
        click.echo(f"Error: docs_site directory not found!\n   Expected at: {docs_site_dir}")
        return False

    # Find artefact directory (in user's project)
    if artefact_path:
        artefact_dir = Path(artefact_path)
        if not artefact_dir.is_absolute():
            artefact_dir = (base / artefact_dir).resolve()
        else:
            artefact_dir = artefact_dir.resolve()
    else:
        artefact_dir = base / "artefact"

    if not artefact_dir.exists():
        logger.error("artefact directory not found at %s", artefact_dir)
        click.echo("Error: artefact/ directory not found!\n   Run 'agac docs' first.\n")
        return False

    # Check for required data files
    catalog_path = artefact_dir / "catalog.json"
    runs_path = artefact_dir / "runs.json"

    if not catalog_path.exists() or not runs_path.exists():
        logger.error("Data files not found in %s", artefact_dir)
        click.echo("Error: Data files not found in artefact/\n   Run 'agac docs' first.\n")
        return False

    # Create handler class with bound directories
    handler = partial(
        DocsRequestHandler,
        docs_site_dir=docs_site_dir,
        artefact_dir=artefact_dir,
        project_root=base,
    )

    logger.info("Serving docs at http://127.0.0.1:%d", port)
    click.echo(f"\nServing docs at http://127.0.0.1:{port}")
    click.echo("Press Ctrl+C to exit\n")

    try:
        with DocsServer(("127.0.0.1", port), handler) as httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        click.echo("\nShutting down server...")

    return True
