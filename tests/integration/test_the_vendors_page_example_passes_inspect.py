"""The first example of the Vendor Settings page gives each action its own vendor's key.

The page's files are taken as written and read by `agac inspect`, which names the key
variable of each action whose variable is not set.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests._support.agac_cli import REPO, run_agac

PAGE = REPO / "docs.agent-actions" / "docs" / "reference" / "configuration" / "vendors.md"
MISSING_KEY = re.compile(r"'(\w+)' is not set \(required by action '(\w+)', vendor '([\w-]+)'\)")


def _shown_files() -> dict[str, str]:
    """The files of the first example, by the path each one starts with."""
    first_part = PAGE.read_text(encoding="utf-8").split("\n## ")[0]
    blocks = re.findall(r"^```yaml\n# (\S+)\n(.*?)^```$", first_part, re.M | re.S)
    return dict(blocks)


@pytest.fixture
def project(tmp_path) -> Path:
    for path, text in _shown_files().items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    (workflow,) = (tmp_path / "agent_workflow").iterdir()
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    return tmp_path


def _inspect(project: Path, env: dict[str, str]) -> str:
    (workflow,) = (project / "agent_workflow").iterdir()
    result = run_agac(project, "inspect", "-w", workflow.name, env=env)
    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, output
    return output


def test_each_action_reads_the_key_of_its_own_vendor(project):
    vendors = yaml.safe_load((project / "agent_actions.yml").read_text())["vendors"]
    keys = {vendor: settings["api_key"] for vendor, settings in vendors.items()}

    read = MISSING_KEY.findall(_inspect(project, dict.fromkeys(keys.values(), "")))

    assert len(keys) == 2
    assert {(vendor, key) for key, _action, vendor in read} == set(keys.items())


def test_with_both_keys_set_the_example_gives_no_warning(project):
    vendors = yaml.safe_load((project / "agent_actions.yml").read_text())["vendors"]
    keys = {settings["api_key"]: "made-up" for settings in vendors.values()}

    output = _inspect(project, keys)

    assert "● validated" in output
    assert "Pre-flight" not in output
