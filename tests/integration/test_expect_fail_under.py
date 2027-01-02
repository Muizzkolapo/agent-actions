"""`--fail-under` turns stored verdicts into a CI exit code.

Without it expectations annotate a run; with it they gate one.
"""

import shutil
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.config.project_paths import ProjectPathsFactory
from agent_actions.storage import get_storage_backend

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "inline_rules"


MULTI = "shared_suite"


def _record(passed, action="summarize"):
    outcome = {
        "id": "len",
        "type": "not_null",
        "severity": "error",
        "passed": passed,
        "detail": "",
        "definition_hash": "hash",
        "skipped": False,
    }
    # Namespaced under the action, the way target storage holds a record.
    return {
        "_state": "processed",
        "source_guid": "guid",
        "content": {
            action: {
                "summary": "text",
                "expect": {
                    "overall_pass": passed,
                    "failed": [] if passed else ["len"],
                    "skipped": [],
                    "outcomes": [outcome],
                },
            }
        },
    }


def _multi_project(tmp_path, stored):
    """A two-action project; *stored* maps an action to the verdicts it wrote."""
    root = tmp_path / "multi"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    for action, verdicts in stored.items():
        backend.write_target(
            action,
            "verdicts.json",
            [_record(p, action=action) for p in verdicts],
            force_full=True,
        )
    backend.close()
    return root


@pytest.fixture
def multi_gate(tmp_path, monkeypatch):
    def _gate(stored, *args):
        monkeypatch.chdir(_multi_project(tmp_path, stored))
        return CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, *args])

    return _gate


def _project(tmp_path, verdicts):
    """A project whose store holds one record per entry in *verdicts*."""
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    if verdicts:
        paths = ProjectPathsFactory.create_project_paths(
            WORKFLOW, WORKFLOW, auto_create=True, project_root=root
        )
        backend = get_storage_backend(
            workflow_path=str(paths.io_dir.parent), workflow_name=WORKFLOW
        )
        backend.initialize()
        backend.write_target(
            "summarize", "verdicts.json", [_record(p) for p in verdicts], force_full=True
        )
        backend.close()
    return root


@pytest.fixture
def gate(tmp_path, monkeypatch):
    def _gate(verdicts, *args):
        monkeypatch.chdir(_project(tmp_path, verdicts))
        return CliRunner().invoke(cli, ["expect", "report", "-w", WORKFLOW, *args])

    return _gate


@pytest.mark.parametrize(
    ("verdicts", "threshold"),
    [
        pytest.param([True, True, False], "50", id="above"),
        pytest.param([True, False], "50", id="exactly-at-is-not-under"),
        pytest.param([False, False], "0", id="zero-passes-whenever-anything-ran"),
    ],
)
def test_a_pass_rate_not_under_the_threshold_exits_zero(gate, verdicts, threshold):
    result = gate(verdicts, "--fail-under", threshold)
    assert result.exit_code == 0, result.output


def test_a_pass_rate_below_the_threshold_exits_nonzero(gate):
    result = gate([True, False, False], "--fail-under", "50")
    assert result.exit_code != 0
    assert "summarize" in result.output


def test_the_failure_names_the_rate_that_fell_short(gate):
    """On stderr and in full: the report table prints the same percentage to
    stdout, so a substring check there passes whatever the gate computed."""
    result = gate([True, False, False], "--fail-under", "90")
    assert "summarize 33% (1/3)" in result.stderr, result.stderr


def test_a_store_with_no_verdicts_fails_the_gate(gate):
    """A gate that passes because nothing ran is not a gate."""
    result = gate([], "--fail-under", "50")
    assert result.exit_code != 0, result.output


def test_without_the_flag_an_empty_store_is_not_an_error(gate):
    assert gate([]).exit_code == 0


def test_without_the_flag_a_failing_rate_still_exits_zero(gate):
    """The report annotates unless asked to gate."""
    assert gate([False, False]).exit_code == 0


def test_a_threshold_above_a_hundred_is_refused(gate):
    result = gate([True], "--fail-under", "150")
    assert result.exit_code != 0
    assert "150" in result.output


def test_the_json_report_is_still_emitted_when_the_gate_fails(gate):
    import json

    result = gate([False, False], "--fail-under", "50", "--json")
    assert result.exit_code != 0
    assert json.loads(result.stdout)["actions"], "the gate swallowed the report it gated on"


def test_one_failing_action_fails_the_gate_even_when_another_is_perfect(multi_gate):
    """Per action, not pooled: pooling lets a healthy action carry a broken one."""
    result = multi_gate(
        {"summarize": [True, True, True, True], "resummarize": [False, False]},
        "--fail-under",
        "60",
    )
    assert result.exit_code != 0, result.output
    assert "resummarize" in result.stderr, result.stderr
    # Pooled would be 4/6 = 67%, over the threshold, and would have exited zero.


def test_an_action_that_declares_expectations_but_stored_none_fails_the_gate(multi_gate):
    """Half a workflow unverified is the CI regression the gate exists to catch."""
    result = multi_gate({"summarize": [True, True, True]}, "--fail-under", "95")
    assert result.exit_code != 0, result.output
    assert "resummarize" in result.stderr, result.stderr


def test_a_rate_exactly_at_the_threshold_survives_float_arithmetic(multi_gate):
    """29/50 is exactly 58%, but 29 / 50 * 100 is 57.99999999999999."""
    verdicts = [True] * 29 + [False] * 21
    result = multi_gate({"summarize": verdicts, "resummarize": [True]}, "--fail-under", "58")
    assert result.exit_code == 0, result.output


def test_the_failure_names_the_action_that_fell_short(multi_gate):
    result = multi_gate({"summarize": [True], "resummarize": [False, False]}, "--fail-under", "90")
    assert "resummarize" in result.stderr, result.stderr
    assert "0/2" in result.stderr, "the gate did not name the counts behind the rate"


def test_the_gate_message_does_not_round_a_shortfall_into_the_threshold(multi_gate):
    """949/1000 is 94.9%; reported as '95%' the message contradicts itself."""
    verdicts = [True] * 949 + [False] * 51
    result = multi_gate({"summarize": verdicts, "resummarize": [True]}, "--fail-under", "95")
    assert result.exit_code != 0
    assert "95%: summarize 95%" not in result.stderr, result.stderr


def test_gating_one_action_names_that_action_when_it_stored_nothing(multi_gate):
    """The workflow has verdicts; the filtered action does not. Say which."""
    result = multi_gate(
        {"summarize": [True, True]}, "--action", "resummarize", "--fail-under", "50"
    )
    assert result.exit_code != 0
    assert "resummarize" in result.stderr, result.stderr


def _no_verdict_record(action="summarize"):
    """A record the action produced output for but wrote no verdict on."""
    return {
        "_state": "exhausted",
        "source_guid": "guid",
        "content": {action: {"summary": "tombstoned"}},
    }


def test_records_the_action_could_not_rate_fail_the_gate(tmp_path, monkeypatch):
    """Rating only the survivors of a run that tombstoned records reports them
    at full health; the gate must not accept a denominator that excludes them."""
    root = tmp_path / "partial"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    backend.write_target(
        "summarize",
        "verdicts.json",
        [_record(True), _record(True), _no_verdict_record(), _no_verdict_record()],
        force_full=True,
    )
    backend.write_target(
        "resummarize", "verdicts.json", [_record(True, action="resummarize")], force_full=True
    )
    backend.close()
    monkeypatch.chdir(root)

    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "95"])
    assert result.exit_code != 0, result.output
    assert "2" in result.stderr and "summarize" in result.stderr, result.stderr


def test_a_long_list_of_unchecked_actions_leads_with_the_count(multi_gate):
    result = multi_gate({}, "--fail-under", "50")
    assert result.exit_code != 0
    assert "2 of 2 actions" in result.stderr, result.stderr


def _multi_project_cfg(tmp_path, stored, mutate=None):
    root = tmp_path / "cfg"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    if mutate:
        cfg = root / "agent_workflow" / MULTI / "agent_config" / f"{MULTI}.yml"
        cfg.write_text(mutate(cfg.read_text()))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    for action, verdicts in stored.items():
        backend.write_target(
            action,
            "verdicts.json",
            [_record(p, action=action) for p in verdicts],
            force_full=True,
        )
    backend.close()
    return root


def _gate_with(tmp_path, monkeypatch, stored, mutate, *args):
    monkeypatch.chdir(_multi_project_cfg(tmp_path, stored, mutate))
    return CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, *args])


def _as_file_tool(text):
    return text.replace(
        "  - name: resummarize\n",
        "  - name: resummarize\n    kind: tool\n    granularity: File\n    impl: flatten_pages\n",
    )


def _as_disabled(text):
    return text.replace(
        "  - name: resummarize\n", "  - name: resummarize\n    is_operational: false\n"
    )


def test_a_file_tool_without_a_verdict_fails_the_gate(tmp_path, monkeypatch):
    """Its rules run on each row it returns, so rows without a verdict are not checked."""
    result = _gate_with(
        tmp_path, monkeypatch, {"summarize": [True, True]}, _as_file_tool, "--fail-under", "50"
    )
    assert result.exit_code == 1
    assert "resummarize" in result.stderr


def test_a_disabled_action_does_not_fail_the_gate(tmp_path, monkeypatch):
    """Turning an action off is routine config; it must not make CI unpassable."""
    result = _gate_with(
        tmp_path, monkeypatch, {"summarize": [True, True]}, _as_disabled, "--fail-under", "50"
    )
    assert result.exit_code == 0, result.stderr


def test_a_rate_exactly_at_a_fractional_threshold_is_not_under_it(multi_gate):
    """324/375 is exactly 86.4%, but 86.4 * 375 is 32400.000000000004."""
    verdicts = [True] * 324 + [False] * 51
    result = multi_gate({"summarize": verdicts, "resummarize": [True]}, "--fail-under", "86.4")
    assert result.exit_code == 0, result.stderr


def test_unverified_records_are_governed_by_the_threshold(tmp_path, monkeypatch):
    """20 rated records all passing plus one carrying no verdict is 20/21 —
    a rate, not an automatic failure at every setting."""
    root = tmp_path / "unver"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    backend.write_target(
        "summarize",
        "verdicts.json",
        [_record(True) for _ in range(20)] + [_no_verdict_record()],
        force_full=True,
    )
    backend.write_target(
        "resummarize", "verdicts.json", [_record(True, action="resummarize")], force_full=True
    )
    backend.close()
    monkeypatch.chdir(root)

    def gate(threshold):
        return (
            CliRunner()
            .invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", threshold])
            .exit_code
        )

    assert gate("0") == 0, "a tolerated tombstone failed at every threshold"
    assert gate("90") == 0, "20/21 is 95.2%, which clears 90"
    assert gate("99") != 0, "20/21 is 95.2%, which does not clear 99"


def test_the_gate_message_reads_as_a_sentence_under_an_action_filter(tmp_path, monkeypatch):
    """verdict_guard's publish action declares no expect: block."""
    root = tmp_path / "grammar"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    monkeypatch.chdir(root)
    result = CliRunner().invoke(
        cli,
        ["expect", "report", "-w", "verdict_guard", "--action", "publish", "--fail-under", "50"],
    )
    assert result.exit_code != 0
    assert "no action in action" not in result.stderr.lower(), result.stderr


def _tally(action, passed, total):
    from agent_actions.expectations.report import ActionTally

    return ActionTally(
        action=action, records=total, records_passed=passed, rules=(), records_total=total
    )


def test_a_long_list_of_failing_actions_is_truncated_with_its_count():
    """One ClickException line must not run to thirty action names."""
    from agent_actions.cli.expect import ExpectReportCommand

    command = ExpectReportCommand(agent="w", action=None, as_json=True, fail_under=50)
    tallies = [_tally(f"action_{i}", 0, 10) for i in range(30)]
    with pytest.raises(click.ClickException) as exc:
        names = [t.action for t in tallies]
        command._gate(tallies, 50.0, names, names, {})
    assert "and 25 more" in str(exc.value), str(exc.value)


def _skipped_record(action):
    """A record the action was skipped for: its namespace is null."""
    return {"_state": "guard_skipped", "source_guid": "guid", "content": {action: None}}


def _store(tmp_path, name, writes, mutate=None):
    root = tmp_path / name
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    if mutate:
        cfg = root / "agent_workflow" / MULTI / "agent_config" / f"{MULTI}.yml"
        cfg.write_text(mutate(cfg.read_text()))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    for action, records in writes:
        backend.write_target(action, "verdicts.json", records, force_full=True)
    backend.close()
    return root


def _both_disabled(text):
    return text.replace(
        "  - name: resummarize\n", "  - name: resummarize\n    is_operational: false\n"
    ).replace("  - name: summarize\n", "  - name: summarize\n    is_operational: false\n")


def test_gating_one_action_that_was_skipped_for_every_record_passes(tmp_path, monkeypatch):
    """It declares expectations and a run reached it, but it ran for no record.
    That is the same benign exclusion the workflow-wide gate already makes."""
    root = _store(
        tmp_path,
        "skipped",
        [
            ("summarize", [_record(True), _record(True)]),
            ("resummarize", [_skipped_record("resummarize")] * 2),
        ],
    )
    monkeypatch.chdir(root)
    result = CliRunner().invoke(
        cli, ["expect", "report", "-w", MULTI, "--action", "resummarize", "--fail-under", "50"]
    )
    assert result.exit_code == 0, result.stderr


def test_a_workflow_whose_every_action_is_disabled_can_still_pass(tmp_path, monkeypatch):
    """Excluding every action leaves nothing to gate, not something to fail."""
    root = _store(tmp_path, "alloff", [("summarize", [_record(True)] * 2)], mutate=_both_disabled)
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "50"])
    assert result.exit_code == 0, result.stderr


def test_a_disabled_action_does_not_gate_on_verdicts_it_left_behind(tmp_path, monkeypatch):
    """Switching an action off must not leave CI green only by deleting the store."""
    root = _store(
        tmp_path,
        "stale",
        [
            ("summarize", [_record(True), _record(True)]),
            ("resummarize", [_record(False, action="resummarize")] * 2),
        ],
        mutate=_as_disabled,
    )
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "50"])
    assert result.exit_code == 0, result.stderr


def test_a_scope_that_truly_declares_nothing_is_still_refused(tmp_path, monkeypatch):
    """verdict_guard's publish declares no expect: block at all."""
    root = tmp_path / "nodecl"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    monkeypatch.chdir(root)
    result = CliRunner().invoke(
        cli,
        ["expect", "report", "-w", "verdict_guard", "--action", "publish", "--fail-under", "50"],
    )
    assert result.exit_code != 0, result.output
    assert "declares" in result.stderr


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
def test_a_threshold_that_is_not_a_number_is_a_usage_error(tmp_path, monkeypatch, bad):
    root = _store(tmp_path, f"bad{bad}", [("summarize", [_record(True)] * 2)])
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", bad])
    assert result.exit_code == 2, result.output
    assert "ValueError" not in result.output, result.output


def test_an_action_whose_guard_filtered_every_record_does_not_fail_the_gate(tmp_path, monkeypatch):
    """`on_false: filter` drops the record rather than writing a null namespace,
    so the action stores no target row at all — only a disposition saying why."""
    root = tmp_path / "filtered"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    backend.write_target("summarize", "verdicts.json", [_record(True)] * 2, force_full=True)
    for i in range(2):
        backend.set_disposition("resummarize", f"guid{i}", "filtered", reason="guard")
    backend.close()
    monkeypatch.chdir(root)

    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "50"])
    assert result.exit_code == 0, result.stderr


def test_an_action_that_simply_never_ran_still_fails_the_gate(tmp_path, monkeypatch):
    """No target rows and no disposition either: the run never reached it."""
    root = tmp_path / "neverran"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    paths = ProjectPathsFactory.create_project_paths(
        MULTI, MULTI, auto_create=True, project_root=root
    )
    backend = get_storage_backend(workflow_path=str(paths.io_dir.parent), workflow_name=MULTI)
    backend.initialize()
    backend.write_target("summarize", "verdicts.json", [_record(True)] * 2, force_full=True)
    backend.close()
    monkeypatch.chdir(root)

    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "50"])
    assert result.exit_code != 0, result.output
    assert "resummarize" in result.stderr


def test_the_gate_message_states_the_actions_own_rate(multi_gate):
    """Asserted on stderr and in full: the report table on stdout prints the same
    percentage, so a substring check there passes whatever the gate computed."""
    result = multi_gate(
        {"summarize": [True, False, False], "resummarize": [True]}, "--fail-under", "90"
    )
    assert result.exit_code != 0
    assert "summarize 33% (1/3)" in result.stderr, result.stderr


def test_a_scope_with_nothing_to_gate_says_so_rather_than_exiting_quietly(tmp_path, monkeypatch):
    """Exit 0 alone reads as "checked and passed" to whoever wired it into CI."""
    root = _store(tmp_path, "quiet", [("summarize", [_record(True)] * 2)], mutate=_both_disabled)
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli, ["expect", "report", "-w", MULTI, "--fail-under", "50"])
    assert result.exit_code == 0, result.stderr
    assert "Nothing gated" in result.stderr, result.stderr
    assert "summarize" in result.stderr


def test_a_shortfall_too_small_to_print_still_reads_as_under_the_bar():
    """The fallback must not print the very number it failed against."""
    from agent_actions.cli.expect import _shortfall_rate

    text = _shortfall_rate(999999999, 1000000000, 100)
    assert text != "100%", text
    assert float(text.strip("<%")) <= 100


def test_rows_with_no_verdict_name_the_rerun_that_judges_them(multi_gate, monkeypatch):
    """A new run says "already complete" of them, so "run the workflow" was no cure."""
    bare = {"_state": "processed", "source_guid": "g", "content": {"summarize": {"summary": "x"}}}
    monkeypatch.setitem(_multi_project.__globals__, "_record", lambda passed, action: bare)

    result = multi_gate({"summarize": [True]}, "--action", "summarize", "--fail-under", "50")

    assert result.exit_code != 0
    assert f"agac run -w {MULTI} --rerun summarize" in " ".join(result.output.split())
