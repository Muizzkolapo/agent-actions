"""Tests for scan_runs event-log reads."""

from __future__ import annotations

import builtins
import json
from pathlib import Path

from agent_actions.tooling.docs.scanner.data_scanners import (
    EVENT_PROBLEM_LIMIT,
    EVENT_TAIL_LIMIT,
    scan_runs,
)


def _action_event(action_name: str) -> dict:
    return {
        "event_type": "ActionCompleteEvent",
        "meta": {"action_name": action_name},
        "data": {"action_name": action_name, "execution_time": 1.0, "record_count": 5},
    }


def _warn_event(action_name: str, message: str, level: str = "warn") -> dict:
    return {
        "event_type": "LogEvent",
        "code": "X000",
        "level": level,
        "message": message,
        "meta": {"timestamp": "2026-04-03T09:44:13Z", "action_name": action_name},
        "data": {},
    }


def _make_project(tmp_path: Path) -> Path:
    (tmp_path / "agent_config").mkdir()
    (tmp_path / "agent_config" / "wf.yml").write_text("name: wf\n")
    logs_dir = tmp_path / "agent_io" / "logs"
    logs_dir.mkdir(parents=True)
    events_path = logs_dir / "events.json"
    with open(events_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(_action_event("my_action")) + "\n")
        f.write(json.dumps(_warn_event("my_action", "records filtered")) + "\n")
    return events_path


class TestScanRunsReadsEventLogOnce:
    def test_event_log_is_read_once(self, tmp_path, monkeypatch):
        """Metrics and runtime warnings come from a single pass over events.json."""
        events_path = _make_project(tmp_path)

        opened: list[str] = []
        real_open = builtins.open

        def counting_open(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", counting_open)
        result = scan_runs(tmp_path)
        monkeypatch.undo()

        run = result["wf"]
        assert run["action_metrics"]["my_action"]["execution_time"] == 1.0
        assert [w["message"] for w in run["runtime_warnings"]] == ["records filtered"]
        assert opened.count(str(events_path)) == 1


class TestScanRunsSurfacesTheEventTail:
    """The one seam that carries a workflow's tail to the catalog generator."""

    def test_the_tail_reaches_runs_data(self, tmp_path):
        (tmp_path / "agent_config").mkdir()
        (tmp_path / "agent_config" / "wf.yml").write_text("name: wf\n")
        logs_dir = tmp_path / "agent_io" / "logs"
        logs_dir.mkdir(parents=True)
        with open(logs_dir / "events.json", "w", encoding="utf-8") as f:
            for i in range(3):
                f.write(
                    json.dumps(
                        {
                            "event_type": "ActionCompleteEvent",
                            "diagnostic": i == 1,
                            "meta": {"timestamp": f"2026-09-22T10:00:0{i}Z"},
                            "data": {"action_name": f"step_{i}"},
                        }
                    )
                    + "\n"
                )

        rows = scan_runs(tmp_path)["wf"]["events"]

        assert [r["seq"] for r in rows] == [0, 1, 2]
        assert [r["data"]["action_name"] for r in rows] == ["step_0", "step_1", "step_2"]
        assert [r["diagnostic"] for r in rows] == [False, True, False]

    def test_the_level_totals_reach_runs_data(self, tmp_path):
        """The other half of the same seam: without this the catalog's per-level
        totals silently lose every workflow and the page understates itself."""
        (tmp_path / "agent_config").mkdir()
        (tmp_path / "agent_config" / "wf.yml").write_text("name: wf\n")
        logs_dir = tmp_path / "agent_io" / "logs"
        logs_dir.mkdir(parents=True)
        with open(logs_dir / "events.json", "w", encoding="utf-8") as f:
            for level in ("error", "warn", "warn", "info"):
                f.write(json.dumps(_warn_event("step", "m", level=level)) + "\n")

        assert scan_runs(tmp_path)["wf"]["level_counts"] == {"error": 1, "warn": 2, "info": 1}


class TestScanRunsNamesOnlyRealWorkflows:
    def test_a_directory_with_no_workflow_config_is_not_a_workflow(self, tmp_path):
        """A nested agent_io directory names its run entry after itself. The
        dashboard must not offer that to a reader as a workflow."""
        (tmp_path / "agent_config").mkdir()
        (tmp_path / "agent_config" / "wf.yml").write_text("name: wf\n")
        real = tmp_path / "agent_io" / "logs"
        real.mkdir(parents=True)
        (real / "events.json").write_text(json.dumps(_action_event("step")) + "\n")
        stray = tmp_path / "agent_io" / "agent_io" / "logs"
        stray.mkdir(parents=True)
        (stray / "events.json").write_text(json.dumps(_action_event("step")) + "\n")

        result = scan_runs(tmp_path)

        assert result["wf"]["is_workflow"] is True
        assert result["agent_io"]["is_workflow"] is False


def _write_log(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _logs_dir(tmp_path: Path) -> Path:
    (tmp_path / "agent_config").mkdir()
    (tmp_path / "agent_config" / "wf.yml").write_text("name: wf\n")
    logs_dir = tmp_path / "agent_io" / "logs"
    logs_dir.mkdir(parents=True)
    return logs_dir


class TestScanRunsReadsTheLogsOfEarlierRuns:
    """Each run rotates the last one's log to events.1.json. The errors of a failed
    run must not leave the Logs view as soon as the next run starts."""

    def test_an_error_of_the_previous_run_is_kept(self, tmp_path):
        logs_dir = _logs_dir(tmp_path)
        _write_log(
            logs_dir / "events.json", [_warn_event("a", f"now {i}", "info") for i in range(3)]
        )
        _write_log(
            logs_dir / "events.1.json",
            [_warn_event("b", "before", "info"), _warn_event("b", "timed out", "error")],
        )

        run = scan_runs(tmp_path)["wf"]

        assert [(r["seq"], r["message"]) for r in run["events"]] == [
            (-2, "before"),
            (-1, "timed out"),
            (0, "now 0"),
            (1, "now 1"),
            (2, "now 2"),
        ]
        assert run["level_counts"] == {"info": 4, "error": 1}

    def test_older_runs_come_first_and_metrics_stay_those_of_the_current_run(self, tmp_path):
        logs_dir = _logs_dir(tmp_path)
        _write_log(logs_dir / "events.json", [_action_event("now")])
        _write_log(logs_dir / "events.1.json", [_warn_event("one", "run 1")])
        _write_log(logs_dir / "events.2.json", [_warn_event("two", "run 2")])
        _write_log(logs_dir / "events.10.json", [_warn_event("ten", "run 10")])
        _write_log(logs_dir / "errors.1.json", [_warn_event("one", "copy", "error")])

        run = scan_runs(tmp_path)["wf"]

        assert [(r["seq"], r["meta"]["action_name"]) for r in run["events"]] == [
            (-3, "ten"),
            (-2, "two"),
            (-1, "one"),
            (0, "now"),
        ]
        assert list(run["action_metrics"]) == ["now"]
        assert run["runtime_warnings"] == []

    def test_the_rows_of_earlier_runs_are_marked(self, tmp_path):
        """The page counts the issues of a workflow or an action from the latest run
        only, so a failure that a retry fixed stops showing as a current error."""
        logs_dir = _logs_dir(tmp_path)
        _write_log(logs_dir / "events.json", [_warn_event("a", "now", "error")])
        _write_log(logs_dir / "events.1.json", [_warn_event("a", "timed out", "error")])

        run = scan_runs(tmp_path)["wf"]

        assert [(r["message"], r.get("earlier_run", False)) for r in run["events"]] == [
            ("timed out", True),
            ("now", False),
        ]

    def test_a_run_killed_before_its_first_flush_keeps_the_earlier_logs(self, tmp_path):
        """The run rotated events.json away and wrote nothing in its place."""
        logs_dir = _logs_dir(tmp_path)
        _write_log(logs_dir / "events.1.json", [_warn_event("a", "timed out", "error")])

        run = scan_runs(tmp_path)["wf"]

        assert [(r["seq"], r["message"], r["earlier_run"]) for r in run["events"]] == [
            (-1, "timed out", True)
        ]
        assert run["level_counts"] == {"error": 1}
        assert run["action_metrics"] == {}
        assert run["events_path"] is None

    def test_the_window_stays_bounded_across_the_files(self, tmp_path):
        logs_dir = _logs_dir(tmp_path)
        _write_log(
            logs_dir / "events.1.json",
            [_warn_event("a", "old", "error") for _ in range(EVENT_PROBLEM_LIMIT)]
            + [_warn_event("a", "old", "info") for _ in range(EVENT_TAIL_LIMIT)],
        )
        _write_log(
            logs_dir / "events.json",
            [_warn_event("a", "new", "error")]
            + [_warn_event("a", "new", "info") for _ in range(9)],
        )

        rows = scan_runs(tmp_path)["wf"]["events"]
        errors = [r for r in rows if r["level"] == "error"]

        assert len(errors) == EVENT_PROBLEM_LIMIT
        assert errors[-1]["message"] == "new"
        assert all(r["earlier_run"] for r in errors[:-1])
        assert "earlier_run" not in errors[-1]
        assert min(r["seq"] for r in rows if r["level"] == "info") == 10 - EVENT_TAIL_LIMIT
