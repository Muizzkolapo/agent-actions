"""Unicode writes one letter in more than one way; a search finds it in each of them.

A composed letter and the letter with its marks are the same text to a reader, as are full
and half width. The shown chunk keeps the text as the source wrote it.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata

import pytest

from agent_actions.knowledge import methods
from agent_actions.knowledge.api import ensure_indexes
from agent_actions.knowledge.chunks import Chunk
from tests.unit.knowledge.conftest import find, make_project

TEXTS = {
    "korean": ("상품을 돌려주면 환불합니다", "돌려주면"),
    "japanese": ("届いたデータがガイドと違う", "届いたデータがガイドと違う"),
    "greek": ("Η επιστροφή χρημάτων γίνεται", "επιστροφή"),
    "russian": ("Верните мой платёж сегодня", "платёж"),
    "vietnamese": ("Chính sách hoàn tiền", "hoàn tiền"),
    "hindi": ("आपकी धनवापसी नीति क्या है", "धनवापसी"),
    "arabic": ("سياسة إعادة الأموال", "إعادة"),
    "latin": ("Der Kündigungstermin im März", "Kündigungstermin"),
}
WORD_METHODS = ["keyword", "all_words", "phrase", "fuzzy"]


def _project(tmp_path, form: str):
    files = {
        f"knowledge/{name}.md": unicodedata.normalize(form, text)
        for name, (text, _) in TEXTS.items()
    }
    base = {"sources": ["knowledge/*.md"], "index": ["keyword", "fuzzy"]}
    return make_project(tmp_path / "p", files, {"kb": base})


@pytest.mark.parametrize("source_form", ["NFC", "NFD"])
@pytest.mark.parametrize("query_form", ["NFC", "NFD"])
def test_a_word_of_each_script_is_found(tmp_path, source_form, query_form):
    root = _project(tmp_path, source_form)

    for name, (text, word) in TEXTS.items():
        asked = unicodedata.normalize(query_form, word)
        for method in WORD_METHODS:
            found = find(root, "kb", {method: 1.0}, asked)["matches"]
            assert [m["origin"] for m in found] == [f"knowledge/{name}.md"], (name, method)
            assert found[0]["text"] == unicodedata.normalize(source_form, text)


@pytest.mark.parametrize(
    ("other", "word"), [("ﾃﾞｰﾀ", "データ"), ("Ｒｅｆｕｎｄ", "refund"), ("ofﬁcial", "official")]
)
def test_width_and_ligatures_make_no_other_word(tmp_path, other, word):
    files = {"knowledge/a.md": f"({other}) 42", "knowledge/b.md": f"({word}) 43"}
    base = {"sources": ["knowledge/*.md"], "index": ["keyword"]}
    root = make_project(tmp_path / "p", files, {"kb": base})

    assert find(root, "kb", {"keyword": 1.0}, word)["count"] == 2
    assert find(root, "kb", {"keyword": 1.0}, other)["count"] == 2


def test_a_part_of_a_hindi_word_is_not_a_word(tmp_path):
    files = {"knowledge/a.md": "नियम", "knowledge/b.md": "नीति"}
    base = {"sources": ["knowledge/*.md"], "index": ["keyword"]}
    root = make_project(tmp_path / "p", files, {"kb": base})

    found = find(root, "kb", {"keyword": 1.0}, "नीति")["matches"]

    assert [m["origin"] for m in found] == ["knowledge/b.md"]


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_an_id_and_a_where_value_match_in_each_form(tmp_path, form):
    other = "NFD" if form == "NFC" else "NFC"
    records = [
        {"id": unicodedata.normalize(form, "환불-1"), "t": "refund", "city": "x"},
        {"id": "b", "t": "refund", "city": unicodedata.normalize(form, "Zürich")},
        {"id": "c", "t": "refund", "city": "Zurich"},
    ]
    source = {"path": "k.json", "text": ["t"], "id": "id", "metadata": ["city"]}
    base = {"sources": [source], "index": ["keyword"]}
    root = make_project(tmp_path / "p", {"k.json": json.dumps(records)}, {"kb": base})

    by_id = find(root, "kb", {"key": 1.0}, unicodedata.normalize(other, "환불-1"))["matches"]
    city = {"city": unicodedata.normalize(other, "Zürich")}
    by_city = find(root, "kb", {"keyword": 1.0}, "refund", where=city)["matches"]

    assert [m["id"] for m in by_id] == [records[0]["id"]]
    assert [m["id"] for m in by_city] == ["b"]


def test_an_index_of_another_form_is_built_again(tmp_path, monkeypatch):
    root = _project(tmp_path, "NFD")
    with monkeypatch.context() as earlier:
        for kind in ("keyword", "fuzzy"):
            earlier.setitem(methods.INDEX_SETTINGS, kind, methods.TOKENIZERS[kind])
        earlier.setattr(methods, "search_form", lambda text: text)
        old = ensure_indexes(root, "kb", {"keyword"}, sandbox=False)

    result = find(root, "kb", {"keyword": 1.0}, "돌려주면")

    assert result["index"] != old
    assert [m["origin"] for m in result["matches"]] == ["knowledge/korean.md"]


def test_a_second_index_is_built_while_a_statement_of_the_connection_is_open():
    """SQLite 3.45 leaves the insert of the first index open, and replaces no function then."""
    conn = sqlite3.connect(":memory:")
    methods.build_chunks_table(conn, [Chunk(i, i, i, i, "a file", {}) for i in "ab"])
    methods.INDEX_BUILDERS["keyword"](conn)
    still_open = conn.execute("SELECT search_form(title) FROM chunks")
    assert still_open.fetchone() == ("a",)

    methods.INDEX_BUILDERS["fuzzy"](conn)

    assert conn.execute("SELECT count(*) FROM chunks").fetchone() == (2,)


@pytest.mark.parametrize("method", WORD_METHODS)
@pytest.mark.parametrize(
    ("written", "asked"),
    [
        ("\u26a0\ufe0fWarning: hot surface", "warning"),
        ("\u2764\ufe0fgreat", "great"),
        ("\u00a9\ufe0f2024 Acme", "2024"),
        ("Warning: hot surface", "\u26a0\ufe0fWarning"),
    ],
)
def test_a_word_after_an_emoji_is_a_word(tmp_path, written, asked, method):
    base = {"sources": ["knowledge/*.md"], "index": ["keyword", "fuzzy"]}
    root = make_project(tmp_path / "p", {"knowledge/a.md": written}, {"kb": base})

    assert find(root, "kb", {method: 1.0}, asked)["count"] == 1
