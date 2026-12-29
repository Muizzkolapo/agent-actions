"""The last of two equal keys of a JSON object counts, and a warning names the key once."""

import io
import json
import logging
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_actions.input.loaders.data_source import resolve_start_node_data_source
from agent_actions.input.loaders.file_reader import FileReader
from agent_actions.logging.core.manager import get_manager
from agent_actions.prompt.context.static_loader import StaticDataLoader
from agent_actions.utils.json_parsing import parse_llm_json

TWICE = '[{"id": 1, "price": 10, "price": 20}, {"id": 2, "price": 1, "price": 2}]'
READ = [{"id": 1, "price": 20}, {"id": 2, "price": 2}]


@pytest.fixture(autouse=True)
def _a_run():
    manager = get_manager()
    before = manager.get_context("correlation_id")
    manager.set_context(correlation_id=f"run-{uuid.uuid4().hex[:8]}")
    yield
    manager.set_context(correlation_id=before)


@pytest.fixture
def warned(caplog):
    caplog.set_level(logging.WARNING, logger="agent_actions")
    return lambda: [r.getMessage() for r in caplog.records if "more than once" in r.getMessage()]


def test_a_staged_file_is_read_and_its_repeated_key_is_named_once(tmp_path, warned):
    file = tmp_path / "agent_io" / "staging" / "orders.json"
    file.parent.mkdir(parents=True)
    file.write_text(TWICE)

    assert FileReader(str(file)).read() == READ
    assert FileReader(str(file)).read() == READ

    (said,) = warned()
    assert '"price"' in said and "agent_io/staging/orders.json" in said
    assert str(tmp_path) not in said


def test_each_file_is_named(tmp_path, warned):
    for name in ("a.json", "b.json", "clean.json"):
        (tmp_path / name).write_text(
            TWICE if name != "clean.json" else '{"a": {"id": 1}, "id": 2}'
        )
        FileReader(str(tmp_path / name)).read()

    assert ["a.json" in warned()[0], "b.json" in warned()[1], len(warned())] == [True, True, 2]


def test_a_key_repeated_below_the_depth_of_the_c_decoder_is_named(tmp_path, warned):
    deep = tmp_path / "deep.json"
    deep.write_text('{"a":' * 3000 + '{"low": 1, "low": 2}' + "}" * 3000)

    FileReader(str(deep)).read()

    (said,) = warned()
    assert '"low"' in said


def test_a_seed_file_with_a_repeated_key_is_named(tmp_path, warned):
    (tmp_path / "limits.json").write_text('{"max": 1, "max": 2}')

    loaded = StaticDataLoader(tmp_path).load_static_data({"limits": "limits.json"})

    assert loaded == {"limits": {"max": 2}}
    (said,) = warned()
    assert '"max"' in said and "limits.json" in said


def test_an_api_source_with_a_repeated_key_is_named_without_its_query(tmp_path, warned):
    source = {"type": "api", "url": "https://api.example.com/items?key=k1"}
    with patch("urllib.request.urlopen", return_value=io.BytesIO(TWICE.encode())):
        found = resolve_start_node_data_source(Path(tmp_path), source, "extract")

    assert json.loads((Path(found.directories[0]) / "extract.json").read_text()) == READ
    (said,) = warned()
    assert said.startswith("https://api.example.com/items has the key") and "k1" not in said


@pytest.mark.parametrize("fence", ["{}", "```json\n{}\n```"])
def test_an_answer_with_a_repeated_key_is_named_once_for_its_action(fence, warned):
    text = fence.replace("{}", '{"label": "a", "label": "b"}')
    for action in ("classify", "classify", "score"):
        with get_manager().context(action_name=action):
            assert parse_llm_json(text) == {"label": "b"}

    first, second = warned()
    assert '"label"' in first and "'classify'" in first and "'score'" in second


def test_the_next_run_says_it_again(warned):
    for run in ("one", "two"):
        with get_manager().context(action_name="classify", correlation_id=run):
            parse_llm_json('{"label": 1, "label": 2}')

    assert len(warned()) == 2


def test_a_long_or_odd_key_does_not_fill_the_log(warned):
    key = "k\x1b[31m" + "x" * 5000
    with get_manager().context(action_name="classify"):
        parse_llm_json(json.dumps({key: 1})[:-1] + ", " + json.dumps({key: 2})[1:])

    (said,) = warned()
    assert "\x1b" not in said and len(said) < 500
