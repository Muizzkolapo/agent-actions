"""The support_resolution example: the routing rules decide the team, a person approves.

The model answers one field per step. `format_output` applies the routing rules
(seed_data/routing_rules.json) to the model's own type, severity and area, and sends a
ticket to a person when the model's team differs. The sandbox scenario (sandbox.yml)
gives each ticket the answers of a good model, and plants one wrong team on T-306.
"""

from __future__ import annotations

import importlib.util
import json
import shutil

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "support_resolution"
_RUN_OUTPUT = shutil.ignore_patterns(
    "store", "target", "sandbox", ".agac", "*.db", "*.csv", "eval.md"
)


def _tools():
    path = EXAMPLE / "tools" / "support_resolution" / "package_triage_result.py"
    spec = importlib.util.spec_from_file_location("support_resolution_tools", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rules():
    seed = EXAMPLE / "agent_workflow" / "support_resolution" / "seed_data"
    return json.loads((seed / "routing_rules.json").read_text(encoding="utf-8"))


def test_the_routing_rules_pick_the_team():
    route = _tools().route_team
    rules = _rules()
    assert route("bug", "critical", "ui", rules) == "backend"  # escalation first
    assert route("bug", "high", "reports", rules) == "platform"  # area and type
    assert route("performance", "high", "ui", rules) == "frontend"  # area only
    assert route("question", "low", "documentation", rules) == "docs"
    assert route("question", "low", "", rules) == "support"  # no rule matches


def test_a_team_that_differs_from_the_rules_goes_to_a_person():
    package = _tools().package_triage_result
    data = {
        "source": {"id": "T-1", "title": "Docs question"},
        "classify_issue": {"issue_type": "question"},
        "assess_severity": {"severity": "low"},
        "identify_area": {"product_area": "documentation"},
        "assign_team": {"assigned_team": "backend"},
        "summarize_issue": {"summary": "The user asks how to post an article."},
        "draft_response": None,  # skipped by the guard: the severity is low
        "seed": {"routing_rules": _rules()},
    }
    triage = package(data)
    assert triage["rule_team"] == "docs"
    assert triage["status"] == "needs_person"
    assert "the routing rules give docs" in triage["reasons"]

    data["assign_team"] = {"assigned_team": "docs"}
    assert package(data)["status"] == "ready"


def test_the_sandbox_run_sends_only_the_planted_mistake_to_a_person(tmp_path):
    root = tmp_path / "support_resolution"
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)

    result = run_agac(root, "sandbox", "check", "-w", "support_resolution")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = run_agac(
        root, "records", "-w", "support_resolution", "-A", "golden_check", "--sandbox"
    )
    assert shown.returncode == 0, shown.stdout + shown.stderr

    lines = shown.stdout.splitlines()
    start = max(i for i, line in enumerate(lines) if line in ("[", "[]"))
    rows = json.loads("\n".join(lines[start:]))
    status = {
        row["content"]["format_output"]["ticket_id"]: row["content"]["format_output"]["status"]
        for row in rows
    }
    assert len(status) == 12
    assert {t for t, s in status.items() if s == "needs_person"} == {"T-306"}
    matched = {
        row["content"]["golden_check"]["ticket_id"]: row["content"]["golden_check"]["matched"]
        for row in rows
    }
    assert matched.pop("T-306") == 3
    assert set(matched.values()) == {4}
    # The reviewer sees the golden value next to the workflow's call.
    t306 = next(r["content"] for r in rows if r["content"]["golden_check"]["ticket_id"] == "T-306")
    assert t306["format_output"]["assigned_team"] == "backend"
    assert t306["golden_check"]["golden_assigned_team"] == "docs"
