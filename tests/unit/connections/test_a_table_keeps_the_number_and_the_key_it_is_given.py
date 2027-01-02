"""A write is refused where the type of a column would keep another number, or a key that no
later write finds again."""

import pytest

from agent_actions.connections import WriteMode, open_connection
from agent_actions.connections.dbapi import _more_bits
from agent_actions.errors import ConfigurationError


@pytest.fixture(params=["sqlite", "duckdb"])
def connector(request, tmp_path):
    if request.param == "duckdb":
        pytest.importorskip("duckdb")
    (tmp_path / "agent_actions.yml").write_text(
        f"connections:\n  house: {{type: {request.param}, path: house.db}}\n"
    )
    with open_connection("house", tmp_path) as connector:
        yield connector


def _table(connector, columns: str) -> None:
    connector._open().cursor().execute(f"CREATE TABLE t ({columns})")


@pytest.mark.parametrize("value", [2**53 + 1, "007", "1e3", str(2**53 + 1)])
def test_a_column_of_fractions_refuses_what_it_would_change(connector, value):
    _table(connector, "id BIGINT, v DOUBLE PRECISION")
    connector.write("t", ["id", "v"], [(1, 2**53), (2, "1.50")], mode=WriteMode.MERGE, key=["id"])
    before = connector.read("SELECT * FROM t ORDER BY id")

    with pytest.raises(ConfigurationError, match="Column v of t .* row id=1 .* another value"):
        connector.write("t", ["id", "v"], [(1, value)], mode=WriteMode.MERGE, key=["id"])

    assert list(connector.read("SELECT * FROM t ORDER BY id")) == list(before)


def test_a_float_of_32_bits_keeps_fewer_whole_numbers():
    assert not _more_bits(2**24, 24) and not _more_bits(2**31, 24)
    assert _more_bits(2**24 + 1, 24) and not _more_bits(2**24 + 1, 53)


@pytest.mark.parametrize("rows", [[(7, "a")], [("a", "a"), ("7", "a")]])
@pytest.mark.parametrize("mode", [WriteMode.MERGE, WriteMode.APPEND])
def test_a_key_that_reads_back_as_another_text_is_refused(connector, mode, rows):
    """Its row was added again by each write: 7 is 7.0 there."""
    if len(rows) > 1 and connector.kind == "duckdb":
        rows = [("8", "a"), ("7", "a")]  # It takes no text for a number.
    _table(connector, "id DOUBLE PRECISION, v TEXT")

    with pytest.raises(ConfigurationError, match=r"does not keep the key \(id\) .* [78] reads"):
        connector.write("t", ["id", "v"], rows, mode=mode, key=["id"])

    assert list(connector.read("SELECT * FROM t")) == []


def test_a_key_of_whole_numbers_or_text_is_written_once(connector):
    _table(connector, "id BIGINT, name TEXT, v TEXT")
    for v in ("a", "b"):
        connector.write(
            "t", ["id", "name", "v"], [(7, "07", v)], mode=WriteMode.MERGE, key=["id", "name"]
        )

    assert [row["v"] for row in connector.read("SELECT v FROM t")] == ["b"]


@pytest.mark.parametrize(
    "kind",
    [
        "STRUCT(a INTEGER, b VARCHAR)",
        "MAP(VARCHAR, INTEGER)",
        "ENUM('sad', 'ok')",
        "DECIMAL(10, 2)[]",
        "DECIMAL(10, 2)[3]",
    ],
)
def test_a_type_with_a_comma_in_its_name_is_no_decimal(tmp_path, kind):
    pytest.importorskip("duckdb")
    (tmp_path / "agent_actions.yml").write_text(
        "connections:\n  house: {type: duckdb, path: house.db}\n"
    )
    with open_connection("house", tmp_path) as house:
        _table(house, f"id VARCHAR, m {kind}, n DECIMAL(10, 2)")
        house.write("t", ["id", "n"], [("a", 1.5)], mode=WriteMode.MERGE, key=["id"])

        assert [row["id"] for row in house.read("SELECT id FROM t")] == ["a"]


@pytest.mark.parametrize("columns", ["id INTEGER, v TEXT", "id NUMERIC, v TEXT"])
@pytest.mark.parametrize("key", ["id", "v"])
def test_a_text_of_a_number_past_64_bits_is_refused(tmp_path, columns, key):
    """SQLite keeps it as a fraction, so each merge added its row again."""
    (tmp_path / "agent_actions.yml").write_text(
        "connections:\n  house: {type: sqlite, path: house.db}\n"
    )
    largest = 2**63 - 1
    with open_connection("house", tmp_path) as connector:
        _table(connector, columns)
        connector.write("t", ["id", "v"], [(str(largest), "a")], mode=WriteMode.MERGE, key=[key])

        rows = [(7, "b"), (str(largest + 1), "c")]
        with pytest.raises(ConfigurationError, match="Column id of t holds whole numbers"):
            connector.write("t", ["id", "v"], rows, mode=WriteMode.MERGE, key=[key])

        assert [row["id"] for row in connector.read("SELECT * FROM t")] == [largest]
