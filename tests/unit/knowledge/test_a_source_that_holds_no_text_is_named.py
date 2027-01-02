"""A search cannot find a source without text, so the run names that source.

Nothing is refused: a table of no rows can be right.
"""

import logging

import pytest

from agent_actions.knowledge import index as index_module
from agent_actions.knowledge.api import ensure_indexes
from tests.unit.knowledge.conftest import make_project


def _warnings(tmp_path, caplog, files):
    root = make_project(tmp_path / "p", files, {"help": {"sources": list(files)}})
    said = []
    # The first run builds the index, the second one finds it built.
    for _ in range(2):
        index_module._told.clear()
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="agent_actions.knowledge.index"):
            ensure_indexes(root, "help", {"keyword"}, sandbox=False)
            ensure_indexes(root, "help", {"keyword", "fuzzy"}, sandbox=False)
        said.append([record.getMessage() for record in caplog.records])
    assert said[0] == said[1]
    return said[0]


@pytest.mark.parametrize(
    ("name", "text"), [("a.md", ""), ("a.md", " \n"), ("a.json", "[]"), ("a.csv", "q,a\n")]
)
def test_a_source_without_text_is_named_once(tmp_path, caplog, name, text):
    files = {f"kb/{name}": text, "kb/refund.md": "The refund policy."}

    (warning,) = _warnings(tmp_path, caplog, files)

    assert warning == f"knowledge base 'help': no text in kb/{name}, so no search finds it"


def test_a_base_without_any_text_says_that_nothing_is_found(tmp_path, caplog):
    (warning,) = _warnings(tmp_path, caplog, {"kb/a.md": ""})

    assert "The base holds no text at all: each search finds nothing" in warning


def test_a_base_whose_sources_hold_text_warns_of_nothing(tmp_path, caplog):
    assert _warnings(tmp_path, caplog, {"kb/a.md": "The refund policy."}) == []
