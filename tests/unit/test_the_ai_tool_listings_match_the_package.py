"""The Claude Code plugin and the MCP Registry entry describe the package as it is.

A release that bumps `pyproject.toml` but not these files would list an old
version, and a new skill without a plugin link would be missing from the plugin.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import yaml

from agent_actions.cli.skills import get_bundled_skills_path

_ROOT = Path(__file__).resolve().parents[2]
_PLUGIN = _ROOT / "plugins/agac"
_CLI_ENTRY = "agent_actions.cli.main:main"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _project() -> dict:
    return tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_each_listing_carries_the_package_version() -> None:
    version = _project()["version"]
    server = _json(_ROOT / "server.json")

    assert _json(_PLUGIN / ".claude-plugin" / "plugin.json")["version"] == version
    assert server["version"] == version
    assert [package["version"] for package in server["packages"]] == [version]


def test_the_release_replacements_cover_each_listing() -> None:
    config = yaml.safe_load((_ROOT / ".changie.yaml").read_text(encoding="utf-8"))
    paths = {replacement["path"] for replacement in config["replacements"]}

    assert {"server.json", "plugins/agac/.claude-plugin/plugin.json"} <= paths


def test_the_registry_entry_starts_agac_mcp_from_the_pypi_package() -> None:
    project = _project()
    server = _json(_ROOT / "server.json")
    (package,) = server["packages"]

    assert package["registryType"] == "pypi"
    assert package["identifier"] == project["name"]
    assert package["transport"] == {"type": "stdio"}
    assert package["packageArguments"][0] == {"type": "positional", "value": "mcp"}
    # `uvx <identifier>` runs the command named as the package.
    assert project["scripts"][project["name"]] == _CLI_ENTRY


def test_the_package_readme_proves_ownership_of_the_registry_name() -> None:
    name = _json(_ROOT / "server.json")["name"]
    readme = (_ROOT / _project()["readme"]).read_text(encoding="utf-8")

    assert re.search(rf"mcp-name: {re.escape(name)}(\s|-->)", readme)


def test_the_plugin_links_each_bundled_skill() -> None:
    bundled = get_bundled_skills_path().resolve()
    skills = sorted(d.name for d in bundled.iterdir() if (d / "SKILL.md").is_file())
    links = sorted((_PLUGIN / "skills").iterdir())

    assert [link.name for link in links] == skills
    for link in links:
        # A relative link inside the repository: Claude Code copies its target on install.
        assert link.is_symlink() and not Path(link.readlink()).is_absolute()
        assert link.resolve() == bundled / link.name


def test_the_plugin_server_runs_agac_mcp_in_the_session_project() -> None:
    servers = _json(_PLUGIN / ".mcp.json")["mcpServers"]
    ((name, server),) = servers.items()

    assert server == {"command": name, "args": ["mcp", "--project", "${CLAUDE_PROJECT_DIR}"]}
    assert _project()["scripts"][name] == _CLI_ENTRY


def test_the_marketplace_lists_the_plugin_under_its_own_name() -> None:
    marketplace = _json(_ROOT / ".claude-plugin" / "marketplace.json")
    plugin = _json(_PLUGIN / ".claude-plugin" / "plugin.json")
    (entry,) = marketplace["plugins"]

    assert entry["name"] == plugin["name"]
    assert (_ROOT / entry["source"]).resolve() == _PLUGIN.resolve()
