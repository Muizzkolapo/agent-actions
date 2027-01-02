"""The search methods of a knowledge base: each builds its index and searches it.

A method compiles its own query from the raw query text, so no FTS5 syntax a record holds
reaches SQLite. ``where`` is applied inside each search, before the ``candidates`` limit.
Adding a method changes only this module, its tests and one docs row.
"""

from __future__ import annotations

import functools
import itertools
import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from agent_actions.knowledge.chunks import Chunk

MAX_TERMS = 32
MAX_TRIGRAMS = 64
TITLE_WEIGHT = 2.0
_LETTERS = re.compile(r"\w+")
# An accent that no single character holds together with its letter, such as the one of "x\u0304".
_LOOSE_ACCENTS = re.compile("(?<=\\w)[\u0300-\u036f]+")
# What chooses between two drawings of one character: the end of the emoji "\u26a0\ufe0f".
_DRAWINGS = re.compile("[\ufe00-\ufe0f\U000e0100-\U000e01ef]")

# English stopwords, and the pieces a contraction leaves (can't -> can, t).
STOPWORDS = frozenset(
    """a about above after again against all am an and any are as at be because been before
    being below between both but by can could d did do does doing down during each few for
    from further had has have having he her here hers herself him himself his how i if in
    into is it its itself just ll m me more most my myself no nor not now o of off on once
    only or other our ours ourselves out over own please re s same she should so some such t
    than that the their theirs them themselves then there these they this those through to
    too under until up ve very was we were what when where which while who whom why will
    with would y you your yours yourself yourselves""".split()
)

WORDS_TABLE = "words"
TRIGRAMS_TABLE = "trigrams"
TOKENIZERS = {
    # With the marks: a vowel sign of Hindi or Thai is a part of its word.
    "keyword": "porter unicode61 remove_diacritics 2 categories 'L* N* Co Mn Mc'",
    "fuzzy": "trigram remove_diacritics 1",
}
# Changes when `search_form` gives another text.
SEARCH_FORM = "form 2"
# What each index kind's digest covers besides the content.
INDEX_SETTINGS = {
    **{kind: f"{tokenizer}; {SEARCH_FORM}" for kind, tokenizer in TOKENIZERS.items()},
    "key": "exact id",
}
_TABLES = {"keyword": WORDS_TABLE, "fuzzy": TRIGRAMS_TABLE}

Where = Sequence[tuple[str, Any]]
Hit = tuple[str, float]


def _plain_letters(word: re.Match[str]) -> str:
    text = word[0]
    if unicodedata.is_normalized("NFKC", text):
        return text
    # "\u00bd" and "\u00b2" stay: "2\u00bd" would become "21/2".
    return "".join(
        c if unicodedata.category(c) == "No" else unicodedata.normalize("NFKC", c) for c in text
    )


def search_form(text: str | None) -> str | None:
    """*text* as an index holds it and a query is read: one spelling of each letter.

    Unicode writes one letter in several ways: composed or as a letter and its marks (Korean,
    Japanese, Greek, ...), in full or half width, as a ligature.
    """
    if text is None or text.isascii():
        return text
    composed = unicodedata.normalize("NFC", _LETTERS.sub(_plain_letters, _DRAWINGS.sub("", text)))
    return _LOOSE_ACCENTS.sub("", composed)


def _in_a_word(char: str) -> bool:
    return char.isalnum() or char == "_" or unicodedata.category(char) in ("Mn", "Mc")


def _words(text: str) -> list[str]:
    """The lowercase word tokens of *text* that hold a letter or a digit (not ``___``)."""
    lowered = _LOOSE_ACCENTS.sub("", (search_form(text) or "").lower())
    runs = ("".join(run) for word, run in itertools.groupby(lowered, _in_a_word) if word)
    return [w for w in runs if any(ch.isalnum() for ch in w)]


def terms(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """The lowercase word tokens of *text*, each once, in order."""
    words = [w for w in _words(text) if keep_stopwords or w not in STOPWORDS]
    return list(dict.fromkeys(words))


def _quoted(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def keyword_query(text: str) -> str:
    return " OR ".join(_quoted(t) for t in terms(text)[:MAX_TERMS])


def all_words_query(text: str) -> str:
    return " AND ".join(_quoted(t) for t in terms(text)[:MAX_TERMS])


def phrase_query(text: str) -> str:
    words = _words(text)[:MAX_TERMS]
    return _quoted(" ".join(words)) if words else ""


def fuzzy_query(text: str) -> str:
    grams: list[str] = []
    for term in terms(text):
        grams.extend(term[i : i + 3] for i in range(len(term) - 2))
    unique = list(dict.fromkeys(grams))[:MAX_TRIGRAMS]
    return " OR ".join(_quoted(g) for g in unique)


def key_query(text: str) -> str:
    return text.strip()


def build_chunks_table(conn: sqlite3.Connection, chunks: Iterable[Chunk]) -> None:
    conn.execute(
        "CREATE TABLE chunks (rowid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, title TEXT, "
        "text TEXT, body TEXT, origin TEXT, hash TEXT, metadata TEXT)"
    )
    conn.executemany(
        "INSERT INTO chunks (id, title, text, body, origin, hash, metadata) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            (c.id, c.title, c.text, c.body, c.origin, c.hash, json.dumps(c.metadata, default=str))
            for c in chunks
        ),
    )


def _give(conn: sqlite3.Connection, name: str, function: Callable[[Any], Any]) -> None:
    """Let the SQL of *conn* call *function*.

    Once: SQLite refuses to replace a function while a statement of the connection is open, and
    some versions leave one open after an insert.
    """
    known = conn.execute("SELECT 1 FROM pragma_function_list WHERE name = ?", (name,))
    if not known.fetchall():
        conn.create_function(name, 1, function, deterministic=True)


def _build_fts(kind: str) -> Callable[[sqlite3.Connection], None]:
    def build(conn: sqlite3.Connection) -> None:
        table = _TABLES[kind]
        _give(conn, "search_form", search_form)
        # With no content of its own: it holds the search form of what `chunks` shows.
        conn.execute(
            f"CREATE VIRTUAL TABLE {table} USING fts5(title, body, content='', "
            f'tokenize="{TOKENIZERS[kind]}")'
        )
        conn.execute(
            # `table` is a constant of _TABLES, never user text.
            f"INSERT INTO {table}(rowid, title, body) "  # nosec B608
            "SELECT rowid, search_form(title), search_form(body) FROM chunks"
        )

    return build


def _composed(text: str | None) -> str | None:
    return text if text is None else unicodedata.normalize("NFC", text)


def _equals(conn: sqlite3.Connection, column: str, value: Any) -> tuple[str, Any]:
    """The SQL that compares *column* with *value* exactly, but for how its letters are written."""
    if not isinstance(value, str) or value.isascii():
        return f"{column} = CAST(? AS TEXT)", value
    _give(conn, "composed", _composed)
    return f"composed({column}) = ?", _composed(value)


def _past_sqlite(value: Any) -> bool:
    """Whether *value* is a whole number, or its digits, of more than SQLite's 64 bits."""
    if isinstance(value, str) and re.fullmatch(r"-?[1-9][0-9]{18,}", value):
        return not -(2**63) <= int(value[:21]) < 2**63
    return isinstance(value, int) and not -(2**63) <= value < 2**63


def _where_sql(conn: sqlite3.Connection, where: Where) -> tuple[str, list[Any]]:
    clauses = []
    params: list[Any] = []
    for key, value in where:
        # As text on both sides: a CSV value is a string, a JSON value may be a number.
        column = "CAST(json_extract(c.metadata, ?) AS TEXT)"
        if _past_sqlite(value):
            # json_extract rounds such a number; `->` gives the digits as they were written.
            column, value = "trim(c.metadata -> ?, '\"')", str(value)
        clause, value = _equals(conn, column, value)
        clauses.append(clause)
        params.extend(['$."' + key.replace('"', '\\"') + '"', value])
    return "".join(f" AND {clause}" for clause in clauses), params


def _fts_search(kind: str, compile_query: Callable[[str], str]) -> Callable[..., list[Hit]]:
    def search(conn: sqlite3.Connection, text: str, candidates: int, where: Where) -> list[Hit]:
        query = compile_query(text)
        if not query:
            return []
        table = _TABLES[kind]
        extra, params = _where_sql(conn, where)
        # `table` and TITLE_WEIGHT are constants; `extra` holds only ? placeholders.
        rows = conn.execute(
            f"SELECT c.id, bm25({table}, {TITLE_WEIGHT}, 1.0) AS rank FROM {table} "  # nosec B608
            f"JOIN chunks c ON c.rowid = {table}.rowid WHERE {table} MATCH ?{extra} "
            "ORDER BY rank, c.id LIMIT ?",
            [query, *params, candidates],
        ).fetchall()
        return [(row[0], -float(row[1])) for row in rows]

    return search


def _key_search(conn: sqlite3.Connection, text: str, candidates: int, where: Where) -> list[Hit]:
    key = key_query(text)
    if not key:
        return []
    extra, params = _where_sql(conn, where)
    same, key = _equals(conn, "c.id", key)
    # `same` and `extra` hold only ? placeholders.
    rows = conn.execute(
        f"SELECT c.id FROM chunks c WHERE {same}{extra} LIMIT ?",  # nosec B608
        [key, *params, candidates],
    ).fetchall()
    return [(row[0], 1.0) for row in rows]


@dataclass(frozen=True)
class Method:
    """A search method: the index it reads, how that index is built, and its search."""

    name: str
    index: str
    compile: Callable[[str], str]
    search: Callable[[sqlite3.Connection, str, int, Where], list[Hit]]

    def build(self, conn: sqlite3.Connection) -> None:
        INDEX_BUILDERS[self.index](conn)


def _chunks_only(conn: sqlite3.Connection) -> None:
    """The ``key`` index is the chunks table every index file holds."""


INDEX_BUILDERS: dict[str, Callable[[sqlite3.Connection], None]] = {
    **{kind: _build_fts(kind) for kind in TOKENIZERS},
    "key": _chunks_only,
}

# In the order a fused search adds them.
METHODS: dict[str, Method] = {
    "keyword": Method("keyword", "keyword", keyword_query, _fts_search("keyword", keyword_query)),
    "all_words": Method(
        "all_words", "keyword", all_words_query, _fts_search("keyword", all_words_query)
    ),
    "phrase": Method("phrase", "keyword", phrase_query, _fts_search("keyword", phrase_query)),
    "fuzzy": Method("fuzzy", "fuzzy", fuzzy_query, _fts_search("fuzzy", fuzzy_query)),
    "key": Method("key", "key", key_query, _key_search),
}
INDEX_FOR_METHOD = {name: method.index for name, method in METHODS.items()}


@functools.cache
def trigram_supported() -> bool:
    try:
        sqlite3.connect(":memory:").execute(
            f"CREATE VIRTUAL TABLE t USING fts5(x, tokenize='{TOKENIZERS['fuzzy']}')"
        )
    except sqlite3.OperationalError:
        return False
    return True
