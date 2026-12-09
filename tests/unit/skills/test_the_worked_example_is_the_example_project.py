"""The design skill's worked example shows the files of examples/release_notes, word for word.

The example project is run offline by an integration test, so a file the skill page
shows that differs from the project's would teach a workflow nobody ran.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PAGE = (
    ROOT / "agent_actions" / "skills" / "agac-workflow-design" / "references" / "worked-example.md"
)
EXAMPLE = ROOT / "examples" / "release_notes"
# A file's path, alone in backticks at the start of a paragraph, then its fenced block.
_SHOWN = re.compile(r"^`([\w/.-]+\.(?:yml|md|py))`[^\n]*\n\n```\w+\n(.*?)^```", re.M | re.S)


def _shown() -> dict[str, str]:
    return dict(_SHOWN.findall(PAGE.read_text(encoding="utf-8")))


def test_the_page_shows_the_workflow_its_schemas_prompts_and_tool():
    assert set(_shown()) == {
        "agent_workflow/release_notes/agent_config/release_notes.yml",
        "schema/release_notes/change_summary.yml",
        "schema/release_notes/note.yml",
        "prompt_store/release_notes.md",
        "tools/release_notes/publish.py",
    }


@pytest.mark.parametrize("path", sorted(_shown()))
def test_each_file_shown_is_the_example_projects_file(path):
    assert _shown()[path] == (EXAMPLE / path).read_text(encoding="utf-8")
