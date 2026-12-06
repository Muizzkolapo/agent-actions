"""The docs server answers the Compare runs view with the same report as ``--stats --json``."""

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from functools import partial

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.tooling.docs.server import COMPARE_PATH, DocsRequestHandler, DocsServer

WORKFLOW = "wf"


@pytest.fixture
def server(tmp_path):
    (tmp_path / "agent_actions.yml").write_text("default_agent_config: {}\n")
    workflow = tmp_path / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(f"name: {WORKFLOW}\nactions: []\n")
    (workflow / "agent_io" / "store").mkdir(parents=True)
    backend = SQLiteBackend(str(workflow / "agent_io" / "store" / f"{WORKFLOW}.db"), WORKFLOW)
    backend.initialize()
    for run_id, bump in (("run_wf_00000001", 0), ("run_wf_00000002", 1)):
        for n in range(25):
            backend.write_prompt_trace(
                "judge",
                f"t{n}-{run_id}",
                "Score the page.",
                response_text=json.dumps({"score": n % 4 + bump}),
                source_guid=f"g{n}",
                run_id=run_id,
            )
    backend.close()
    site = tmp_path / "site"
    site.mkdir()
    handler = partial(
        DocsRequestHandler,
        docs_site_dir=site,
        artefact_dir=tmp_path / "artefact",
        project_root=tmp_path,
    )
    httpd = DocsServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(base, **params):
    url = f"{base}{COMPARE_PATH}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_two_runs_of_an_action_come_back_as_the_report(server):
    status, report = _get(server, workflow=WORKFLOW, action="judge", a="00000001", b="current")

    assert status == 200
    assert (report["schema_version"], report["pairs"]) == (1, 25)
    score = next(metric for metric in report["metrics"] if metric["name"] == "field.score")
    assert (score["effect"], score["significant"]) == (1.0, True)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"workflow": WORKFLOW, "action": "judge", "a": "nope", "b": "current"}, "matches no run"),
        ({"workflow": "other", "action": "judge", "a": "x", "b": "y"}, "Agent 'other' not found"),
        (
            {"workflow": WORKFLOW, "action": "judge", "a": "../etc", "b": "current"},
            "give a name for a",
        ),
        (
            {"workflow": WORKFLOW, "action": "judge", "a": "/tmp/run.json", "b": "c"},
            "give a name for a",
        ),
        ({"workflow": WORKFLOW, "action": "judge"}, "give a name for a, b"),
    ],
)
def test_a_comparison_that_cannot_run_says_why(server, params, message):
    status, body = _get(server, **params)

    assert status == 400
    assert message in body["error"]


def test_a_run_name_never_reads_a_file(server, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "baseline.json").write_text("{}")

    status, body = _get(server, workflow=WORKFLOW, action="judge", a="baseline.json", b="current")

    assert status == 400
    assert "--run baseline.json matches no run" in body["error"]


def test_every_other_path_is_still_a_static_file(server):
    with pytest.raises(urllib.error.HTTPError) as missing:
        urllib.request.urlopen(f"{server}/no-such-page.html")

    assert missing.value.code == 404
