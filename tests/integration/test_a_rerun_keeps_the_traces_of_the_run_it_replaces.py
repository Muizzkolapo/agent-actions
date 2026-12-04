"""An action answered again keeps the traces of the run it replaces, as history.

``--rerun``, or an action's output gone missing, asks every record again. The store keeps
the traces of both runs, and the current view (the default of ``agac traces``) shows only
the traces of the answers that stand, for the action and every reader reset with it. A
config edit alone asks nothing again, so the current traces do not change. A retry, which
answers only what failed, keeps the traces of what it does not ask again as current.
"""

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_actions.cli.exit_codes import EXIT_PAUSED, EXIT_SUCCESS
from agent_actions.cli.main import cli
from agent_actions.llm.providers.agac.client import AgacClient
from agent_actions.traces.query import TraceQuery

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "batch_field_rules"
ACTION = "summarize"
PUBLISHER = "publish"
OLD = "Summarise the page in one sentence"
NEW = "Summarise the page in five words"
PAGES = {
    "pages1.json": ["Page alpha.", "Page beta."],
    "pages2.json": ["Page gamma.", "Page delta."],
}
RECORDS = sum(len(pages) for pages in PAGES.values())
PUBLISH_ACTION = f"""  - name: {PUBLISHER}
    intent: "Publish"
    dependencies: [{ACTION}]
    schema: batch_field_rules_output
    prompt: $p.Publish
    context_scope: {{ observe: [{ACTION}.summary] }}
    expect: {{ repair: none }}
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Four pages in two files, answered by the mock provider, and a reader."""
    from agent_actions.utils import path_utils

    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    config = _config(root)
    config.write_text(
        config.read_text()
        .replace("model_vendor: ollama_cloud", "model_vendor: agac-provider")
        .rstrip("\n")
        + "\n"
        + PUBLISH_ACTION
    )
    staging = root / "agent_workflow" / WORKFLOW / "agent_io" / "staging"
    shutil.rmtree(staging)
    staging.mkdir()
    for name, pages in PAGES.items():
        (staging / name).write_text(json.dumps([{"page_content": page} for page in pages]))
    monkeypatch.chdir(root)
    monkeypatch.setenv("OLLAMA_API_KEY", "not-used")
    monkeypatch.delenv("AGAC_RECORD_LIMIT", raising=False)
    monkeypatch.setattr(path_utils, "_global_path_manager", path_utils._global_path_manager)
    return root


@pytest.fixture
def online(project):
    config = _config(project)
    config.write_text(config.read_text().replace("run_mode: batch", "run_mode: online"))
    return project


def _config(root):
    return root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"


def _run(*args):
    result = CliRunner().invoke(cli, ["run", "-a", WORKFLOW, *args])
    assert result.exit_code in (EXIT_SUCCESS, EXIT_PAUSED), result.output
    return result


def _run_to_completion(*args):
    """A batch action is submitted by one run and collected by the next."""
    for attempt in range(3):
        _run(*(args if attempt == 0 else ()))


def _backend(root):
    from agent_actions.config.project_paths import ProjectPathsFactory
    from agent_actions.storage import get_storage_backend

    paths = ProjectPathsFactory.create_project_paths(
        WORKFLOW, WORKFLOW, auto_create=False, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=WORKFLOW)
    backend.initialize()
    return backend


def _traces(root, action):
    """Every trace the store keeps for the action."""
    backend = _backend(root)
    try:
        return backend.get_prompt_traces(action)
    finally:
        backend.close()


def _current(root, action):
    backend = _backend(root)
    try:
        return list(backend.trace_store().traces(TraceQuery(action=action)))
    finally:
        backend.close()


def _edit_prompt(root):
    prompts = root / "prompt_store" / "p.md"
    text = prompts.read_text()
    assert OLD in text
    prompts.write_text(text.replace(OLD, NEW))


def _assert_one_run_of_traces(root, action):
    traces = _current(root, action)
    assert len(traces) == RECORDS, [t["compiled_prompt"][:40] for t in traces]
    assert len({t["source_guid"] for t in traces}) == RECORDS
    assert len({t["run_id"] for t in traces}) == 1
    return traces


@pytest.mark.parametrize("mode", ["online", "batch"])
def test_an_edit_keeps_the_current_traces_until_a_rerun_makes_the_new_ones_current(project, mode):
    if mode == "online":
        config = _config(project)
        config.write_text(config.read_text().replace("run_mode: batch", "run_mode: online"))
    _run_to_completion("--fresh")
    first_run = {t["run_id"] for t in _traces(project, PUBLISHER)}
    first_summaries = _assert_one_run_of_traces(project, ACTION)
    assert all(OLD in t["compiled_prompt"] for t in first_summaries)
    _edit_prompt(project)

    _run_to_completion()

    kept = _assert_one_run_of_traces(project, ACTION)
    assert {t["run_id"] for t in kept} == {t["run_id"] for t in first_summaries}
    assert all(OLD in t["compiled_prompt"] for t in kept)
    assert all(NEW not in t["compiled_prompt"] for t in kept)
    assert {t["run_id"] for t in _assert_one_run_of_traces(project, PUBLISHER)} == first_run
    assert len(_traces(project, ACTION)) == RECORDS

    _run_to_completion("--rerun", ACTION)

    summaries = _assert_one_run_of_traces(project, ACTION)
    assert all(NEW in t["compiled_prompt"] for t in summaries)
    assert all(OLD not in t["compiled_prompt"] for t in summaries)
    published = _assert_one_run_of_traces(project, PUBLISHER)
    assert {t["run_id"] for t in published}.isdisjoint(first_run)
    kept = _traces(project, ACTION)
    assert sum(OLD in t["compiled_prompt"] for t in kept) == RECORDS
    assert sum(NEW in t["compiled_prompt"] for t in kept) == RECORDS
    assert first_run <= {t["run_id"] for t in _traces(project, PUBLISHER)}


def test_an_action_whose_output_is_gone_makes_only_its_new_answers_current(online):
    _run("--fresh")
    first_run = {t["run_id"] for t in _traces(online, ACTION)}
    backend = _backend(online)
    try:
        backend.delete_target(ACTION)
    finally:
        backend.close()

    _run()

    for action in (ACTION, PUBLISHER):
        traces = _assert_one_run_of_traces(online, action)
        assert {t["run_id"] for t in traces}.isdisjoint(first_run)
        assert first_run <= {t["run_id"] for t in _traces(online, action)}


def test_a_retry_keeps_the_traces_of_the_records_it_does_not_ask_again(online, monkeypatch):
    answer = AgacClient.call_json
    refused = {"on": True}

    def beta_is_refused(api_key, agent_config, prompt_config, context_data, schema):
        if refused["on"] and "Page beta." in json.dumps(
            [prompt_config, context_data], default=str
        ):
            raise ValueError("the provider refused this page")
        return answer(api_key, agent_config, prompt_config, context_data, schema)

    monkeypatch.setattr(AgacClient, "call_json", staticmethod(beta_is_refused))
    CliRunner().invoke(cli, ["run", "-a", WORKFLOW, "--fresh"])
    before = {t["source_guid"]: t["run_id"] for t in _traces(online, ACTION)}
    refused["on"] = False

    result = CliRunner().invoke(cli, ["retry", "-a", WORKFLOW])

    assert result.exit_code == 0, result.output
    after = _current(online, ACTION)
    assert len(after) == len({t["source_guid"] for t in after}) == RECORDS
    kept = [t for t in after if before.get(t["source_guid"]) == t["run_id"]]
    assert len(kept) == RECORDS - 1
    (retried,) = [t for t in after if t not in kept]
    assert "Page beta." in retried["compiled_prompt"]
    assert retried["response_text"] is not None


def test_a_labelled_run_is_read_by_its_label(online):
    _run("--fresh", "--label", "baseline")
    _edit_prompt(online)
    _run("--rerun", ACTION, "--label", "five-words")

    def traces(*args):
        result = CliRunner().invoke(cli, ["traces", "-w", WORKFLOW, *args])
        assert result.exit_code == 0, result.output
        return result.stdout

    listed = traces("--runs", "--json", "-A", ACTION)
    assert [run["label"] for run in json.loads(listed)] == ["five-words", "baseline"]
    baseline = json.loads(traces("-A", ACTION, "--run", "baseline", "--json"))
    assert len(baseline) == RECORDS
    assert all(OLD in t["compiled_prompt"] for t in baseline)
    assert traces("-A", ACTION, "--run", "five-words", "--count") == f"{RECORDS}\n"
    history = json.loads((online / "artefact" / "runs.json").read_text())["executions"]
    assert [run.get("label") for run in history[:2]] == ["five-words", "baseline"]


def test_a_blank_label_is_refused(online):
    result = CliRunner().invoke(cli, ["run", "-a", WORKFLOW, "--label", " "])

    assert result.exit_code == 2
    assert "needs a name" in result.output


def _agac_traces(*args, code=0):
    result = CliRunner().invoke(cli, ["traces", "-w", WORKFLOW, *args])
    assert result.exit_code == code, result.output
    return result


def test_a_diff_of_two_runs_shows_the_prompt_change_in_every_pair(online):
    _run("--fresh", "--label", "baseline")
    _edit_prompt(online)
    _run("--rerun", ACTION)

    report = json.loads(
        _agac_traces("-A", ACTION, "--diff", "previous", "current", "--json").stdout
    )

    assert report["a"]["label"] == "baseline"
    assert report["summary"]["pairs"] == RECORDS
    assert report["summary"]["prompt_changed"] == RECORDS
    assert report["summary"]["only_a"] == report["summary"]["only_b"] == 0
    for pair in report["pairs"]:
        assert any(OLD in line for line in pair["prompt_diff"] if line.startswith("-"))
        assert any(NEW in line for line in pair["prompt_diff"] if line.startswith("+"))
    assert _agac_traces("-A", ACTION, "--diff", "baseline", "current", "--exit-code", code=1)


def test_a_saved_run_diffs_as_the_run_in_the_store(online, tmp_path):
    _run("--fresh", "--label", "baseline")
    saved = tmp_path / "baseline.json.gz"
    _agac_traces("-A", ACTION, "--run", "baseline", "--save-run", str(saved))
    _edit_prompt(online)
    _run("--rerun", ACTION)

    from_store = _agac_traces("-A", ACTION, "--diff", "baseline", "current", "--json").stdout
    from_file = _agac_traces("-A", ACTION, "--diff", str(saved), "current", "--json").stdout

    store_report, file_report = json.loads(from_store), json.loads(from_file)
    assert file_report["summary"] == store_report["summary"]
    assert [p["prompt_diff"] for p in file_report["pairs"]] == [
        p["prompt_diff"] for p in store_report["pairs"]
    ]
    assert file_report["a"] == {"name": str(saved), "label": "baseline"}


def test_a_batch_rerun_of_a_reader_keeps_the_run_it_replaces(project):
    _run_to_completion("--fresh")
    first = {t["source_guid"]: t["run_id"] for t in _traces(project, PUBLISHER)}

    _run_to_completion("--rerun", PUBLISHER)

    kept = _traces(project, PUBLISHER)
    assert len(kept) == 2 * RECORDS
    assert set(first.values()) <= {t["run_id"] for t in kept}
    current = _assert_one_run_of_traces(project, PUBLISHER)
    assert {t["run_id"] for t in current}.isdisjoint(first.values())
    assert all(t["response_text"] is not None for t in current)


@pytest.mark.parametrize("word", ["current", "all", "previous"])
def test_a_label_that_run_reads_as_a_keyword_is_refused(online, word):
    result = CliRunner().invoke(cli, ["run", "-a", WORKFLOW, "--label", word])

    assert result.exit_code == 2
    assert f"'{word}' is a word --run reads as itself" in result.output
