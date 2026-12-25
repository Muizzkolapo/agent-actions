"""`agac inspect action` shows each request setting with its value and where it comes from.

A wrong source is worse than none, so the source is compared with the block that holds the
value. The value of a header, of a key variable or of a pasted key is never shown.
"""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest
import yaml

from agent_actions.config import manager as config_manager
from agent_actions.config.manager import ConfigManager
from agent_actions.errors import ConfigValidationError
from tests._support.agac_cli import run_agac
from tests.unit.config.test_a_vendors_block_reaches_only_its_vendor import (
    CLAUDE,
    GATEWAY,
    LAB,
    LOCAL,
    OPENAI,
    TEAM,
    WORKFLOW,
    _edit_project_defaults,
    _flat,
    _include,
    _no_keys,  # noqa: F401
    _project,
    _workflow_file,
    _write_project,
)

WORKFLOW_DEFAULTS = f"defaults of workflow '{WORKFLOW}'"
KEYS_BEFORE = {
    "workflow",
    "action",
    "type",
    "kind",
    "model",
    "input_sources",
    "context_sources",
    "context_scope",
    "output_fields",
}


def _output(root: Path, action: str, *flags: str, sandbox: bool = False, env=None) -> str:
    group = ("--sandbox",) if sandbox else ()
    result = run_agac(
        root, "inspect", "-w", WORKFLOW, *group, "action", action, *flags, env=env or {}
    )
    assert result.returncode == 0, _flat(result)
    return result.stdout if flags else result.stdout + result.stderr


def _json(root: Path, action: str, **options) -> dict:
    return json.loads(_output(root, action, "--json", **options))


def _facts(root: Path, action: str, **options) -> dict[str, tuple]:
    settings = _json(root, action, **options)["settings"]
    return {name: (fact["value"], fact["source"]) for name, fact in settings.items()}


def _rows(root: Path, action: str, **options) -> dict[str, tuple[str, str]]:
    lines = _output(root, action, **options).splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("── Settings ")), None)
    if start is None:
        return {}
    rows = itertools.takewhile(str.strip, lines[start + 3 :])
    cells = [re.split(r" {2,}", line.strip()) for line in rows]
    return {name: (value, source) for name, value, source in cells}


def _include_edit(root: Path, instance: str, **keys) -> None:
    path = _workflow_file(root)
    config = yaml.safe_load(path.read_text())
    next(a for a in config["actions"] if a.get("as") == instance).update(keys)
    path.write_text(yaml.safe_dump(config))


class TestEachPlaceASettingComesFrom:
    @pytest.fixture
    def root(self, tmp_path) -> Path:
        root = _project(
            tmp_path,
            [{**OPENAI, "temperature": 0.2}, CLAUDE, {"model_vendor": "lab-vllm"}],
            {
                "openai": {
                    "api_key": "TEAM_OPENAI",
                    "base_url": GATEWAY,
                    "vendor_params": {"seed": 7},
                }
            },
            model_vendor="openai",
            max_tokens=500,
        )
        _write_project(root, endpoints={"lab-vllm": {**LAB["lab-vllm"], "auth": {"env": "LAB"}}})
        _edit_project_defaults(root, top_p=0.9)
        _include(root, {"model_name": "gpt-6-luna", "stop": ["END", "\n"]})
        return root

    def test_the_action_the_block_of_its_vendor_and_both_defaults(self, root):
        assert _facts(root, "ask_openai") == {
            "model_vendor": ("openai", "action"),
            "model_name": ("gpt-6-luna", "action"),
            "api_key": ("TEAM_OPENAI", "vendors.openai"),
            "base_url": (GATEWAY, "vendors.openai"),
            "temperature": (0.2, "action"),
            "max_tokens": (500, WORKFLOW_DEFAULTS),
            "top_p": (0.9, "default_agent_config"),
            "vendor_params.seed": (7, "vendors.openai"),
        }

    def test_the_text_has_the_same_facts(self, root):
        assert _rows(root, "ask_openai") == {
            "model_vendor": ("openai", "action"),
            "model_name": ("gpt-6-luna", "action"),
            "api_key": ("TEAM_OPENAI", "vendors.openai"),
            "base_url": (GATEWAY, "vendors.openai"),
            "temperature": ("0.2", "action"),
            "max_tokens": ("500", WORKFLOW_DEFAULTS),
            "top_p": ("0.9", "default_agent_config"),
            "vendor_params.seed": ("7", "vendors.openai"),
        }

    def test_the_usual_variable_of_the_vendor(self, root):
        usual = ("ANTHROPIC_API_KEY", "usual variable of 'anthropic'")

        assert _facts(root, "ask_anthropic")["api_key"] == usual
        assert _rows(root, "ask_anthropic")["api_key"] == usual

    def test_an_endpoint_gives_the_url_and_the_key(self, root):
        expected = {
            "api_key": ("LAB", "endpoints.lab-vllm"),
            "base_url": (LAB["lab-vllm"]["url"], "endpoints.lab-vllm"),
        }

        assert expected.items() <= _facts(root, "ask_lab-vllm").items()
        assert expected.items() <= _rows(root, "ask_lab-vllm").items()

    @pytest.mark.parametrize("version", ["1", "2"])
    def test_the_defaults_of_an_include_and_the_levels_around_them(self, root, version):
        facts = _facts(root, f"review_1__check_{version}")

        assert facts["model_name"] == ("gpt-6-luna", "defaults of include 'review_1'")
        assert facts["stop"] == (["END", "\n"], "defaults of include 'review_1'")
        assert facts["model_vendor"] == ("openai", WORKFLOW_DEFAULTS)
        assert facts["api_key"] == ("TEAM_OPENAI", "vendors.openai")
        assert facts["top_p"] == (0.9, "default_agent_config")

    def test_an_override_of_an_include_is_a_value_of_the_action(self, root):
        _include_edit(root, "review_1", override={"check": {"model_name": "gpt-6-sol"}})

        assert _facts(root, "review_1__check_1")["model_name"] == ("gpt-6-sol", "action")

    def test_the_text_shows_a_list_on_one_line(self, root):
        assert _rows(root, "review_1__check_1")["stop"] == (
            '["END", "\\n"]',
            "defaults of include 'review_1'",
        )

    def test_json_keeps_every_key_that_it_had(self, root):
        assert set(_json(root, "ask_openai")) == {*KEYS_BEFORE, "settings"}

    def test_the_block_is_named_as_the_project_file_writes_it(self, tmp_path):
        root = _project(tmp_path, [{"model_vendor": "gemini"}], {"google": {"api_key": "TEAM"}})

        facts = _facts(root, "ask_gemini")

        assert facts["api_key"] == ("TEAM", "vendors.google")
        assert facts["model_vendor"] == ("gemini", "action")


class TestTwoVendorsInOneWorkflow:
    def test_two_versions_of_one_action(self, tmp_path):
        vendor = "{% if i == 1 %}openai{% else %}anthropic{% endif %}"
        params = {"openai": {"seed": 7}, "anthropic": {"service_tier": "auto"}}
        root = _project(
            tmp_path,
            [{"name": "vote", "model_vendor": vendor, "versions": {"range": [1, 2]}}],
            {name: {**TEAM[name], "vendor_params": params[name]} for name in TEAM},
        )

        first, second = _facts(root, "vote_1"), _facts(root, "vote_2")

        assert first["model_vendor"] == ("openai", "action")
        assert first["api_key"] == ("TEAM_OPENAI", "vendors.openai")
        assert first["vendor_params.seed"] == (7, "vendors.openai")
        assert "vendor_params.service_tier" not in first
        assert second["model_vendor"] == ("anthropic", "action")
        assert second["api_key"] == ("TEAM_CLAUDE", "vendors.anthropic")
        assert second["vendor_params.service_tier"] == ("auto", "vendors.anthropic")
        assert "vendor_params.seed" not in second


class TestAKeyAndItsServer:
    def test_a_server_from_the_defaults_brings_the_key_beside_it(self, tmp_path):
        root = _project(
            tmp_path, [OPENAI], TEAM, model_vendor="openai", base_url=LOCAL, api_key="LOCAL_KEY"
        )

        facts = _facts(root, "ask_openai")

        assert facts["base_url"] == (LOCAL, WORKFLOW_DEFAULTS)
        assert facts["api_key"] == ("LOCAL_KEY", WORKFLOW_DEFAULTS)

    def test_a_server_from_an_include_brings_the_key_beside_it(self, tmp_path):
        root = _project(tmp_path, [OPENAI], TEAM, model_vendor="openai")
        _include(root, {"model_name": "m", "base_url": LOCAL, "api_key": "LOCAL_KEY"}, count=2)
        _include_edit(root, "review_2", defaults={"model_name": "m"})

        first, second = _facts(root, "review_1__check_1"), _facts(root, "review_2__check_1")

        assert first["base_url"] == (LOCAL, "defaults of include 'review_1'")
        assert first["api_key"] == ("LOCAL_KEY", "defaults of include 'review_1'")
        assert "base_url" not in second
        assert second["api_key"] == ("TEAM_OPENAI", "vendors.openai")

    def test_a_server_that_the_action_and_the_block_both_write(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "base_url": GATEWAY}],
            {"openai": {"api_key": "GATEWAY_KEY", "base_url": GATEWAY}},
        )

        facts = _facts(root, "ask_openai")

        assert facts["base_url"] == (GATEWAY, "action")
        assert facts["api_key"] == ("GATEWAY_KEY", "vendors.openai")

    def test_every_case_of_the_rule_names_the_block_that_holds_the_value(
        self, tmp_path, monkeypatch
    ):
        """Each block writes its own key, so the key in force tells which block gave it."""
        root = _project(tmp_path, [OPENAI])
        absent: dict = {}
        project_config: dict = {}
        monkeypatch.setattr(config_manager, "load_project_config", lambda _: project_config)
        manager = ConfigManager(str(_workflow_file(root)), "", project_root=root)
        manager.load_configs()
        action, defaults = manager.user_config["actions"][0], manager.user_config["defaults"]

        def cases(level: str, *servers) -> list[dict]:
            keys = [absent, {"api_key": None}, {"api_key": f"{level.upper()}_KEY"}]
            urls = [absent, *({"base_url": url} for url in servers)]
            return [{**url, **key} for url in urls for key in keys]

        blocks = {"api_key": "BLOCK_KEY"}
        own = f"http://{WORKFLOW}.example.com/v1"
        loaded = 0
        for vendors, on_action, in_workflow, in_project in itertools.product(
            [absent, {"openai": blocks}, {"openai": {**blocks, "base_url": GATEWAY}}],
            cases("action", None, GATEWAY, LOCAL),
            cases("workflow", None, GATEWAY, own),
            cases("project", GATEWAY),
        ):
            manager.user_config["actions"] = [{**action, **on_action}]
            manager.user_config["defaults"] = {**defaults, **in_workflow}
            project_config.clear()
            project_config.update(default_agent_config=in_project, vendors=vendors)
            try:
                (agent,) = manager.get_user_agents()
            except ConfigValidationError:
                continue
            loaded += 1
            written = {
                "action": on_action,
                "vendors.openai": vendors.get("openai", absent),
                WORKFLOW_DEFAULTS: in_workflow,
                "default_agent_config": in_project,
            }
            case = (written, sources := manager.setting_sources["ask_openai"])
            key = agent["api_key"]
            key = key if isinstance(key, str) else key.get_secret_value()
            if key == "OPENAI_API_KEY":
                assert sources["api_key"] == "usual variable of 'openai'", case
            else:
                assert written[sources["api_key"]]["api_key"] == key, case
            holders = [name for name, block in written.items() if "base_url" in block]
            assert sources.get("base_url") == next(iter(holders), None), case
            assert agent["base_url"] == written.get(sources.get("base_url"), {}).get("base_url")

        assert loaded > 900


class TestANullOnTheAction:
    def test_a_null_key_is_the_usual_variable(self, tmp_path):
        root = _project(tmp_path, [{**OPENAI, "api_key": None}], api_key="SHARED")

        assert _facts(root, "ask_openai")["api_key"] == (
            "OPENAI_API_KEY",
            "usual variable of 'openai'",
        )

    def test_a_null_server_or_setting_comes_from_the_action(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "base_url": None, "temperature": None}],
            {"openai": {"api_key": "GATEWAY_KEY", "base_url": GATEWAY}},
            api_key="INHERITED",
            temperature=0.5,
        )

        facts, rows = _facts(root, "ask_openai"), _rows(root, "ask_openai")

        assert facts["base_url"] == (None, "action")
        assert facts["temperature"] == (None, "action")
        assert facts["api_key"] == ("INHERITED", WORKFLOW_DEFAULTS)
        assert rows["base_url"] == ("null", "action")

    def test_null_vendor_params_still_inherit(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "vendor_params": None}],
            {"openai": {"vendor_params": {"seed": 2}}},
            vendor_params={"user": "workflow"},
        )

        facts = _facts(root, "ask_openai")

        assert facts["vendor_params.seed"] == (2, "vendors.openai")
        assert facts["vendor_params.user"] == ("workflow", WORKFLOW_DEFAULTS)
        assert "vendor_params" not in facts


class TestSeveralLevels:
    def test_each_key_of_vendor_params_has_its_own_source(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "vendor_params": {"seed": 1}}],
            {"openai": {"vendor_params": {"seed": 2, "user": "block"}}},
            vendor_params={"seed": 3, "user": "workflow", "store": False},
        )
        project = {"seed": 4, "user": "project", "store": True, "logprobs": True}
        _edit_project_defaults(root, vendor_params=project)

        facts = _facts(root, "ask_openai")

        assert {name: fact for name, fact in facts.items() if "." in name} == {
            "vendor_params.seed": (1, "action"),
            "vendor_params.user": ("block", "vendors.openai"),
            "vendor_params.store": (False, WORKFLOW_DEFAULTS),
            "vendor_params.logprobs": (True, "default_agent_config"),
        }

    def test_a_value_that_two_levels_write_comes_from_the_nearer_one(self, tmp_path):
        same = {"max_tokens": 512, "vendor_params": {"seed": 7}}
        root = _project(
            tmp_path,
            [{**OPENAI, "name": "own", **same, "api_key": "SAME"}, {**OPENAI, "name": "inherits"}],
            {"openai": {"api_key": "SAME", "vendor_params": {"seed": 7}}},
            api_key="SAME",
            **same,
        )
        _edit_project_defaults(root, **same)

        own, inherits = _facts(root, "own"), _facts(root, "inherits")

        for name in ("api_key", "max_tokens", "vendor_params.seed"):
            assert own[name][1] == "action", name
        assert inherits["api_key"] == ("SAME", "vendors.openai")
        assert inherits["max_tokens"] == (512, WORKFLOW_DEFAULTS)
        assert inherits["vendor_params.seed"] == (7, "vendors.openai")


class TestNoCredentialIsShown:
    def _both(self, root: Path, action: str, env=None) -> str:
        return _output(root, action, env=env) + _output(root, action, "--json", env=env)

    def test_the_value_of_a_key_variable_or_of_a_header(self, tmp_path):
        headers = {"Authorization": "Bearer secret-1", "Helicone-Auth": "secret-2", "Pin": 90210}
        root = _project(
            tmp_path,
            [{**OPENAI, "vendor_params": {"extra_headers": headers}}],
            {"openai": {"api_key": "TEAM_OPENAI"}},
            model_vendor="openai",
            base_url=LOCAL,
            api_key="${LOCAL_KEY}",
        )
        env = {"LOCAL_KEY": "secret-3", "TEAM_OPENAI": "secret-4"}

        facts, output = _facts(root, "ask_openai", env=env), self._both(root, "ask_openai", env)

        assert facts["api_key"] == ("LOCAL_KEY", WORKFLOW_DEFAULTS)
        assert facts["vendor_params.extra_headers"] == (
            {"Authorization": "(hidden)", "Helicone-Auth": "(hidden)", "Pin": "(hidden)"},
            "action",
        )
        assert "Helicone-Auth" in _rows(root, "ask_openai")["vendor_params.extra_headers"][0]
        assert "secret" not in output
        assert "90210" not in output

    @pytest.mark.parametrize("level", ["block", "workflow", "project"])
    def test_a_header_from_another_level(self, tmp_path, level):
        params = {"extra_headers": {"Cookie": "secret"}}
        root = _project(
            tmp_path,
            [OPENAI],
            {"openai": {"vendor_params": params}} if level == "block" else {},
            **({"vendor_params": params} if level == "workflow" else {}),
        )
        if level == "project":
            _edit_project_defaults(root, vendor_params=params)

        output = self._both(root, "ask_openai")

        assert "Cookie" in output
        assert "secret" not in output

    def test_a_credential_inside_another_request_parameter(self, tmp_path):
        server = {"url": "https://me:secret@mcp.example.com/sse?sig=secret", "headers": {"X": 1}}
        body = {"tools": [{**server, "authorization": {"value": "secret"}}], "password": "secret"}
        params = {
            "extra_query": {"code": "secret"},
            "extra_body": {**body, "top_k": 5, "thinking": {"budget_tokens": 2048}},
            "max_completion_tokens": 900,
        }
        root = _project(tmp_path, [{**OPENAI, "vendor_params": params}], {})

        facts = _facts(root, "ask_openai")

        assert "secret" not in self._both(root, "ask_openai")
        assert facts["vendor_params.extra_query"][0] == {"code": "(hidden)"}
        assert facts["vendor_params.max_completion_tokens"][0] == 900
        shown = facts["vendor_params.extra_body"][0]
        assert (shown["top_k"], shown["thinking"]) == (5, {"budget_tokens": 2048})
        assert shown["tools"][0]["headers"] == {"X": "(hidden)"}
        assert shown["tools"][0]["url"] == "https://(hidden)@mcp.example.com/sse?(hidden)"

    @pytest.mark.parametrize(
        "name", ["auth", "vertex_credentials", "bearer", "passwd", "db_pwd", "api_token", "SECRET"]
    )
    def test_a_name_that_tells_of_a_credential(self, tmp_path, name):
        params = {"extra_body": {name: "s3cret"}}
        root = _project(tmp_path, [{**OPENAI, "vendor_params": params}], {})

        assert "s3cret" not in self._both(root, "ask_openai")

    def test_a_text_with_the_form_of_a_key(self, tmp_path):
        params = {"extra_body": {"route": f"sk-ant-{'x' * 24}", "note": "no key"}}
        root = _project(tmp_path, [{**OPENAI, "vendor_params": params}], {})

        shown = _facts(root, "ask_openai")["vendor_params.extra_body"][0]

        assert shown == {"route": "sk-ant-***", "note": "no key"}

    def test_a_password_in_the_url_of_a_server(self, tmp_path):
        url = "https://me:secret@gateway.example.com/v1"
        root = _project(tmp_path, [{**OPENAI, "base_url": url, "api_key": "K"}], {})

        assert _facts(root, "ask_openai")["base_url"][0] == (
            "https://(hidden)@gateway.example.com/v1"
        )

    def test_a_key_pasted_in_place_of_a_name(self, tmp_path):
        for pasted in ("sk-proj-abc123", "gsk_abc123"):
            root = _project(tmp_path / pasted, [{**OPENAI, "api_key": pasted}], {})

            assert _facts(root, "ask_openai")["api_key"] == ("(hidden)", "action")
            assert _rows(root, "ask_openai")["api_key"] == ("(hidden)", "action")

    def test_a_name_in_small_letters_that_is_set_is_shown(self, tmp_path):
        root = _project(tmp_path, [{**OPENAI, "api_key": "my_key"}], {})

        facts = _facts(root, "ask_openai", env={"my_key": "secret"})

        assert facts["api_key"] == ("my_key", "action")

    def test_a_value_json_does_not_know_is_text(self, tmp_path):
        root = _project(tmp_path, [{**OPENAI, "vendor_params": {"user": "x"}}], {})
        path = _workflow_file(root)
        path.write_text(path.read_text().replace("user: x", "user: 2026-01-31"))

        assert _facts(root, "ask_openai")["vendor_params.user"][0] == "2026-01-31"


class TestASettingThatTheVendorDoesNotRead:
    @pytest.mark.parametrize(
        ("auth", "shown"),
        [("none", None), ({"command": ["print-token", "--password=secret"]}, "(a command)")],
    )
    def test_an_endpoint_action_that_inherits_a_key_and_a_server(self, tmp_path, auth, shown):
        root = _project(
            tmp_path, [{"model_vendor": "lab-vllm"}], {}, api_key="OPENAI_API_KEY", base_url=LOCAL
        )
        _edit_project_defaults(root, api_key="OPENAI_API_KEY")
        _write_project(
            root,
            endpoints={"lab-vllm": {**LAB["lab-vllm"], "auth": auth}},
            vendors={"lab-vllm": {"vendor_params": {"seed": 3}}},
        )

        facts, text = _facts(root, "ask_lab-vllm"), _output(root, "ask_lab-vllm")

        assert facts["api_key"] == (shown, "endpoints.lab-vllm")
        assert facts["base_url"] == (LAB["lab-vllm"]["url"], "endpoints.lab-vllm")
        assert facts["vendor_params.seed"] == (3, "vendors.lab-vllm")
        for hidden in ("OPENAI_API_KEY", LOCAL, "secret"):
            assert hidden not in text
            assert hidden not in json.dumps(facts)

    def test_an_endpoint_that_reads_its_url_from_a_variable(self, tmp_path):
        root = _project(tmp_path, [{"model_vendor": "lab-vllm"}], {})
        _write_project(root, endpoints={"lab-vllm": {"url": "${LAB_URL}", "auth": "none"}})

        facts = _facts(root, "ask_lab-vllm", env={"LAB_URL": "http://gpu-box:8000/v1"})

        assert facts["base_url"] == ("${LAB_URL}", "endpoints.lab-vllm")

    @pytest.mark.parametrize("vendor", ["ollama_local", "llamafile"])
    def test_a_vendor_that_takes_no_key(self, tmp_path, vendor):
        root = _project(
            tmp_path, [{"model_vendor": vendor}], {}, api_key="OPENAI_API_KEY", base_url=LOCAL
        )

        facts = _facts(root, f"ask_{vendor}")

        assert "api_key" not in facts
        assert facts["base_url"] == (LOCAL, WORKFLOW_DEFAULTS)

    def test_a_sandbox_run_sends_each_action_to_the_mock(self, tmp_path):
        root = _project(
            tmp_path,
            [{**OPENAI, "temperature": 0.2}, {"model_vendor": "lab-vllm"}],
            {"openai": {"api_key": "TEAM_OPENAI", "base_url": GATEWAY}},
        )
        _write_project(root, endpoints=LAB)

        facts = _facts(root, "ask_openai", sandbox=True)

        assert facts == {
            "model_vendor": ("agac-provider", "--sandbox"),
            "model_name": ("gpt-6-luna", "action"),
            "temperature": (0.2, "action"),
        }
        assert _rows(root, "ask_openai", sandbox=True)["model_vendor"] == (
            "agac-provider",
            "--sandbox",
        )
        assert "endpoints" not in _output(root, "ask_lab-vllm", sandbox=True)

    def test_a_tool_action_has_no_settings(self, tmp_path):
        root = _project(
            tmp_path,
            [{**CLAUDE, "kind": "tool", "impl": "shout", "prompt": None, "model_name": None}],
        )
        (root / "tools").mkdir(exist_ok=True)
        (root / "tools" / "shout.py").write_text(
            "from agent_actions import udf_tool\n\n\n@udf_tool()\n"
            "def shout(data, **kwargs):\n    return {'answer': 'x'}\n"
        )

        assert _json(root, "ask_anthropic")["settings"] == {}
        assert _rows(root, "ask_anthropic") == {}


def test_a_project_block_with_wrong_vendor_params_keeps_its_own_error(tmp_path):
    root = _project(tmp_path, [OPENAI])
    _edit_project_defaults(root, vendor_params=["seed"])

    result = run_agac(root, "inspect", "-w", WORKFLOW, "action", "ask_openai")

    assert result.returncode == 1
    assert "vendor_params Input should be a valid dictionary" in _flat(result)


def test_the_loaded_config_of_an_action_holds_no_source(tmp_path):
    root = _project(tmp_path, [OPENAI])
    manager = ConfigManager(str(_workflow_file(root)), "", project_root=root)
    manager.load_configs()

    (agent,) = manager.get_user_agents()

    assert manager.setting_sources["ask_openai"]["api_key"] == "vendors.openai"
    assert "vendors.openai" not in str(agent)


def test_a_long_value_keeps_the_other_sources_near_their_values(tmp_path):
    params = {"extra_body": {"safety": [{"category": "C", "threshold": "T"}] * 6}}
    root = _project(tmp_path, [{**OPENAI, "vendor_params": params}], {})

    (row,) = [line for line in _output(root, "ask_openai").splitlines() if "model_vendor " in line]

    assert row.endswith("  action")
    assert len(row) < 120
