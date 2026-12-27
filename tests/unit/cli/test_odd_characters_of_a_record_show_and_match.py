"""Line breaks, brackets and control characters of a record, in a guard and in the terminal."""

import io
import json
from types import SimpleNamespace

import pytest
from rich.console import Console

from agent_actions.cli import status, trace_diff, traces
from agent_actions.cli.preview import PreviewCommand
from agent_actions.input.preprocessing.field_resolution.resolver import FieldReferenceResolver
from agent_actions.input.preprocessing.filtering.evaluator import GuardEvaluator
from agent_actions.logging.core.events import BaseEvent, EventLevel
from agent_actions.logging.core.handlers.console import ConsoleEventHandler
from agent_actions.utils.terminal_text import printable_json


@pytest.mark.parametrize(
    ("pattern", "matches"), [("Dear%", True), ("%refund", True), ("%", True), ("Dear", False)]
)
def test_like_matches_over_a_line_break(pattern, matches):
    result = GuardEvaluator().evaluate(
        {"source": {"text": "Dear team,\n\nI want a refund"}},
        {"clause": f'source.text LIKE "{pattern}"', "behavior": "filter"},
    )
    assert result.should_execute is matches


@pytest.mark.parametrize("text", ["it is done\n", "it is\ndone", "it is done"])
def test_like_accepts_the_line_break_that_ends_a_text(text):
    guard = {"clause": 'a.text LIKE "%done"', "behavior": "filter"}
    assert GuardEvaluator().evaluate({"a": {"text": text}}, guard).should_execute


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


@pytest.mark.parametrize("module", [traces, trace_diff])
def test_a_trace_sends_the_terminal_no_code(module, capsys):
    module._say("one\x1b]0;title\x07\x9b2K\ntwo")
    assert capsys.readouterr().out == "one\u241b]0;title\u2407\ufffd2K\ntwo\n"


def test_a_printed_trace_shows_its_text_with_symbols(capsys):
    row = {"action_name": "a", "record_id": "r", "attempt": 1, "response_text": "\x1b[31mred"}
    traces._print_trace(row)
    out = capsys.readouterr().out
    assert "\u241b[31mred" in out and "\x1b" not in out


def test_a_raw_preview_holds_no_control_character(capsys):
    PreviewCommand("w", "a", 10, 0, "raw", False)._show_raw([{"content": "\x9b2J"}])
    assert "\x9b" not in capsys.readouterr().out


def test_printed_json_holds_the_same_values_and_no_control_character():
    text = "a\x1b\x7f\x9b\u00e9"
    shown = printable_json(json.dumps(text, ensure_ascii=False))
    assert json.loads(shown) == text
    assert "\u00e9" in shown and not any(0x7F <= ord(c) < 0xA0 or ord(c) < 0x20 for c in shown)
