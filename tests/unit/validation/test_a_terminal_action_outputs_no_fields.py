"""A terminal action stores no output of its own, so the schema the docs catalog and the
static checks see for it holds no field, whether the config names it a tool by `kind` or,
as the docs parser does, by `type`."""

from agent_actions.validation.static_analyzer.schema_extractor import SchemaExtractor


def test_a_terminal_action_has_no_output_field(tmp_path):
    extractor = SchemaExtractor(project_root=tmp_path, tool_schemas={})
    for config in (
        {"name": "export", "kind": "tool", "impl": "export", "terminal": True},
        {"name": "export", "type": "tool", "implementation": "export", "terminal": True},
    ):
        output = extractor.extract_schema({**config, "context_scope": {"observe": ["tag.t"]}})

        assert output.schema_fields == set()
        assert not output.is_schemaless
