"""The release_notes example, the worked example of the design skill, runs offline.

`agac run --sandbox` answers each LLM action with the mock: the router sends each record
to one branch or filters it, the join gathers the branches, the check measures the
headlines across the file, and the sink writes one Markdown file of the notes.
"""

import re
import shutil
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "release_notes"
WORKFLOW = "release_notes"
ENV = {"OPENAI_API_KEY": ""}


def _agac(project: Path, *args: str) -> str:
    result = run_agac(project, *args, "-w", WORKFLOW, env=ENV)
    output = " ".join((result.stdout + result.stderr).split())
    assert result.returncode == 0, output[-3000:]
    return output


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> Path:
    project = tmp_path_factory.mktemp("notes") / WORKFLOW
    shutil.copytree(EXAMPLE, project)
    return project


@pytest.fixture(scope="module")
def run(project) -> str:
    return _agac(project, "run", "--sandbox", "--fresh")


def test_inspect_shows_the_router_and_the_join_and_warns_of_no_contract(project):
    output = _agac(project, "inspect")

    assert "by_type route on summarize_change.change_type" in output, output
    assert "default → filter" in output
    assert "notes join of write_feature_note, write_fix_note" in output
    assert "prompt-contract" not in output, output


def test_each_record_takes_one_branch_and_the_sink_writes_their_notes(project, run):
    cases = re.search(r"by_type (\d+) records in [\d.]+s — feature (\d+), fix (\d+)", run)
    published = re.search(r"publish (\d+) records", run)
    notes = (project / "release" / "RELEASE_NOTES.md").read_text(encoding="utf-8")

    assert cases and published, run
    routed, features, fixes = map(int, cases.groups())
    assert features + fixes == int(published.group(1)) <= routed <= 4
    assert notes.count("## ") == int(published.group(1))
    assert "7 completed" in run, run
