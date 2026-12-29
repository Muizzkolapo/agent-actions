"""`agac inspect` prints a name that holds a closing tag as written, not as markup."""

import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli

SOURCE = Path(__file__).parent / "fixtures" / "expectation_authors"
WORKFLOW = "batch_field_rules"
ODD = "sec[/b]"
READER = "reads"

EXTRA_ACTION = """  - name: "reads"
    dependencies: [summarize]
    intent: "Reads summarize"
    schema: batch_field_rules_output
    prompt: "Use {{ summarize.summary }}"
    context_scope: { observe: [summarize.summary, "summarize.[/x]"] }
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    shutil.copytree(SOURCE, root, ignore=shutil.ignore_patterns("logs"))
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(config.read_text().rstrip("\n") + "\n" + EXTRA_ACTION)
    schema = root / "schema" / WORKFLOW / "batch_field_rules_output.yml"
    schema.write_text(
        schema.read_text().replace(
            "additionalProperties: true",
            '  - id: "[/x]"\n    type: string\nadditionalProperties: true',
        )
    )
    monkeypatch.chdir(root)
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.setenv("OLLAMA_API_KEY", "not-used")
    return root


def test_an_action_name_with_brackets_is_refused_as_written(project):
    config = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    config.write_text(config.read_text().replace(READER, ODD))

    result = CliRunner().invoke(cli, ["inspect", "action", "-w", WORKFLOW, "summarize"])

    assert result.exit_code == 1
    assert f"Action names the store cannot hold: ['{ODD}']" in result.output


def test_a_schema_field_with_a_closing_tag_is_printed_in_the_context(project):
    result = CliRunner().invoke(cli, ["inspect", "context", "-w", WORKFLOW, READER])

    assert result.exit_code == 0, result.output
    assert "[/x]" in result.output
