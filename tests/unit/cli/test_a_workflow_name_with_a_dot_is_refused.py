"""Commands read ``report.v2`` as the workflow ``report``, so they refuse the name."""

from __future__ import annotations

import click
import pytest
from click.testing import CliRunner

from agent_actions.cli.cli_decorators import workflow_option


@click.command()
@workflow_option()
def command(agent):
    click.echo(f"works on {agent}")


@pytest.mark.parametrize("name", ["report.v2", "report.v2.yml", "a.b.c"])
def test_the_name_is_refused_with_its_repair(name):
    result = CliRunner().invoke(command, ["-w", name])

    assert result.exit_code == 2
    assert "a workflow name cannot hold a dot" in result.output
    assert "works on" not in result.output


@pytest.mark.parametrize("name", ["report", "report.yml", "agent_config/report.yml", "../report"])
def test_a_name_without_a_dot_is_taken(name):
    assert CliRunner().invoke(command, ["-w", name]).output == f"works on {name}\n"
