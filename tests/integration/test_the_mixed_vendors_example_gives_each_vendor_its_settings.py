"""The mixed_vendors example: three vendors in one workflow, offline.

`agac sandbox check` runs it with the mock. `agac inspect` loads it with made-up keys: each
action has the key and the parameters of its own vendor, no setting gives a warning, and a
change of the model alone brings the settings of the new vendor.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path

import pytest

from tests._support.agac_cli import REPO, run_agac

EXAMPLE = REPO / "examples" / "mixed_vendors"
WORKFLOW = "mixed_vendors"
KEYS = {"OPENAI_API_KEY": "made-up", "ANTHROPIC_API_KEY": "made-up"}
_RUN_OUTPUT = shutil.ignore_patterns("store", "target", "sandbox", ".agac", "*.db", "output")


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / WORKFLOW
    shutil.copytree(EXAMPLE, root, ignore=_RUN_OUTPUT)
    return root


def _settings(project: Path, action: str) -> dict[str, tuple[object, str]]:
    result = run_agac(project, "inspect", "-w", WORKFLOW, "action", action, "--json", env=KEYS)
    assert result.returncode == 0, result.stdout + result.stderr
    facts = json.loads(result.stdout)["settings"]
    return {name: (fact["value"], fact["source"]) for name, fact in facts.items()}


def _on_claude(project: Path) -> None:
    path = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    text = path.read_text()
    ollama = "    model_vendor: ollama_local\n    model_name: gemma4:e2b\n"
    assert text.count(ollama) == 1
    claude = "    model_vendor: anthropic\n    model_name: claude-haiku-5-5\n"
    path.write_text(text.replace(ollama, claude))


def test_the_sandbox_check_holds_and_the_table_has_one_row_per_claim(project):
    result = run_agac(project, "sandbox", "check", "-w", WORKFLOW)
    assert result.returncode == 0, result.stdout + result.stderr

    with open(project / "output" / "sandbox" / "claims.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [(row["id"], row["decision"], row["rule"]) for row in rows] == [
        ("C-01", "approve", "R2"),
        ("C-02", "approve", "R3"),
        ("C-03", "reject", "R2"),
        ("C-04", "ask", "R1"),
        ("C-05", "ask", "R5"),
        ("C-06", "reject", "R6"),
    ]
    assert all(row["answer"] for row in rows)
    assert not (project / "output" / "claims.csv").exists()


def test_each_action_has_the_key_and_the_parameters_of_its_vendor(project):
    result = run_agac(project, "inspect", "-w", WORKFLOW, env=KEYS)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "Pre-flight" not in output, output

    read, check, write = (
        _settings(project, action) for action in ("read_claim", "check_policy", "write_answer")
    )
    assert read["api_key"] == ("OPENAI_API_KEY", "usual variable of 'openai'")
    assert read["vendor_params.store"] == (False, "vendors.openai")
    assert check["api_key"] == ("ANTHROPIC_API_KEY", "usual variable of 'anthropic'")
    assert [s["reasoning"] for s in (read, check, write)] == [
        ("off", "action"),
        ("high", "action"),
        ("off", "action"),
    ]
    assert not any(name.startswith("vendor_params") for name in check)
    assert "api_key" not in write
    assert write["vendor_params.options"] == ({"num_ctx": 8192}, "vendors.ollama_local")


def test_the_readme_shows_the_settings_that_inspect_prints(project):
    readme = (EXAMPLE / "README.md").read_text()
    shown = readme.split("```text\n")[1].split("```")[0].strip().splitlines()

    result = run_agac(project, "inspect", "-w", WORKFLOW, "action", "write_answer", env=KEYS)

    printed = [line.strip() for line in result.stdout.splitlines()]
    assert [line.strip() for line in shown if line.strip() not in printed] == []


def test_the_two_commented_lines_send_the_openai_actions_to_a_gateway(project):
    path = project / "agent_actions.yml"
    text = path.read_text()
    for line in ("api_key: GATEWAY_KEY", "base_url: https://gateway.example.com/v1"):
        assert text.count(f"    # {line}\n") == 1
        text = text.replace(f"    # {line}\n", f"    {line}\n")
    path.write_text(text)

    read, check = _settings(project, "read_claim"), _settings(project, "check_policy")

    assert read["api_key"] == ("GATEWAY_KEY", "vendors.openai")
    assert read["base_url"] == ("https://gateway.example.com/v1", "vendors.openai")
    assert check["api_key"] == ("ANTHROPIC_API_KEY", "usual variable of 'anthropic'")
    assert "base_url" not in check


def test_a_change_of_the_model_brings_the_new_vendors_settings_and_the_warnings(project):
    _on_claude(project)

    settings = _settings(project, "write_answer")
    assert settings["api_key"] == ("ANTHROPIC_API_KEY", "usual variable of 'anthropic'")
    assert not any(name.startswith("vendor_params") for name in settings)

    result = run_agac(project, "inspect", "-w", WORKFLOW, env=KEYS)
    output = " ".join((result.stdout + result.stderr).split())
    message = (EXAMPLE / "README.md").read_text().split("```text\n")[2].splitlines()[0]
    assert re.sub(r"\s+", " ", message) in output
