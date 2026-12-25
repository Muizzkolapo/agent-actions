"""With no `api_key` at any level, an action reads the usual variable of its own vendor.

A project fresh from `agac init` names no key. The loaded config of each action does,
because the online clients and the batch step read the name from there. An action that
sends to its own `base_url` gets no usual variable: the vendor's key would go to that
server.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from agent_actions.config.init import ProjectInitializer
from agent_actions.config.manager import ConfigManager
from agent_actions.errors import ConfigValidationError
from agent_actions.llm.batch.infrastructure.batch_client_resolver import BatchClientResolver
from agent_actions.llm.config.runtime_profiles import RUNTIME_PROFILES, RuntimeProfile
from agent_actions.llm.providers.client_base import BaseClient
from agent_actions.logging.errors import format_user_error
from tests._support.agac_cli import run_agac

WORKFLOW = "demo"
LOCAL = "http://localhost:11434/v1"
MODELS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-6-luna"}
USUAL = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "cohere": "COHERE_API_KEY",
    "ollama_cloud": "OLLAMA_API_KEY",
}
TWO_VENDORS = [{"model_vendor": "anthropic"}, {"model_vendor": "openai"}]


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch):
    for variable in [*USUAL.values(), "AA_SKIP_ENV_VALIDATION", "OPENAI_BASE_URL"]:
        monkeypatch.delenv(variable, raising=False)


def _fresh_project(base: Path, actions: list[dict], **defaults) -> Path:
    """A project from `agac init`; each action is named for its vendor."""
    ProjectInitializer("project", base_path=base).init_project()
    root = base / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    (workflow / "agent_config").mkdir(parents=True)
    (workflow / "agent_io" / "staging").mkdir(parents=True)
    (workflow / "agent_io" / "staging" / "in.json").write_text(json.dumps([{"text": "hello"}]))
    written = [
        {
            "name": f"ask_{action['model_vendor']}",
            "intent": "Answer",
            "prompt": "Answer {{ source.text }}",
            "schema": {"fields": [{"id": "answer", "type": "string", "required": True}]},
            "context_scope": {"observe": ["source.*"]},
            "model_name": MODELS.get(action["model_vendor"], "some-model"),
            **action,
        }
        for action in actions
    ]
    config = {
        "name": WORKFLOW,
        "description": "demo",
        "version": "1.0.0",
        "defaults": {"json_mode": True, "granularity": "Record", **defaults},
        "actions": written,
    }
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(yaml.safe_dump(config))
    return root


def _edit_project_defaults(root: Path, **values) -> None:
    path = root / "agent_actions.yml"
    project = yaml.safe_load(path.read_text())
    project["default_agent_config"].update(values)
    path.write_text(yaml.safe_dump(project))


def _loaded(root: Path) -> dict[str, dict]:
    config = root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    manager = ConfigManager(str(config), str(root / "agent_actions.yml"), project_root=root)
    manager.load_configs()
    manager.merge_agent_configs(manager.get_user_agents())
    return manager.get_all_agent_configs_as_dicts()


def _key_names(configs: dict[str, dict]) -> dict[str, str | None]:
    return {
        name: key.get_secret_value() if (key := config["api_key"]) else None
        for name, config in configs.items()
    }


def _refusal(root: Path) -> str:
    with pytest.raises(ConfigValidationError) as info:
        _loaded(root)
    return " ".join(format_user_error(info.value).split())


def _flat(result) -> str:
    return " ".join((result.stdout + result.stderr).split())


class TestAFreshProject:
    def test_agac_init_writes_no_api_key(self, tmp_path):
        root = _fresh_project(tmp_path, TWO_VENDORS)

        assert "api_key" not in (root / "agent_actions.yml").read_text()

    @pytest.mark.parametrize("run_mode", ["online", "batch"])
    def test_each_action_names_the_variable_of_its_own_vendor(self, tmp_path, run_mode):
        configs = _loaded(_fresh_project(tmp_path, TWO_VENDORS, run_mode=run_mode))

        assert {config["run_mode"] for config in configs.values()} == {run_mode}
        assert _key_names(configs) == {
            "ask_anthropic": "ANTHROPIC_API_KEY",
            "ask_openai": "OPENAI_API_KEY",
        }

    @pytest.mark.parametrize(("vendor", "variable"), USUAL.items())
    def test_every_vendor_that_takes_a_key_has_a_usual_variable(self, tmp_path, vendor, variable):
        configs = _loaded(_fresh_project(tmp_path, [{"model_vendor": vendor}]))

        assert _key_names(configs) == {f"ask_{vendor}": variable}

    @pytest.mark.parametrize("vendor", ["agac-provider", "ollama_local", "llamafile"])
    def test_a_vendor_that_takes_no_key_gets_none(self, tmp_path, vendor):
        configs = _loaded(_fresh_project(tmp_path, [{"model_vendor": vendor}]))

        assert _key_names(configs) == {f"ask_{vendor}": None}

    def test_a_project_file_with_no_defaults_block_is_no_different(self, tmp_path):
        root = _fresh_project(tmp_path, TWO_VENDORS)
        (root / "agent_actions.yml").write_text("schema_path: schema\n")

        assert _key_names(_loaded(root))["ask_anthropic"] == "ANTHROPIC_API_KEY"

    def test_the_online_client_and_the_batch_step_find_the_key(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-key")
        config = _loaded(_fresh_project(tmp_path, TWO_VENDORS, run_mode="batch"))["ask_anthropic"]
        client = MagicMock()
        client.validate_config.return_value = (True, None)

        with patch(
            "agent_actions.llm.batch.infrastructure.batch_client_resolver."
            "BatchClientFactory.create_client",
            return_value=client,
        ) as create:
            BatchClientResolver().get_for_config(config)

        assert create.call_args.args[1]["api_key"] == "claude-key"
        assert BaseClient.get_api_key(config) == "claude-key"

    def test_agac_inspect_passes(self, tmp_path):
        result = run_agac(_fresh_project(tmp_path, TWO_VENDORS), "inspect", "-w", WORKFLOW)

        assert result.returncode == 0, _flat(result)

    def test_agac_run_names_the_unset_variable_the_action_and_the_vendor(self, tmp_path):
        result = run_agac(_fresh_project(tmp_path, TWO_VENDORS), "run", "-w", WORKFLOW)

        assert result.returncode == 1, _flat(result)
        for vendor in ("anthropic", "openai"):
            assert (
                f"API key environment variable '{USUAL[vendor]}' is not set "
                f"(required by action 'ask_{vendor}', vendor '{vendor}')"
            ) in _flat(result)


class TestAnApiKeyThatIsWritten:
    def test_the_key_of_the_action_stays(self, tmp_path):
        written = [
            {"model_vendor": "anthropic", "api_key": "TEAM_KEY"},
            {"model_vendor": "openai"},
        ]

        assert _key_names(_loaded(_fresh_project(tmp_path, written))) == {
            "ask_anthropic": "TEAM_KEY",
            "ask_openai": "OPENAI_API_KEY",
        }

    def test_the_key_of_the_workflow_defaults_reaches_every_vendor(self, tmp_path):
        configs = _loaded(_fresh_project(tmp_path, TWO_VENDORS, api_key="TEAM_KEY"))

        assert set(_key_names(configs).values()) == {"TEAM_KEY"}

    def test_the_key_of_the_project_file_reaches_every_vendor(self, tmp_path):
        root = _fresh_project(tmp_path, TWO_VENDORS)
        _edit_project_defaults(root, api_key="OPENAI_API_KEY")

        assert set(_key_names(_loaded(root)).values()) == {"OPENAI_API_KEY"}

    def test_a_null_on_the_action_sets_an_inherited_key_aside(self, tmp_path):
        action = {"model_vendor": "anthropic", "api_key": None}
        configs = _loaded(_fresh_project(tmp_path, [action], api_key="OPENAI_API_KEY"))

        assert _key_names(configs) == {"ask_anthropic": "ANTHROPIC_API_KEY"}


class _Server(ThreadingHTTPServer):
    requests: list[str]


@pytest.fixture
def server() -> Iterator[_Server]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.server.requests.append(self.path)  # type: ignore[attr-defined]
            self.send_error(500)

        def do_POST(self) -> None:
            self.do_GET()

        def log_message(self, *args: object) -> None:
            pass

    stub = _Server(("127.0.0.1", 0), Handler)
    stub.requests = []
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    try:
        yield stub
    finally:
        stub.shutdown()
        stub.server_close()


class TestAnActionThatSendsToItsOwnServer:
    @pytest.mark.parametrize("vendor", ["openai", "ollama_cloud"])
    @pytest.mark.parametrize("level", ["action", "workflow", "project"])
    def test_it_is_refused_and_told_to_write_the_key_of_that_server(self, tmp_path, vendor, level):
        url = "http://team:the-password@gateway.invalid/v1"
        action = {"model_vendor": vendor}
        own = {**action, "base_url": url} if level == "action" else action
        root = _fresh_project(
            tmp_path, [own], **({"base_url": url} if level == "workflow" else {})
        )
        if level == "project":
            _edit_project_defaults(root, base_url=url)

        text = _refusal(root)

        assert f"Action 'ask_{vendor}': vendor '{vendor}' sends its requests to" in text
        assert "the-password" not in text
        assert f"Write api_key on action 'ask_{vendor}'" in text
        assert USUAL[vendor] not in text
        assert "agent_actions.yml" not in text

    def test_a_missing_model_name_does_not_bring_the_vendors_variable_back(self, tmp_path):
        action = {"model_vendor": "openai", "base_url": LOCAL, "model_name": None}

        text = _refusal(_fresh_project(tmp_path, [action]))

        assert "ask_openai" in text
        assert "OPENAI_API_KEY" not in text

    def test_its_server_gets_no_request(self, tmp_path, server):
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        root = _fresh_project(tmp_path, [{"model_vendor": "openai", "base_url": url}])

        result = run_agac(
            root, "run", "-w", WORKFLOW, "--verify-keys", env={"OPENAI_API_KEY": "team-key"}
        )

        assert result.returncode == 1, _flat(result)
        assert "Write api_key on action 'ask_openai'" in _flat(result)
        assert "OPENAI_API_KEY" not in _flat(result)
        assert "agent_actions.yml" not in _flat(result)
        assert server.requests == []

    def test_a_key_written_beside_the_base_url_loads(self, tmp_path):
        action = {"model_vendor": "openai", "base_url": LOCAL, "api_key": "LOCAL_KEY"}

        assert _key_names(_loaded(_fresh_project(tmp_path, [action]))) == {
            "ask_openai": "LOCAL_KEY"
        }

    def test_a_null_base_url_is_the_vendors_own_server(self, tmp_path):
        action = {"model_vendor": "openai", "base_url": None}

        configs = _loaded(_fresh_project(tmp_path, [action], base_url=LOCAL))

        assert _key_names(configs) == {"ask_openai": "OPENAI_API_KEY"}


class TestAVendorThatNeverSendsToABaseUrl:
    @pytest.mark.parametrize("vendor", ["anthropic", "gemini", "groq", "cohere"])
    def test_it_gets_its_usual_variable_beside_an_inherited_base_url(self, tmp_path, vendor):
        configs = _loaded(_fresh_project(tmp_path, [{"model_vendor": vendor}], base_url=LOCAL))

        assert _key_names(configs) == {f"ask_{vendor}": USUAL[vendor]}

    def test_agac_refuses_the_base_url_and_not_the_key(self, tmp_path):
        root = _fresh_project(tmp_path, [{"model_vendor": "anthropic"}], base_url=LOCAL)

        result = run_agac(root, "inspect", "-w", WORKFLOW, env={"ANTHROPIC_API_KEY": "set"})

        assert result.returncode == 1, _flat(result)
        assert (
            "Action 'ask_anthropic': vendor 'anthropic' does not send requests to base_url"
        ) in _flat(result)
        assert "api_key" not in _flat(result)


class TestAVendorWithNoUsualVariable:
    def test_one_that_needs_a_key_is_still_refused(self, tmp_path, monkeypatch):
        profile = RuntimeProfile(
            wire="openai_chat",
            default_base_url="http://localhost:9/v1",
            api_key_required=True,
            supports_batch=False,
            supports_tools=True,
            enforces_json_schema=True,
            enforces_json_object=False,
            verified_with="none",
        )
        monkeypatch.setitem(RUNTIME_PROFILES, "keyed-runtime", profile)

        text = _refusal(_fresh_project(tmp_path, [{"model_vendor": "keyed-runtime"}]))

        assert "is missing required configuration: 'api_key'" in text
        assert "- name: ask_keyed-runtime" in text
        assert "api_key: ${YOUR_PROVIDER_API_KEY}" in text
