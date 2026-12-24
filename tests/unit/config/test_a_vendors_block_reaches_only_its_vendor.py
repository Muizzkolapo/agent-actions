"""A setting under `vendors:` in agent_actions.yml reaches the actions of that vendor alone.

An action's own value wins, then `vendors:`, then anything inherited. The api_key of a vendor
goes only to the server that `vendors:` names for it, or to the vendor's own server.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from agent_actions.errors import ConfigurationError, ConfigValidationError
from agent_actions.llm.providers.client_base import BaseClient
from agent_actions.logging.errors import format_user_error
from agent_actions.workflow.executor import _edits_since, config_in_force
from tests._support.agac_cli import run_agac
from tests.unit.config.test_an_action_without_api_key_reads_its_vendors_usual_variable import (
    LOCAL,
    USUAL,
    WORKFLOW,
    _edit_project_defaults,
    _flat,
    _fresh_project,
    _key_names,
    _loaded,
)

CLAUDE = {"model_vendor": "anthropic"}
OPENAI = {"model_vendor": "openai"}
GATEWAY = "https://gateway.example.com/v1"
TEAM = {"anthropic": {"api_key": "TEAM_CLAUDE"}, "openai": {"api_key": "TEAM_OPENAI"}}
TEAM_KEYS = {"ask_anthropic": "TEAM_CLAUDE", "ask_openai": "TEAM_OPENAI"}
LAB = {"lab-vllm": {"url": "http://gpu-box:8000/v1", "auth": "none"}}
WARNING = "in agent_actions.yml win. "


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch):
    for variable in [*USUAL.values(), "AA_SKIP_ENV_VALIDATION", "OPENAI_BASE_URL"]:
        monkeypatch.delenv(variable, raising=False)


def _write_project(root: Path, **blocks) -> None:
    path = root / "agent_actions.yml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), **blocks}))


def _project(base: Path, actions: list[dict], vendors=None, **defaults) -> Path:
    root = _fresh_project(base, actions, **defaults)
    _write_project(root, vendors=TEAM if vendors is None else vendors)
    return root


def _workflow_file(root: Path) -> Path:
    return root / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"


def _include(root: Path, defaults: dict, count: int = 1) -> None:
    """Add *count* includes of a branch with one LLM action, each with its own *defaults*."""
    (root / "branches").mkdir(exist_ok=True)
    (root / "prompt_store").mkdir(exist_ok=True)
    (root / "prompt_store" / "review.md").write_text(
        "{prompt Check}\nCheck {{ source.text }}\n{end_prompt}\n"
    )
    branch = {
        "branch": "review",
        "description": "Review a text",
        "outputs": ["check"],
        "actions": [
            {
                "name": "check",
                "intent": "Check",
                "prompt": "$review.Check",
                "schema": {"fields": [{"id": "ok", "type": "string"}]},
                "versions": {"param": "voter", "range": [1, 2]},
                "context_scope": {"observe": ["source.*"]},
            }
        ],
    }
    (root / "branches" / "review.yml").write_text(yaml.safe_dump(branch))
    path = _workflow_file(root)
    config = yaml.safe_load(path.read_text())
    config["actions"] += [
        {"include": "review", "as": f"review_{i}", "defaults": defaults}
        for i in range(1, count + 1)
    ]
    path.write_text(yaml.safe_dump(config))


def _warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if WARNING in r.getMessage()]


def _settings(root: Path, key: str) -> dict:
    return {name: config.get(key) for name, config in _loaded(root).items()}


def _refusal(root: Path) -> str:
    with pytest.raises(ConfigValidationError) as info:
        _loaded(root)
    return " ".join(format_user_error(info.value).split())


class TestEachActionGetsTheKeyOfItsOwnVendor:
    def test_an_older_project_with_its_api_key_line_and_a_claude_workflow(self, tmp_path, caplog):
        root = _project(tmp_path, [CLAUDE, OPENAI], model_vendor="anthropic")
        _edit_project_defaults(root, api_key="OPENAI_API_KEY")

        assert _key_names(_loaded(root)) == TEAM_KEYS
        assert _warnings(caplog) == []

    def test_a_project_that_names_openai_and_a_workflow_that_names_claude(self, tmp_path, caplog):
        root = _project(tmp_path, [CLAUDE, OPENAI], model_vendor="anthropic")
        _edit_project_defaults(root, model_vendor="openai")

        assert _key_names(_loaded(root)) == TEAM_KEYS
        assert _warnings(caplog) == []

    def test_a_workflow_with_its_own_claude_key(self, tmp_path, caplog):
        root = _project(
            tmp_path, [CLAUDE, OPENAI], model_vendor="anthropic", api_key="WORKFLOW_CLAUDE"
        )

        assert _key_names(_loaded(root)) == TEAM_KEYS
        assert _warnings(caplog) == [
            "The defaults of workflow 'demo' write api_key for vendor 'anthropic', but "
            "other values under vendors.anthropic in agent_actions.yml win. Write a value on "
            "the action that needs it, or remove it from the defaults."
        ]

    def test_an_included_branch_with_its_own_defaults(self, tmp_path, caplog):
        root = _project(tmp_path, [CLAUDE, OPENAI], model_vendor="openai")
        _include(
            root,
            {"model_vendor": "anthropic", "model_name": "claude-haiku-5-5", "api_key": "MINE"},
            count=2,
        )

        keys = _key_names(_loaded(root))

        assert len(keys) == 6
        assert {name: keys.pop(name) for name in TEAM_KEYS} == TEAM_KEYS
        assert set(keys.values()) == {"TEAM_CLAUDE"}
        assert [text.split(" write ")[0] for text in _warnings(caplog)] == [
            "The defaults of include 'review_1'",
            "The defaults of include 'review_2'",
        ]

    def test_an_endpoint_beside_both_vendors(self, tmp_path, caplog):
        params = {"extra_body": {"top_k": 5}}
        root = _project(
            tmp_path,
            [CLAUDE, OPENAI, {"model_vendor": "lab-vllm"}],
            {**TEAM, "lab-vllm": {"vendor_params": params}},
        )
        _write_project(root, endpoints=LAB)

        assert _key_names(_loaded(root)) == {**TEAM_KEYS, "ask_lab-vllm": None}
        assert _settings(root, "vendor_params") == {
            "ask_anthropic": None,
            "ask_openai": None,
            "ask_lab-vllm": params,
        }
        assert _warnings(caplog) == []


class TestTheKeyThatWins:
    def test_the_key_of_the_action_wins(self, tmp_path):
        root = _project(tmp_path, [{**CLAUDE, "api_key": "MINE"}, OPENAI])

        assert _key_names(_loaded(root)) == {**TEAM_KEYS, "ask_anthropic": "MINE"}

    def test_a_null_on_the_action_is_the_usual_variable_and_not_the_key_of_the_block(
        self, tmp_path
    ):
        root = _project(tmp_path, [{**CLAUDE, "api_key": None}, OPENAI], api_key="SHARED")

        assert _key_names(_loaded(root)) == {**TEAM_KEYS, "ask_anthropic": "ANTHROPIC_API_KEY"}

    def test_a_vendor_the_block_leaves_out_keeps_the_inherited_key(self, tmp_path):
        root = _project(
            tmp_path, [CLAUDE, OPENAI], {"openai": TEAM["openai"]}, api_key="SHARED_KEY"
        )

        assert _key_names(_loaded(root)) == {**TEAM_KEYS, "ask_anthropic": "SHARED_KEY"}

    @pytest.mark.parametrize("written", ["TEAM_CLAUDE", "${TEAM_CLAUDE}"])
    def test_both_spellings_of_a_variable_name_it_and_are_one_value(
        self, tmp_path, monkeypatch, caplog, written
    ):
        monkeypatch.setenv("TEAM_CLAUDE", "claude-key")
        root = _project(
            tmp_path,
            [CLAUDE],
            {"anthropic": {"api_key": written}},
            model_vendor="anthropic",
            api_key="TEAM_CLAUDE",
        )

        assert BaseClient.get_api_key(_loaded(root)["ask_anthropic"]) == "claude-key"
        assert _warnings(caplog) == []

    @pytest.mark.parametrize("block", ["google", "gemini"])
    @pytest.mark.parametrize("action", ["google", "gemini"])
    def test_google_is_gemini_on_the_action_and_in_the_block(self, tmp_path, block, action):
        root = _project(tmp_path, [{"model_vendor": action}], {block: {"api_key": "TEAM_GOOGLE"}})

        assert _key_names(_loaded(root)) == {f"ask_{action}": "TEAM_GOOGLE"}

    def test_a_tool_action_that_inherits_the_vendor_gets_nothing(self, tmp_path):
        root = _project(
            tmp_path,
            [{**CLAUDE, "kind": "tool", "impl": "shout", "prompt": None}],
            {"anthropic": {"api_key": "TEAM_CLAUDE", "vendor_params": {"top_k": 5}}},
        )

        config = _loaded(root)["ask_anthropic"]

        assert config["api_key"] is None
        assert config.get("vendor_params") is None

    def test_a_later_project_without_the_block_gets_nothing_from_an_earlier_one(self, tmp_path):
        _loaded(_project(tmp_path / "a", [CLAUDE, OPENAI]))

        keys = _key_names(_loaded(_fresh_project(tmp_path / "b", [CLAUDE, OPENAI])))

        assert keys == {"ask_anthropic": "ANTHROPIC_API_KEY", "ask_openai": "OPENAI_API_KEY"}


class TestAKeyAndItsServerBelongTogether:
    @pytest.mark.parametrize("vendor", ["openai", "ollama_cloud"])
    @pytest.mark.parametrize("level", ["action", "workflow", "project"])
    def test_a_server_from_another_place_does_not_get_the_key_of_the_block(
        self, tmp_path, caplog, vendor, level
    ):
        server = {"base_url": LOCAL, "api_key": "LOCAL_KEY"}
        action = {"model_vendor": vendor, **(server if level == "action" else {})}
        root = _project(
            tmp_path,
            [action],
            {vendor: {"api_key": "TEAM_KEY"}},
            model_vendor=vendor,
            **(server if level == "workflow" else {}),
        )
        if level == "project":
            _edit_project_defaults(root, **server)

        assert _key_names(_loaded(root)) == {f"ask_{vendor}": "LOCAL_KEY"}
        assert _settings(root, "base_url") == {f"ask_{vendor}": LOCAL}
        assert _warnings(caplog) == []

    def test_with_no_key_for_that_server_the_action_is_refused(self, tmp_path):
        text = _refusal(_project(tmp_path, [{**OPENAI, "base_url": LOCAL}]))

        assert "Write api_key on action 'ask_openai'" in text
        assert "TEAM_OPENAI" not in text

    def test_a_null_base_url_brings_the_key_of_the_block_back(self, tmp_path):
        root = _project(
            tmp_path,
            [{**CLAUDE, "base_url": None}, OPENAI],
            model_vendor="openai",
            base_url=LOCAL,
            api_key="LOCAL_KEY",
        )

        assert _key_names(_loaded(root)) == {
            "ask_anthropic": "TEAM_CLAUDE",
            "ask_openai": "LOCAL_KEY",
        }
        assert _settings(root, "base_url") == {"ask_anthropic": None, "ask_openai": LOCAL}

    def test_the_server_of_the_block_gets_the_key_of_the_block(self, tmp_path, caplog):
        root = _project(
            tmp_path,
            [OPENAI, {**CLAUDE, "base_url": None}],
            {"openai": {"api_key": "GATEWAY_KEY", "base_url": GATEWAY}},
            model_vendor="openai",
            base_url=LOCAL,
            api_key="LOCAL_KEY",
        )

        configs = _loaded(root)

        assert configs["ask_openai"]["base_url"] == GATEWAY
        assert _key_names(configs)["ask_openai"] == "GATEWAY_KEY"
        assert "write base_url, api_key for vendor 'openai'" in _warnings(caplog)[0]

    @pytest.mark.parametrize("url", [LOCAL, None])
    def test_an_action_that_leaves_the_server_of_the_block_leaves_its_key(self, tmp_path, url):
        root = _project(
            tmp_path,
            [{**OPENAI, "base_url": url}],
            {"openai": {"api_key": "GATEWAY_KEY", "base_url": GATEWAY}},
            api_key="INHERITED",
        )

        assert _key_names(_loaded(root)) == {"ask_openai": "INHERITED"}
        assert _settings(root, "base_url") == {"ask_openai": url}

    @pytest.mark.parametrize("vendor", ["openai", "ollama_cloud"])
    def test_a_server_of_the_block_needs_its_key_beside_it(self, tmp_path, vendor):
        """An older project has an api_key line, whose key would go to that server."""
        root = _project(tmp_path, [{"model_vendor": vendor}], {vendor: {"base_url": GATEWAY}})
        _edit_project_defaults(root, api_key="OPENAI_API_KEY")

        assert f"vendors.{vendor}.base_url: write api_key beside it" in _refusal(root)

    def test_the_server_of_a_vendor_that_takes_no_key_needs_none(self, tmp_path):
        root = _project(
            tmp_path, [{"model_vendor": "ollama_local"}], {"ollama_local": {"base_url": LOCAL}}
        )

        assert _settings(root, "base_url") == {"ask_ollama_local": LOCAL}

    def test_a_null_key_on_the_action_is_refused_on_the_server_of_the_block(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "api_key": None}],
            {"openai": {"api_key": "GATEWAY_KEY", "base_url": GATEWAY}},
        )

        assert "Write api_key on action 'ask_openai'" in _refusal(root)


class TestVendorParams:
    def test_they_reach_only_their_vendor_and_the_defaults_reach_every_action(self, tmp_path):
        root = _project(
            tmp_path,
            [CLAUDE, OPENAI],
            {"openai": {"vendor_params": {"seed": 7}}},
            vendor_params={"extra_headers": {"X-Team": "a"}},
        )

        assert _settings(root, "vendor_params") == {
            "ask_anthropic": {"extra_headers": {"X-Team": "a"}},
            "ask_openai": {"extra_headers": {"X-Team": "a"}, "seed": 7},
        }

    def test_each_key_comes_from_the_action_then_the_block_then_the_defaults(
        self, tmp_path, caplog
    ):
        root = _project(
            tmp_path,
            [{**OPENAI, "vendor_params": {"seed": 1}}],
            {"openai": {"vendor_params": {"seed": 2, "user": "block"}}},
            model_vendor="openai",
            vendor_params={"seed": 3, "user": "workflow", "store": False},
        )
        project = {"seed": 4, "user": "project", "logprobs": True}
        _edit_project_defaults(root, vendor_params=project)

        assert _settings(root, "vendor_params") == {
            "ask_openai": {"seed": 1, "user": "block", "store": False, "logprobs": True}
        }
        assert "write vendor_params.seed, vendor_params.user for" in _warnings(caplog)[0]

    def test_a_null_on_the_action_still_inherits(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "vendor_params": None}],
            {"openai": {"vendor_params": {"seed": 2}}},
        )

        assert _settings(root, "vendor_params") == {"ask_openai": {"seed": 2}}

    def test_they_reach_an_action_whose_server_the_block_does_not_name(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "base_url": LOCAL, "api_key": "LOCAL_KEY"}],
            {"openai": {"api_key": "TEAM_OPENAI", "vendor_params": {"seed": 2}}},
        )

        assert _settings(root, "vendor_params") == {"ask_openai": {"seed": 2}}

    def test_a_wrong_key_inside_them_stops_preflight_for_each_action_of_the_vendor(self, tmp_path):
        actions = [{**OPENAI, "name": "one"}, {**OPENAI, "name": "two"}, CLAUDE]
        root = _project(tmp_path, actions, {"openai": {"vendor_params": {"sed": 7}}})

        result = run_agac(root, "inspect", "-w", WORKFLOW)

        assert result.returncode == 1, _flat(result)
        for name in ("one", "two"):
            assert f"Action '{name}': vendor_params for 'openai'" in _flat(result)
        assert "vendor_params for 'anthropic'" not in _flat(result)


class TestADefaultsBlockThatLoses:
    def test_a_block_that_inherits_its_vendor_from_the_project(self, tmp_path, caplog):
        root = _project(tmp_path, [CLAUDE, OPENAI], api_key="WORKFLOW_CLAUDE")
        _edit_project_defaults(root, model_vendor="anthropic")

        assert _key_names(_loaded(root)) == TEAM_KEYS
        assert len(_warnings(caplog)) == 1
        assert "workflow 'demo' write api_key for vendor 'anthropic'" in _warnings(caplog)[0]

    def test_an_include_that_inherits_its_vendor_from_the_workflow(self, tmp_path, caplog):
        root = _project(tmp_path, [CLAUDE], model_vendor="anthropic")
        _include(root, {"model_name": "claude-haiku-5-5", "api_key": "MINE"})

        assert set(_key_names(_loaded(root)).values()) == {"TEAM_CLAUDE"}
        assert len(_warnings(caplog)) == 1
        assert "include 'review_1' write api_key for vendor 'anthropic'" in _warnings(caplog)[0]

    def test_a_key_beside_an_inherited_server_stays_and_gives_no_warning(self, tmp_path, caplog):
        root = _project(tmp_path, [OPENAI], model_vendor="openai", api_key="LOCAL_KEY")
        _edit_project_defaults(root, base_url=LOCAL)

        assert _key_names(_loaded(root)) == {"ask_openai": "LOCAL_KEY"}
        assert _warnings(caplog) == []

    def test_a_block_of_a_vendor_with_no_settings_gives_no_warning(self, tmp_path, caplog):
        root = _project(tmp_path, [{"model_vendor": "groq"}], model_vendor="groq", api_key="MINE")

        assert _key_names(_loaded(root)) == {"ask_groq": "MINE"}
        assert _warnings(caplog) == []

    def test_the_warning_shows_no_value(self, tmp_path):
        vendors = {"anthropic": {"vendor_params": {"extra_headers": {"Cookie": "block-secret"}}}}
        root = _project(
            tmp_path,
            [CLAUDE],
            vendors,
            model_vendor="anthropic",
            vendor_params={"extra_headers": {"Cookie": "workflow-secret"}},
        )

        result = run_agac(root, "inspect", "-w", WORKFLOW)

        assert result.returncode == 0, _flat(result)
        assert _flat(result).count("write vendor_params.extra_headers for vendor") == 1
        assert "secret" not in _flat(result)


class TestAMistakeInTheBlock:
    @pytest.mark.parametrize(
        ("vendors", "expected"),
        [
            (["anthropic"], "vendors: must be a mapping of vendor name to its settings"),
            (
                {"antropic": {"api_key": "K"}},
                "vendors.antropic: unknown vendor 'antropic'. Did you mean 'anthropic'? "
                "Vendors: openai, anthropic, gemini, groq, cohere, ollama_local, ollama_cloud, "
                "llamafile, lab-vllm",
            ),
            ({"OpenAI": {}}, "unknown vendor 'OpenAI'. Did you mean 'openai'?"),
            ({"lab-vlm": {}}, "unknown vendor 'lab-vlm'. Did you mean 'lab-vllm'?"),
            ({1: {}}, "vendors.1: unknown vendor '1'"),
            ({"tool": {}}, "vendors.tool: 'tool' calls no model, so it takes no settings"),
            ({"hitl": {}}, "vendors.hitl: 'hitl' calls no model, so it takes no settings"),
            (
                {"agac-provider": {}},
                "vendors.agac-provider: 'agac-provider' calls no model, so it takes no settings",
            ),
            (
                {"google": {}, "gemini": {}},
                "vendors.google: 'gemini' and 'google' name one vendor; keep one of them",
            ),
            (
                {"anthropic": "TEAM_CLAUDE"},
                "vendors.anthropic: must be a mapping with api_key, base_url or vendor_params",
            ),
            (
                {"anthropic": {"api_kye": "K"}},
                "unknown vendors.anthropic key 'api_kye' — did you mean 'api_key'?; "
                "valid vendors.anthropic keys are api_key, base_url, vendor_params",
            ),
            ({"openai": {"model_name": "m"}}, "unknown vendors.openai key 'model_name'"),
            (
                {"openai": {"api_key": None}},
                "vendors.openai.api_key: name the environment variable that holds the key",
            ),
            ({"openai": {"api_key": ["K"]}}, "vendors.openai.api_key: name the environment"),
            ({"openai": {"base_url": ""}}, "vendors.openai.base_url: give the URL of a server"),
            (
                {"openai": {"base_url": "${GATEWAY_URL}"}},
                "vendors.openai.base_url: write the URL itself; agac reads no variable here",
            ),
            (
                {"openai": {"vendor_params": ["seed"]}},
                "vendors.openai.vendor_params: must be a mapping of request parameters",
            ),
            ({"openai": {"vendor_params": []}}, "vendors.openai.vendor_params: must be a"),
            (
                {"lab-vllm": {"api_key": "K"}},
                "vendors.lab-vllm.api_key: endpoint 'lab-vllm' takes its credential from "
                "endpoints.lab-vllm.auth",
            ),
            (
                {"lab-vllm": {"base_url": GATEWAY}},
                "vendors.lab-vllm.base_url: endpoint 'lab-vllm' takes its URL from "
                "endpoints.lab-vllm.url",
            ),
        ],
    )
    def test_it_is_refused_with_the_name_and_what_to_write(self, tmp_path, vendors, expected):
        root = _project(tmp_path, [CLAUDE], vendors)
        _write_project(root, endpoints=LAB)

        assert expected in _refusal(root)

    @pytest.mark.parametrize("vendor", ["anthropic", "google", "gemini", "groq", "cohere"])
    def test_a_base_url_the_vendor_never_sends_to_is_refused(self, tmp_path, vendor):
        root = _project(tmp_path, [CLAUDE], {vendor: {"base_url": GATEWAY}})

        assert (
            f"vendors.{vendor}.base_url: '{vendor}' does not send its requests to a base_url"
        ) in _refusal(root)

    @pytest.mark.parametrize("vendor", ["ollama_local", "llamafile"])
    def test_a_key_the_vendor_does_not_take_is_refused(self, tmp_path, vendor):
        root = _project(tmp_path, [CLAUDE], {vendor: {"api_key": "K"}})

        assert f"vendors.{vendor}.api_key: '{vendor}' takes no api_key" in _refusal(root)

    def test_a_pasted_key_is_not_shown(self, tmp_path):
        root = _project(tmp_path, [CLAUDE], {"openai": {"api_key": "sk-pasted", "base_ul": "x"}})

        assert "sk-pasted" not in _refusal(root)

    @pytest.mark.parametrize("place", ["workflow", "defaults", "default_agent_config"])
    def test_the_block_belongs_in_the_project_file_alone(self, tmp_path, place):
        root = _fresh_project(
            tmp_path, [CLAUDE], **({"vendors": TEAM} if place == "defaults" else {})
        )
        if place == "workflow":
            path = _workflow_file(root)
            path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "vendors": TEAM}))
        if place == "default_agent_config":
            _edit_project_defaults(root, vendors=TEAM)

        with pytest.raises(ConfigurationError) as info:
            _loaded(root)

        assert "key 'vendors'" in str(info.value) + str(info.value.context)


def test_every_command_that_loads_a_workflow_reads_the_block(tmp_path):
    root = _project(tmp_path, [CLAUDE], model_vendor="anthropic")
    (root / "sandbox_expected.yml").write_text("exit_code: 0\n")
    ran = run_agac(root, "run", "-w", WORKFLOW, "--sandbox")
    assert ran.returncode == 0, _flat(ran)
    _write_project(root, vendors={"antropic": {}})

    for command in (
        ("run", "--sandbox"),
        ("run",),
        ("inspect",),
        ("inspect", "action", "ask_anthropic"),
        ("retry", "--sandbox", "--from", "ask_anthropic"),
        ("tune", "--sandbox", "-A", "ask_anthropic"),
        ("sandbox", "check"),
        ("schema",),
    ):
        result = run_agac(root, *command, "-w", WORKFLOW)

        assert result.returncode != 0, command
        assert "unknown vendor 'antropic'" in _flat(result), (command, _flat(result))


class TestACompletedAction:
    def _edits(self, tmp_path: Path, before: dict, after: dict, action=CLAUDE) -> list[str]:
        (then,) = _loaded(_project(tmp_path / "before", [action], before)).values()
        (now,) = _loaded(_project(tmp_path / "after", [action], after)).values()
        return _edits_since(config_in_force(then), now)

    @pytest.mark.parametrize(
        "block",
        [
            {"anthropic": {"api_key": "TEAM_CLAUDE"}},
            {"openai": {"api_key": "K", "base_url": GATEWAY, "vendor_params": {"seed": 1}}},
            {"anthropic": None},
            {"anthropic": {}},
            {"anthropic": {"vendor_params": None}},
            {"anthropic": {"vendor_params": {}}},
        ],
    )
    def test_it_is_not_edited_by_what_does_not_change_its_answer(self, tmp_path, block):
        assert self._edits(tmp_path, {}, block) == []

    def test_it_is_edited_by_a_request_parameter_and_by_a_server(self, tmp_path):
        params = {"anthropic": {"vendor_params": {"top_k": 5}}}
        key = {"openai": {"api_key": "K"}}
        server = {"openai": {"api_key": "K", "base_url": GATEWAY}}

        assert self._edits(tmp_path / "a", {}, params) == ["generation settings"]
        assert self._edits(tmp_path / "b", key, server, OPENAI) == ["provider endpoint"]


class _Server(ThreadingHTTPServer):
    credentials: list[str | None]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


@pytest.fixture
def servers() -> Iterator[list[_Server]]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.server.credentials.append(self.headers["Authorization"])  # type: ignore[attr-defined]
            body = json.dumps({"error": {"message": "no such key", "type": "auth"}}).encode()
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    started = []
    for _ in range(2):
        stub = _Server(("127.0.0.1", 0), Handler)
        stub.credentials = []
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        started.append(stub)
    try:
        yield started
    finally:
        for stub in started:
            stub.shutdown()
            stub.server_close()


def test_a_run_sends_the_key_of_the_block_to_the_server_of_the_block_alone(tmp_path, servers):
    gateway, other = servers
    root = _project(
        tmp_path,
        [
            {**OPENAI, "name": "at_gateway"},
            {**OPENAI, "name": "at_other", "base_url": other.url, "api_key": "OTHER_KEY"},
        ],
        {"openai": {"api_key": "${GATEWAY_KEY}", "base_url": gateway.url}},
    )

    result = run_agac(
        root, "run", "-w", WORKFLOW, env={"GATEWAY_KEY": "gateway-key", "OTHER_KEY": "other-key"}
    )

    assert gateway.credentials and other.credentials, _flat(result)
    assert set(gateway.credentials) == {"Bearer gateway-key"}
    assert set(other.credentials) == {"Bearer other-key"}
