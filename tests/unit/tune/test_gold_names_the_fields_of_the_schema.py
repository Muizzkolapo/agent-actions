"""The fields of an action come from its schema, whichever key names them there."""

import pytest

from agent_actions.tune.loop import _declared_fields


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
