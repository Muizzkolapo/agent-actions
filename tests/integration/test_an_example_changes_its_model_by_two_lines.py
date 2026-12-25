"""`use_model.sh openai` changes the vendor and the model of an example, and nothing else.

What only Ollama takes is under `vendors:` in the example's agent_actions.yml, so it does not
reach an OpenAI action, and the key is the usual variable of the vendor.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests._support.agac_cli import REPO, run_agac

EXAMPLES = sorted(script.parent for script in (REPO / "examples").glob("*/use_model.sh"))
_RUN_OUTPUT = shutil.ignore_patterns("store", "target", "sandbox", ".agac", "*.db", "output")


def _settings(project: Path, workflow: Path) -> dict[str, dict[str, str]]:
    actions = yaml.safe_load(workflow.read_text())["actions"]
    action = next(a["name"] for a in actions if "prompt" in a)
    result = run_agac(
        project,
        *("inspect", "-w", project.name, "action", action, "--json"),
        env={"OPENAI_API_KEY": "made-up"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    settings: dict[str, dict[str, str]] = json.loads(result.stdout)["settings"]
    return settings


def test_there_are_examples_with_the_script():
    assert len(EXAMPLES) == 6


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda path: path.name)
def test_openai_gets_the_model_and_no_setting_of_ollama(tmp_path, example):
    project = tmp_path / example.name
    shutil.copytree(example, project, ignore=_RUN_OUTPUT)
    workflow = project / "agent_workflow" / example.name / "agent_config" / f"{example.name}.yml"
    before = workflow.read_text().splitlines()

    local = _settings(project, workflow)
    subprocess.run(
        ["bash", "use_model.sh", "openai"], cwd=project, check=True, capture_output=True
    )
    openai = _settings(project, workflow)

    after = workflow.read_text().splitlines()
    assert [i for i, line in enumerate(after) if line != before[i]] == [
        i for i, line in enumerate(before) if line.endswith("# use_model")
    ]
    assert local["vendor_params.think"] == {"value": False, "source": "vendors.ollama_local"}
    assert openai["model_name"]["value"] == "gpt-6-luna"
    assert openai["api_key"]["source"] == "usual variable of 'openai'"
    assert not any(name.startswith("vendor_params") for name in openai)
