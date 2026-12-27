"""Line breaks, brackets and control characters of a record, in a guard and in the terminal."""

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from agent_actions.cli import status
from agent_actions.cli.preview import PreviewCommand
from agent_actions.input.preprocessing.field_resolution.resolver import FieldReferenceResolver
from agent_actions.input.preprocessing.filtering.evaluator import GuardEvaluator
from agent_actions.logging.core.events import BaseEvent, EventLevel
from agent_actions.logging.core.handlers.console import ConsoleEventHandler


@pytest.mark.parametrize(
    ("pattern", "matches"), [("Dear%", True), ("%refund", True), ("%", True), ("Dear", False)]
)
def test_like_matches_over_a_line_break(pattern, matches):
    result = GuardEvaluator().evaluate(
        {"source": {"text": "Dear team,\n\nI want a refund"}},
        {"clause": f'source.text LIKE "{pattern}"', "behavior": "filter"},
    )
    assert result.should_execute is matches


def test_a_value_with_braces_is_not_read_as_a_reference():
    fields = {"a": {"text": "{b.name}"}, "b": {"name": "B"}}
    assert FieldReferenceResolver().substitute("{a.text} {b.name}", fields) == "{b.name} B"


def _console() -> tuple[Console, io.StringIO]:
    out = io.StringIO()
    return Console(file=out, width=300), out


def test_the_status_table_shows_an_error_with_brackets(tmp_path, monkeypatch):
    command = status.StatusCommand(SimpleNamespace(agent="w", as_json=False))
    command.console, out = _console()
    action = {"name": "a", "status": "failed", "error": "no field [/items] in [red]"}
    report = {"run_status": "failed", "actions": [action]}
    monkeypatch.setattr(status, "status_report", lambda *_: report)
    command.execute(project_root=tmp_path)
    assert "no field [/items] in [red]" in out.getvalue()


def test_a_control_character_shows_as_a_symbol():
    text = "one\x1b[2Ktwo"
    preview = PreviewCommand("w", "a", 10, 0, "table", False)
    preview.console, table = _console()
    preview._show_table([{"content": {"text": text}}])
    console, log = _console()
    ConsoleEventHandler(show_timestamp=False, console=console).handle(
        BaseEvent(level=EventLevel.ERROR, message=text)
    )
    for shown in (table.getvalue(), log.getvalue()):
        assert "one\u241b[2Ktwo" in shown and "\x1b" not in shown
