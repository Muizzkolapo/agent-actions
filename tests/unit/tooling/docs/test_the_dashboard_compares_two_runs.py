"""The docs server answers the Compare runs view with the same report as ``--stats --json``."""

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from functools import partial

import pytest

from agent_actions.storage.backends.sqlite_backend import SQLiteBackend
from agent_actions.tooling.docs.server import (
    COMPARE_PATH,
    RECORDS_PATH,
    DocsRequestHandler,
    DocsServer,
)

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


def _get(base, headers=None, path=COMPARE_PATH, **params):
    url = f"{base}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_two_runs_of_an_action_come_back_as_the_report(server):
    status, report = _get(server, workflow=WORKFLOW, action="judge", a="00000001", b="current")

    assert status == 200
    assert (report["schema_version"], report["pairs"]) == (1, 25)
    score = next(metric for metric in report["metrics"] if metric["name"] == "field.score")
    assert (score["effect"], score["significant"]) == (1.0, True)


def test_the_report_says_why_the_compare_block_was_not_applied(server):
    status, report = _get(server, workflow=WORKFLOW, action="judge", a="00000001", b="current")

    assert status == 200
    assert "'judge'" in report["note"] and "the defaults" in report["note"]


def test_a_comparison_leaves_the_server_logging_as_it_was(server):
    before = logging.root.manager.disable

    _get(server, workflow=WORKFLOW, action="judge", a="00000001", b="current")

    assert logging.root.manager.disable == before


@pytest.mark.parametrize(
    "headers",
    [{"Host": "evil.example:80"}, {"Origin": "http://evil.example"}],
)
def test_a_request_from_another_site_is_refused(server, headers):
    status, body = _get(
        server, headers=headers, workflow=WORKFLOW, action="judge", a="00000001", b="current"
    )

    assert status == 403
    assert "not from this server" in body["error"]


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


def test_a_metric_opens_on_the_records_whose_value_moved(server):
    status, body = _get(
        server,
        path=RECORDS_PATH,
        workflow=WORKFLOW,
        action="judge",
        a="00000001",
        b="current",
        metric="field.score",
    )

    assert status == 200
    assert (body["metric"], body["kind"], body["pairs"], body["changed"]) == (
        "field.score",
        "number",
        25,
        25,
    )
    assert body["records"][0] == {"source": "g0", "a": 0, "b": 1}


@pytest.mark.parametrize(
    ("metric", "status", "message"),
    [
        ("field.nothing", 400, "has no metric field.nothing"),
        ("", 400, "give a name for metric"),
        ("../x", 400, "give a name for metric"),
    ],
)
def test_records_of_a_metric_that_cannot_be_listed_say_why(server, metric, status, message):
    code, body = _get(
        server,
        path=RECORDS_PATH,
        workflow=WORKFLOW,
        action="judge",
        a="00000001",
        b="current",
        metric=metric,
    )

    assert code == status
    assert message in body["error"]


def test_records_from_another_site_are_refused(server):
    status, _body = _get(
        server,
        headers={"Origin": "http://evil.example"},
        path=RECORDS_PATH,
        workflow=WORKFLOW,
        action="judge",
        a="00000001",
        b="current",
        metric="field.score",
    )

    assert status == 403
