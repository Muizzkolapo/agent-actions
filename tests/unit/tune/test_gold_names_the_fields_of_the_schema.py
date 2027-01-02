"""The fields of an action come from its schema, whichever key names them there."""

import pytest

from agent_actions.tune.loop import _declared_fields, _gold_fields


@pytest.mark.parametrize(
    ("fields", "known"),
    [
        ([{"id": "word", "type": "string"}], {"word"}),
        ([{"name": "word", "type": "string"}, {"id": "n"}], {"word", "n"}),
        ([{"type": "string"}], None),
    ],
)
def test_a_field_is_known_by_its_id_or_its_name(fields, known):
    assert _declared_fields({"schema": {"fields": fields}}) == known


def test_a_schema_of_a_list_has_the_fields_of_the_stored_answers():
    """Gold for the field that holds the list was refused, and gold for a field of one item,
    which no answer has, was taken."""
    config = {
        "schema": {"name": "arr", "type": "array", "items": {"type": "object"}},
        "json_output_schema": {"type": "object", "properties": {"label": {}, "n": {}}},
    }
    answered = {"r1": {"content": {"a": {"arr": [{"label": "x", "n": 1}], "expect": {}}}}}

    assert _gold_fields(config, answered, "a") == {"arr"}
    assert _gold_fields({**config, "schema": {"fields": [{"id": "w"}]}}, answered, "a") == {"w"}
