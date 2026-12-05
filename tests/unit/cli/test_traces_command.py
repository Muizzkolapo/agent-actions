import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.storage.backends.sqlite_backend import SQLiteBackend

WORKFLOW = "wf"
ACTION = "summarize"
PROMPT = "Summarise the page in one sentence.\n" * 30 + "Page alpha."


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "agent_actions.yml").write_text("default_agent_config: {}\n")
    workflow = tmp_path / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(f"name: {WORKFLOW}\nactions: []\n")
    store = workflow / "agent_io" / "store"
    store.mkdir(parents=True)
    backend = SQLiteBackend(str(store / f"{WORKFLOW}.db"), workflow_name=WORKFLOW)
    backend.initialize()
    backend.write_prompt_trace(ACTION, "tid-1", PROMPT, llm_context='{"page": "alpha"}')
    backend.update_prompt_trace_response(ACTION, "tid-1", "Alpha in a sentence.")
    backend.write_prompt_trace(ACTION, "tid-2", "Page beta prompt.")
    backend.close()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _traces(*args):
    return CliRunner().invoke(cli, ["traces", "-w", WORKFLOW, *args])


def test_an_actions_traces_print_as_plain_text(project):
    result = _traces("-A", ACTION)

    assert result.exit_code == 0, result.output
    assert PROMPT in result.output
    assert '{"page": "alpha"}' in result.output
    assert "Alpha in a sentence." in result.output
    assert "Page beta prompt." in result.output


def test_one_records_trace_prints_alone(project):
    result = _traces("-A", ACTION, "--record", "tid-2")

    assert result.exit_code == 0, result.output
    assert "Page beta prompt." in result.output
    assert "Page alpha." not in result.output


def test_json_output_carries_the_plain_text_fields(project):
    result = _traces("-A", ACTION, "--json")

    assert result.exit_code == 0, result.output
    traces = json.loads(result.output)
    assert [t["record_id"] for t in traces] == ["tid-1", "tid-2"]
    assert traces[0]["compiled_prompt"] == PROMPT
    assert traces[0]["response_text"] == "Alpha in a sentence."


@pytest.mark.parametrize("extra", [(), ("--count",), ("--list",), ("--empty", "--count")])
def test_an_action_with_no_traces_is_refused_and_lists_the_actions_that_have_them(project, extra):
    result = _traces("-A", "summarise", *extra)

    assert result.exit_code == 2, result.output
    assert result.stdout == ""
    assert "-A summarise names no action with traces" in result.stderr
    assert "Actions with traces: summarize" in result.stderr


def test_a_filter_that_matches_none_of_an_actions_traces_says_so_and_exits_0(project):
    result = _traces("-A", ACTION, "--grep", "not in any trace")

    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert "with --grep 'not in any trace'" in result.stderr


def test_a_run_word_with_spaces_around_it_is_read_as_the_word(project):
    assert _traces("-A", ACTION, "--run", " all ", "--count").stdout == (
        _traces("-A", ACTION, "--run", "all", "--count").stdout
    )


def test_a_filter_reads_every_action_without_dash_a(project):
    result = _traces("--unanswered", "--json")

    assert result.exit_code == 0, result.output
    assert [t["record_id"] for t in json.loads(result.output)] == ["tid-2"]


def test_list_prints_one_line_a_trace_and_counts_the_answers_with_no_words(project):
    result = _traces("-A", ACTION, "--list")

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith(f"{ACTION}  tid-1  attempt 0")
    assert "20 chars" in lines[0]
    assert lines[-1] == "2 traces (0 empty, 1 unanswered)"


def test_count_prints_the_number_and_0_when_nothing_matches(project):
    assert _traces("-A", ACTION, "--count").output == "2\n"
    result = _traces("-A", ACTION, "--empty", "--count")

    assert result.exit_code == 0
    assert result.stdout == "0\n"


def test_no_match_with_json_prints_an_empty_list(project):
    result = _traces("-A", ACTION, "--vendor", "nobody", "--json")

    assert result.exit_code == 0
    assert json.loads(result.stdout) == []


def test_grep_keeps_the_traces_whose_text_holds_it(project):
    result = _traces("-A", ACTION, "--grep", "ALPHA IN", "--grep-in", "response", "--json")

    assert result.exit_code == 0, result.output
    assert [t["record_id"] for t in json.loads(result.output)] == ["tid-1"]


def test_grep_in_keeps_grep_out_of_the_other_fields(project):
    result = _traces("-A", ACTION, "--grep", "page alpha", "--grep-in", "response", "--count")

    assert result.stdout == "0\n"


def test_no_match_names_every_filter(project):
    result = _traces("-A", ACTION, "--vendor", "nobody", "--grep", "x", "--grep-in", "prompt")

    assert result.exit_code == 0
    assert (
        f"No prompt traces for action '{ACTION}' with --vendor nobody --grep x --grep-in prompt"
        in result.stderr
    )


def test_an_unknown_run_is_a_usage_error_that_lists_the_runs(project):
    result = _traces("-A", ACTION, "--run", "nope")

    assert result.exit_code == 2
    assert "--run nope matches no run with traces" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--grep-in", "prompt"], "--grep-in needs --grep"),
        (["--list", "--json"], "Give one of --list, --json and --count"),
        (["--count", "--list"], "Give one of --list, --json and --count"),
        (["--empty", "--unanswered"], "--empty and --unanswered cannot be used together"),
        (["--min-length", "5", "--max-length", "2"], "--min-length 5 is above --max-length 2"),
        (["--max-length", "-1"], "-1 is not in the range"),
        (["--max-length", str(2**63)], "is not in the range"),
        (["--run", " "], "--run needs a run id"),
        (["--vendor", ""], "--vendor needs a value"),
    ],
)
def test_options_that_contradict_each_other_are_usage_errors(project, args, message):
    result = _traces("-A", ACTION, *args)

    assert result.exit_code == 2
    assert message in result.output


def test_a_blank_action_is_a_usage_error(project):
    result = _traces("-A", "", "--empty")

    assert result.exit_code == 2
    assert "-A/--action needs a value" in result.output


def test_a_usage_error_outside_a_project_exits_2(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    result = _traces()

    assert result.exit_code == 2
    assert "Give -A/--action, or a filter" in result.stderr


@pytest.fixture
def labelled(project):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    backend.write_prompt_trace(ACTION, "tid-9", "Run two prompt.", run_id="run_wf_00000002")
    backend.write_prompt_trace(ACTION, "tid-8", "Run one prompt.", run_id="run_wf_00000001")
    backend.begin_run("run_wf_00000001", "baseline")
    backend.close()
    return project


def test_runs_lists_the_runs_with_their_labels_newest_first(labelled):
    result = _traces("--runs")

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0].split()[:3] == ["run_wf_00000001", "baseline", "1"]
    assert lines[1].split()[:3] == ["run_wf_00000002", "-", "1"]


def test_runs_as_json(labelled):
    runs = json.loads(_traces("--runs", "--json", "-A", ACTION).stdout)

    assert [(r["run_id"], r["label"]) for r in runs] == [
        ("run_wf_00000001", "baseline"),
        ("run_wf_00000002", None),
    ]


def test_a_label_names_its_run_and_list_shows_it(labelled):
    result = _traces("-A", ACTION, "--run", "baseline", "--list")

    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0].endswith("run_wf_00000001 (baseline)")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--runs", "--list"], "--runs lists runs; it takes --json and -A"),
        (["--runs", "--vendor", "x"], "--runs lists runs; it takes -A and no other filter"),
    ],
)
def test_runs_takes_only_the_action_and_json(labelled, args, message):
    result = _traces(*args)

    assert result.exit_code == 2
    assert message in result.output


@pytest.fixture
def two_runs(project):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    for run_id, answer in (("run_wf_00000001", "Alpha."), ("run_wf_00000002", "Alpha, shorter.")):
        backend.write_prompt_trace(
            "judge",
            f"t-{run_id}",
            f"Judge the page. ({run_id})",
            response_text=json.dumps({"verdict": answer}),
            source_guid="g1",
            run_id=run_id,
        )
    backend.begin_run("run_wf_00000001", "baseline")
    backend.close()
    return project


def test_diff_prints_a_summary_then_each_changed_pair(two_runs):
    result = _traces("-A", "judge", "--diff", "baseline", "00000002")

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        "--- A: run_wf_00000001 (baseline)",
        "+++ B: run_wf_00000002",
        "  1 pairs: 1 prompt changed, 1 answer changed, 0 model changed, 0 unchanged, "
        "0 only in A, 0 only in B",
    ]
    assert "=== record t-run_wf_00000002 (source g1) prompt changed, answer changed ===" in lines
    assert '  verdict: "Alpha." -> "Alpha, shorter."' in lines


def test_diff_stat_prints_only_the_summary(two_runs):
    result = _traces("-A", "judge", "--diff", "baseline", "00000002", "--stat")

    assert len(result.stdout.splitlines()) == 4


def test_diff_exit_code_is_1_only_on_a_change(two_runs):
    assert _traces("-A", "judge", "--diff", "baseline", "00000002", "--exit-code").exit_code == 1
    assert _traces("-A", "judge", "--diff", "baseline", "00000002").exit_code == 0


def test_previous_needs_two_runs_of_the_action(project):
    result = _traces("-A", ACTION, "--diff", "previous", "current")

    assert result.exit_code == 2
    assert "'previous' is the run before the newest run of 'summarize'" in result.output


def test_a_filter_narrows_the_pairs(two_runs):
    result = _traces("-A", "judge", "--diff", "baseline", "00000002", "--record", "none")

    assert result.exit_code == 0, result.output
    assert "  0 pairs:" in result.stdout


def test_a_run_that_did_not_answer_the_action_is_named(two_runs):
    store = two_runs / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    backend.write_prompt_trace("other", "t9", "Other prompt.", run_id="run_wf_00000003")
    backend.close()

    result = _traces("-A", "judge", "--diff", "baseline", "00000003")

    assert result.exit_code == 1
    assert "run_wf_00000003 holds no traces of 'judge'" in result.output
    assert "agac run --rerun judge" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--diff", "a", "b"], "--diff compares one action with itself: give -A"),
        (["-A", "judge", "--diff", "x", "x"], "--diff needs two different runs"),
        (["-A", "judge", "--diff", "baseline", "00000001"], "--diff needs two different runs"),
        (["-A", "judge", "--diff", "run_wf_00000001", "baseline"], "both name run_wf_00000001"),
        (["-A", "judge", "--stat"], "--stat changes what --diff prints"),
        (["-A", "judge", "--diff", "a", "b", "--list"], "it takes no --list"),
        (["-A", "judge", "--diff", "a", "b", "--run", "all"], "give no --run"),
        (["--save-run", "out.json"], "--save-run saves one action's traces"),
        (["-A", "judge", "--save-run", "o.json", "--runs"], "it takes no --json, --list"),
        (["-A", "judge", "--save-run", "o.json", "--count"], "it takes no --json, --list"),
        (["-A", "judge", "--save-run", "o.json", "--run", "all"], "not --run all"),
        (["-A", "judge", "--stats"], "--stats tests the change between two runs"),
        (["-A", "judge", "--diff", "a", "b", "--stats", "--stat"], "it takes no --stat"),
        (["-A", "judge", "--diff", "a", "b", "--stats", "--exit-code"], "--exit-code"),
        (["-A", "judge", "--diff", "a", "b", "--stats", "--diff-context"], "--diff-context"),
        (["-A", "judge", "--diff", "a", "b", "--margin", "0.03"], "--margin judges the metric"),
        (["-A", "judge", "--diff", "a", "b", "--fail-on", "worse"], "--fail-on judges the"),
        (
            ["-A", "judge", "--diff", "baseline", "00000002", "--stats", "--fail-on", "inferior"],
            "--fail-on inferior needs a margin",
        ),
    ],
)
def test_diff_options_that_contradict_each_other_are_usage_errors(two_runs, args, message):
    result = _traces(*args)

    assert result.exit_code == 2
    assert message in result.output


def test_save_run_writes_the_selected_run(two_runs, tmp_path):
    path = tmp_path / "base.json"

    result = _traces("-A", "judge", "--run", "baseline", "--save-run", str(path))

    assert result.exit_code == 0, result.output
    saved = json.loads(path.read_text())
    assert (saved["run"], saved["label"]) == ("run_wf_00000001", "baseline")
    assert [t["record_id"] for t in saved["traces"]] == ["t-run_wf_00000001"]


def test_a_diff_side_given_by_a_label_of_several_runs_reads_them_all(two_runs):
    store = two_runs / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    backend.write_prompt_trace(
        "judge", "t-extra", "Judge the extra page.", source_guid="g2", run_id="run_wf_00000003"
    )
    backend.begin_run("run_wf_00000003", "baseline")
    backend.close()

    report = json.loads(_traces("-A", "judge", "--diff", "baseline", "00000002", "--json").stdout)

    assert report["a"] == {"name": "baseline", "label": "baseline"}
    assert {p["source"] for p in report["pairs"]} == {"g1", "g2"}


def test_diff_json_follows_stat_and_all(two_runs):
    store = two_runs / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    for run_id in ("run_wf_00000001", "run_wf_00000002"):
        backend.write_prompt_trace(
            "judge", f"s-{run_id}", "Same prompt.", source_guid="g-same", run_id=run_id
        )
    backend.close()

    def report(*args):
        return json.loads(
            _traces("-A", "judge", "--diff", "baseline", "00000002", "--json", *args).stdout
        )

    assert [p["source"] for p in report()["pairs"]] == ["g1"]
    assert [p["source"] for p in report("--all")["pairs"]] == ["g1", "g-same"]
    stat = report("--stat")
    assert "pairs" not in stat and stat["summary"]["unchanged"] == 1


def test_with_exit_code_a_diff_that_cannot_run_exits_2(two_runs):
    store = two_runs / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    backend.write_prompt_trace("other", "t9", "Other prompt.", run_id="run_wf_00000003")
    backend.close()

    result = _traces("-A", "judge", "--diff", "baseline", "00000003", "--exit-code")

    assert result.exit_code == 2
    assert "The diff could not run" in result.output


def test_previous_joins_a_collect_pass_to_the_run_it_finished(project):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()

    def write(record_id, run_id, answer, attempt=0):
        backend.write_prompt_trace(
            "judge",
            record_id,
            f"Judge it. ({run_id})",
            response_text=json.dumps({"v": answer}),
            source_guid="g1",
            run_id=run_id,
            attempt=attempt,
        )

    write("t1", "run_wf_00000001", None)  # run 1 submits a batch
    write("t1", "run_wf_00000002", "first", attempt=1)  # its collect pass repairs it
    write("t2", "run_wf_00000003", "second")  # run 2 answers again
    write("t2", "run_wf_00000004", "second", attempt=1)  # and its collect pass
    backend.close()

    report = json.loads(_traces("-A", "judge", "--diff", "previous", "current", "--json").stdout)

    assert report["a"]["name"] == "run_wf_00000001"
    (pair,) = report["pairs"]
    assert (pair["a"]["run_id"], pair["b"]["run_id"]) == ("run_wf_00000002", "run_wf_00000004")
    assert [(f["old"], f["new"]) for f in pair["answer_fields"]] == [("first", "second")]


@pytest.fixture
def scored_runs(project):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    for run_id, bump in (("run_wf_00000001", 0), ("run_wf_00000002", 1)):
        for n in range(25):
            backend.write_prompt_trace(
                "judge",
                f"t{n}-{run_id}",
                "Score the page.",
                response_text=json.dumps({"score": n % 4 + bump, "kind": "bug"}),
                source_guid=f"g{n}",
                run_id=run_id,
            )
    backend.close()
    return project


def test_stats_prints_the_metric_table_with_the_moved_field_flagged(scored_runs):
    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats")

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        "--- A: run_wf_00000001",
        "+++ B: current",
        "  25 pairs; p-values corrected (benjamini-hochberg); a change is named when its "
        "corrected p-value is below 0.05",
    ]
    (score,) = [line for line in lines if line.lstrip().startswith("field.score")]
    assert score.split()[-1] == "up"
    assert "+1" in score.split()


def test_stats_json_is_the_versioned_report(scored_runs):
    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats", "--json")

    report = json.loads(result.stdout)
    assert report["schema_version"] == 1
    assert report["pairs"] == 25
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["field.score"]["significant"] is True
    assert metrics["field.kind"]["significant"] is False


def _scored_with_empty_answers(project, empty_in_b):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    for run_id in ("run_wf_00000001", "run_wf_00000002"):
        for n in range(25):
            empty = run_id.endswith("2") and n < empty_in_b
            backend.write_prompt_trace(
                "judge",
                f"t{n}-{run_id}",
                "Score the page.",
                response_text=json.dumps([{}] if empty else {"score": n % 4}),
                source_guid=f"g{n}",
                run_id=run_id,
            )
    backend.close()


@pytest.mark.parametrize(
    ("empty_in_b", "gate", "code"),
    [
        (0, ["--fail-on", "worse"], 0),
        (12, ["--fail-on", "worse"], 1),
        (0, ["--fail-on", "inferior", "--margin", "0.05"], 0),
        (12, ["--fail-on", "inferior", "--margin", "0.05"], 1),
    ],
)
def test_fail_on_exits_1_only_when_a_metric_fails(project, empty_in_b, gate, code):
    _scored_with_empty_answers(project, empty_in_b)

    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats", *gate)

    assert result.exit_code == code, result.output
    if code:
        assert "answer.empty" in result.stderr.splitlines()[-1]


def test_fail_on_with_too_few_pairs_exits_2(two_runs):
    result = _traces(
        "-A", "judge", "--diff", "baseline", "00000002", "--stats", "--fail-on", "worse"
    )

    assert result.exit_code == 2
    assert "--fail-on cannot judge 1 pairs: a test needs at least 20" in result.stderr


def test_a_margin_adds_a_verdict_to_each_rate_with_a_direction(project):
    _scored_with_empty_answers(project, 12)

    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats", "--margin", "0.05")

    lines = result.stdout.splitlines()
    assert "  margin 0.05: a rate may move this far the bad way" in lines
    (empty,) = [line for line in lines if line.lstrip().startswith("answer.empty")]
    assert empty.split()[-2:] == ["worse", "inferior"]


def test_a_changed_rule_is_named_under_the_table(project):
    store = project / "agent_workflow" / WORKFLOW / "agent_io" / "store" / f"{WORKFLOW}.db"
    backend = SQLiteBackend(str(store), workflow_name=WORKFLOW)
    backend.initialize()
    for run_id, rule_hash in (("run_wf_00000001", "h1"), ("run_wf_00000002", "h2")):
        for n in range(25):
            outcome = {"id": "short", "passed": True, "definition_hash": rule_hash}
            verdict = {"overall_pass": True, "outcomes": [outcome]}
            backend.write_prompt_trace(
                "judge",
                f"t{n}-{run_id}",
                "Score the page.",
                response_text=json.dumps({"score": n % 4, "expect": verdict}),
                source_guid=f"g{n}",
                run_id=run_id,
            )
    backend.close()

    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats")

    assert result.exit_code == 0, result.output
    assert (
        "  changed rule: rule.short; its definition differs between the runs, so the two "
        "pass rates check different things"
    ) in result.stdout.splitlines()


class _Inspector:
    """A workflow whose judge action carries a compare: block and a schema."""

    configs: dict = {}

    def __init__(self, *args, **kwargs):
        pass

    def load(self):
        return self.configs


def test_the_actions_compare_block_sets_the_gate_and_a_flag_wins(project, monkeypatch):
    from agent_actions.cli import trace_compare

    _scored_with_empty_answers(project, 12)
    configs = {
        "judge": {
            "schema": {"fields": [{"id": "score", "type": "integer"}]},
            "compare": {"margin": 0.05, "fail_on": "inferior"},
        }
    }
    monkeypatch.setattr(_Inspector, "configs", configs)
    monkeypatch.setattr(trace_compare, "WorkflowInspector", _Inspector)
    stats = ("-A", "judge", "--diff", "previous", "current", "--stats")

    gated = _traces(*stats)
    assert gated.exit_code == 1, gated.output
    assert "--fail-on inferior: answer.empty" in gated.stderr
    report = json.loads(_traces(*stats, "--json", "--margin", "0.9").stdout)
    assert report["margin"] == 0.9
    metrics = {metric["name"]: metric for metric in report["metrics"]}
    assert metrics["answer.empty"]["verdict"] == "non-inferior"
    assert metrics["field.score"]["kind"] == "number"


def test_a_workflow_config_that_does_not_load_leaves_the_defaults(scored_runs):
    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats")

    assert result.exit_code == 0, result.output
    assert "so the compare: block of 'judge' is not read: the defaults apply" in result.stderr


def test_an_inferior_gate_that_judges_no_metric_exits_2(project, monkeypatch):
    from agent_actions.cli import trace_compare

    _scored_with_empty_answers(project, 0)
    # A margin on a metric with no direction gives no verdict.
    configs = {
        "judge": {"compare": {"fail_on": "inferior", "metrics": [{"name": "score", "margin": 1}]}}
    }
    monkeypatch.setattr(_Inspector, "configs", configs)
    monkeypatch.setattr(trace_compare, "WorkflowInspector", _Inspector)

    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats")

    assert result.exit_code == 2, result.output
    assert "--fail-on inferior judged no metric" in result.stderr


def test_the_loaders_warnings_stay_out_of_the_stats_output(project, monkeypatch, caplog):
    import logging

    from agent_actions.cli import trace_compare

    class _Noisy(_Inspector):
        def load(self):
            logging.getLogger("agent_actions.udf").warning("Skipping UDF discovery")
            return {}

    _scored_with_empty_answers(project, 0)
    monkeypatch.setattr(trace_compare, "WorkflowInspector", _Noisy)

    with caplog.at_level(logging.WARNING):
        result = _traces("-A", "judge", "--diff", "previous", "current", "--stats")

    assert result.exit_code == 0, result.output
    assert "Skipping UDF discovery" not in caplog.text + result.stderr


def test_the_compare_block_turns_on_a_registered_metric_and_names_a_missing_one(
    project, monkeypatch
):
    from agent_actions.cli import trace_compare
    from agent_actions.traces import user_metrics

    monkeypatch.setattr(user_metrics, "_REGISTRY", {})
    user_metrics.compare_metric(kind="number", description="Score doubled")(
        lambda record: (record["answer"] or {}).get("score", 0) * 2
    )
    defined = next(iter(user_metrics.registered()))
    _scored_with_empty_answers(project, 0)
    configs = {
        "judge": {
            "tool_path": [str(Path(__file__).parent)],
            "compare": {"metrics": [{"name": defined}, {"name": "metric.missing"}]},
        }
    }
    monkeypatch.setattr(_Inspector, "configs", configs)
    monkeypatch.setattr(trace_compare, "WorkflowInspector", _Inspector)

    result = _traces("-A", "judge", "--diff", "previous", "current", "--stats", "--json")

    names = {metric["name"] for metric in json.loads(result.stdout)["metrics"]}
    assert defined in names
    assert "names metric.missing, and no @compare_metric in its tools defines it" in result.stderr
