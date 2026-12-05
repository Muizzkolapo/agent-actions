"""The schema of an action declares the kind of each field that ``--stats`` measures."""

from agent_actions.cli.trace_compare import schema_kinds


def test_each_schema_type_gives_its_kind_and_a_plain_string_is_left_to_its_values():
    schema = {
        "fields": [
            {"id": "urgent", "type": "boolean"},
            {"id": "score", "type": "integer"},
            {"id": "ratio", "type": ["number", "null"]},
            {"id": "severity", "type": "string", "enum": ["low", "high"]},
            {"id": "summary", "type": "string"},
            {"id": "tags", "type": "array"},
        ]
    }

    assert schema_kinds(schema) == {
        "urgent": "boolean",
        "score": "number",
        "ratio": "number",
        "severity": "label",
    }
    assert schema_kinds(None) == {}
