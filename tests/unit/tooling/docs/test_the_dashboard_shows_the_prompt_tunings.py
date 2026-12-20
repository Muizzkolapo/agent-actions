"""The docs server lists the `agac tune` proposals and compares their held-back runs.

`GET /api/tune` reads each `agent_io/tune/<action>/proposal.json` (and its sandbox twin)
and adds the diff and the `--accept` command. `GET /api/compare?tune=1` compares the two
held-back runs, which a tuning keeps in one copy of the store, not in the workflow's store.
"""

import json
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
    TUNE_PATH,
    DocsRequestHandler,
    DocsServer,
)
from agent_actions.tune.report import list_tunings

WORKFLOW = "wf"
ACTION = "classify"


def _proposal(verdict="better", created_at="2026-12-19T10:00:00+00:00"):
    return {
        "schema_version": 1,
        "workflow": WORKFLOW,
        "action": ACTION,
        "verdict": verdict,
        "current_prompt": "Label {{ source.text }}.",
        "tuned_prompt": "Label {{ source.text }}. Use good or bad.",
        "best_round": 1,
        "rounds": [{"round": 0, "score": 0.0}, {"round": 1, "score": 1.0}],
        "holdout_check": {
            "judge_votes": 3,
            "run": "runs/holdout",
            "a": "holdout-current",
            "b": "holdout-tuned",
        },
        "calls": {"main": 10, "total": 10},
        "created_at": created_at,
    }


def _held_back_store(path):
    """The copy of the store with the two held-back runs, each under its label."""
    path.parent.mkdir(parents=True)
    backend = SQLiteBackend(str(path), WORKFLOW)
    backend.initialize()
    for run_id, label, label_value in (
        ("run_wf_00000001", "holdout-current", "bad"),
        ("run_wf_00000002", "holdout-tuned", "good"),
    ):
        backend.begin_run(run_id, label)
        for n in range(5):
            backend.write_prompt_trace(
                ACTION,
                f"t{n}-{run_id}",
                "Label the page.",
                response_text=json.dumps({"label": label_value}),
                source_guid=f"g{n}",
                run_id=run_id,
            )
    backend.close()


@pytest.fixture
def project(tmp_path):
    (tmp_path / "agent_actions.yml").write_text("default_agent_config: {}\n")
    workflow = tmp_path / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(f"name: {WORKFLOW}\nactions: []\n")
    tune = workflow / "agent_io" / "tune" / ACTION
    tune.mkdir(parents=True)
    (tune / "proposal.json").write_text(json.dumps(_proposal()))
    (tune / "diff.txt").write_text("--- current\n+++ tuned\n+Use good or bad.\n")
    _held_back_store(tune / "runs" / "holdout" / "store" / f"{WORKFLOW}.db")
    sandboxed = workflow / "agent_io" / "sandbox" / "tune" / ACTION
    sandboxed.mkdir(parents=True)
    (sandboxed / "proposal.json").write_text(
        json.dumps(_proposal("unchanged", "2026-12-19T09:00:00+00:00") | {"holdout_check": None})
    )
    return tmp_path


@pytest.fixture
def server(project):
    site = project / "site"
    site.mkdir()
    handler = partial(
        DocsRequestHandler,
        docs_site_dir=site,
        artefact_dir=project / "artefact",
        project_root=project,
    )
    httpd = DocsServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(base, path, headers=None, **params):
    url = f"{base}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_the_tunings_are_listed_newest_first_with_their_diff_and_accept_command(project):
    real, sandboxed = list_tunings(project)

    assert (real["verdict"], real["sandbox"], real["comparable"]) == ("better", False, True)
    assert real["accept_command"] == f"agac tune -w {WORKFLOW} -A {ACTION} --accept"
    assert real["diff"].endswith("+Use good or bad.\n")
    assert real["folder"] == f"agent_workflow/{WORKFLOW}/agent_io/tune/{ACTION}"
    assert (sandboxed["verdict"], sandboxed["sandbox"], sandboxed["comparable"]) == (
        "unchanged",
        True,
        False,
    )
    # --accept refuses a sandbox proposal, so the dashboard offers no command for it.
    assert sandboxed["accept_command"] is None


def test_a_proposal_of_another_version_is_left_out(project):
    path = project / "agent_workflow" / WORKFLOW / "agent_io" / "tune" / ACTION / "proposal.json"
    path.write_text(json.dumps(_proposal() | {"schema_version": 99}))

    assert [t["sandbox"] for t in list_tunings(project)] == [True]


def test_the_server_lists_the_tunings(server):
    status, body = _get(server, TUNE_PATH)

    assert status == 200
    assert [t["verdict"] for t in body["tunings"]] == ["better", "unchanged"]


def test_the_held_back_runs_are_compared_from_the_tunings_store(server):
    params = {"workflow": WORKFLOW, "action": ACTION, "a": "holdout-current", "b": "holdout-tuned"}

    status, report = _get(server, COMPARE_PATH, tune="1", **params)

    assert status == 200, report
    assert report["pairs"] == 5
    assert (report["a"]["label"], report["b"]["label"]) == ("holdout-current", "holdout-tuned")

    status, records = _get(server, RECORDS_PATH, tune="1", metric="field.label", **params)

    assert status == 200, records
    assert records["changed"] == 5


def test_without_tune_the_workflows_own_store_is_read(server):
    params = {"workflow": WORKFLOW, "action": ACTION, "a": "holdout-current", "b": "holdout-tuned"}

    status, body = _get(server, COMPARE_PATH, **params)

    assert status == 400
    assert "No store for workflow" in body["error"]


def test_comparing_an_action_with_no_tuning_is_refused(server):
    status, body = _get(
        server, COMPARE_PATH, tune="1", workflow=WORKFLOW, action="other", a="x", b="y"
    )

    assert status == 400
    assert body["error"] == "Cannot compare: no tuning of this action"


def test_the_tunings_are_not_listed_to_another_site(server):
    status, body = _get(server, TUNE_PATH, headers={"Host": "evil.example:80"})

    assert status == 403
