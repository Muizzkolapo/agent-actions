"""Tests for project_name field in agent_actions.yml."""

import yaml

from agent_actions.config.init import ProjectInitializer


class TestInitWritesProjectName:
    """ProjectInitializer.init_project() must write project_name to YAML."""

    def test_init_writes_project_name(self, tmp_path):
        initializer = ProjectInitializer(project_name="my_project", base_path=tmp_path)
        initializer.init_project()

        config_file = tmp_path / "my_project" / "agent_actions.yml"
        assert config_file.exists()

        with open(config_file, encoding="utf-8") as f:
            config = yaml.safe_load(f)

        assert config["project_name"] == "my_project"

    def test_init_preserves_default_agent_config(self, tmp_path):
        initializer = ProjectInitializer(project_name="test_proj", base_path=tmp_path)
        initializer.init_project()

        config_file = tmp_path / "test_proj" / "agent_actions.yml"
        with open(config_file, encoding="utf-8") as f:
            config = yaml.safe_load(f)

        assert "default_agent_config" in config
        assert config["default_agent_config"]["api_key"] == "OPENAI_API_KEY"
