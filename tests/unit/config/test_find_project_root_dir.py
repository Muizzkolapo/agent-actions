"""Tests for finding the project root from a start folder."""

from agent_actions.config.path_config import find_project_root_dir

# -- find_project_root_dir ---------------------------------------------------


class TestFindProjectRootDir:
    def test_finds_yaml_variant(self, tmp_path):
        (tmp_path / "agent_actions.yaml").write_text("name: test")
        assert find_project_root_dir(start=tmp_path) == tmp_path

    def test_finds_hidden_variant(self, tmp_path):
        (tmp_path / ".agent_actions.yml").write_text("name: test")
        assert find_project_root_dir(start=tmp_path) == tmp_path

    def test_fallback_agent_actions_dir(self, tmp_path):
        (tmp_path / "agent_actions").mkdir()
        assert find_project_root_dir(start=tmp_path) == tmp_path

    def test_fallback_disabled(self, tmp_path):
        (tmp_path / "agent_actions").mkdir()
        assert find_project_root_dir(start=tmp_path, use_fallback_heuristics=False) is None

    def test_custom_marker_file(self, tmp_path):
        (tmp_path / "custom.yml").write_text("name: test")
        assert find_project_root_dir(start=tmp_path, marker_file="custom.yml") == tmp_path

    def test_uses_cwd_when_start_is_none(self, tmp_path, monkeypatch):
        (tmp_path / "agent_actions.yml").write_text("name: test")
        monkeypatch.chdir(tmp_path)
        assert find_project_root_dir() == tmp_path
