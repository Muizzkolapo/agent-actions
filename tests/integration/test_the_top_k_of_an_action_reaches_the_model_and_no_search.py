"""An action's ``top_k`` is sent to the model, and the ``top_k`` of a ``context_scope.retrieve``
entry limits what a search returns. Neither reaches the other.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

WORKFLOW = "sampled"
PAGES = [{"page_id": "p1", "text": "the sea"}]
FACTS = [{"id": f"f{n}", "text": f"fact {n} about the sea"} for n in range(9)]

PROJECT = """\
default_agent_config: { model_name: m }
schema_path: schema
endpoints:
  lab: { url: "${LAB_URL}", auth: none }
knowledge:
  facts:
    sources: [{ path: knowledge/facts.json, text: [text], id: id }]
"""

CONFIG = """\
name: sampled
description: "Actions with a top_k and with a search"
version: "0.1.0"
defaults:
  model_vendor: lab
  run_mode: online
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
{default}actions:
{actions}"""

KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY")


def _action(
    name: str, *lines: str, model: str = "", prompt: str = "Label it.", scope: str = ""
) -> str:
    own = "".join(f"    {line}\n" for line in lines)
    return f"""\
  - name: {name}
    intent: "Label a page"
    model_name: {model or name}
    prompt: "{prompt}"
    context_scope: {{ observe: [source.text]{scope} }}
{own}"""


def _schema(action: str) -> str:
    return f"{action}    schema: {{ label: string }}\n"


def _searching(name: str, entry: str, *lines: str) -> str:
    return _schema(
        _action(
            name,
            *lines,
            prompt="It holds {{ retrieve.near.matches | length }} facts.",
            scope=f", retrieve: {{ near: {{ from: facts, query: source.text{entry} }} }}",
        )
    )


def _project(base: Path, actions: str, default: str = "") -> Path:
    root = base / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    for folder in ("agent_config", "agent_io/staging"):
        (workflow / folder).mkdir(parents=True)
    for folder in ("schema", "prompt_store", "templates", "knowledge"):
        (root / folder).mkdir()
    (root / "agent_actions.yml").write_text(PROJECT)
    (root / "knowledge" / "facts.json").write_text(json.dumps(FACTS))
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(
        CONFIG.format(actions=actions, default=default)
    )
    (workflow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(PAGES))
    return root


def _agac(root: Path, *args: str, url: str = "http://127.0.0.1:9/v1") -> tuple[int, str]:
    env = {"LAB_URL": url, **dict.fromkeys(KEYS, "k")}
    result = run_agac(root, *args, "-w", WORKFLOW, env=env)
    return result.returncode, " ".join((result.stdout + result.stderr).split())


@pytest.mark.parametrize("inherited", [None, 40])
def test_a_request_holds_the_top_k_of_its_action_and_the_search_its_own(tmp_path, inherited):
    root = _project(
        tmp_path,
        _searching("both", ", top_k: 2", "top_k: 7")
        + _searching("only_search", ", top_k: 3")
        + _searching("only_model", "", "top_k: 1"),
        default=f"  top_k: {inherited}\n" if inherited else "",
    )

    with FakeEndpoint() as server:
        code, output = _agac(root, "run", "--fresh", url=server.base_url)

    assert code == 0, output
    sent = {}
    for request in server.requests:
        body = request["body"]
        (facts,) = [n for n in range(10) if f"It holds {n} facts." in json.dumps(body)]
        sent[body["model"]] = (body.get("top_k"), facts)
    assert sent == {
        "both": (7, 2),
        "only_search": (inherited, 3),
        "only_model": (1, 5),
    }


def test_a_server_behind_the_openai_client_gets_it_without_a_warning(tmp_path):
    with FakeEndpoint() as server:
        at_the_server = f"base_url: {server.base_url}"
        openai = ("model_vendor: openai", "api_key: OPENAI_API_KEY", at_the_server)
        llamafile = ("model_vendor: llamafile", at_the_server)
        theirs = "vendor_params: { extra_body: { top_k: 2, min_p: 0.1 } }"
        root = _project(
            tmp_path,
            _schema(_action("lab", "top_k: 40"))
            + _schema(_action("lab_unset"))
            + _schema(_action("lab_theirs", "top_k: 40", theirs))
            + _schema(_action("openai_json", "top_k: 40", *openai))
            + _action("openai_text", "top_k: 40", "json_mode: false", *openai)
            + _schema(_action("llamafile_json", "top_k: 40", *llamafile))
            + _action("llamafile_text", "top_k: 40", "json_mode: false", *llamafile),
        )
        code, output = _agac(root, "run", "--fresh", url=server.base_url)

    assert code == 0, output
    assert "takes no" not in output
    bodies = {request["body"]["model"]: request["body"] for request in server.requests}
    assert {name: body.get("top_k") for name, body in bodies.items()} == {
        "lab": 40,
        "lab_unset": None,
        "lab_theirs": 2,
        "openai_json": 40,
        "openai_text": 40,
        "llamafile_json": 40,
        "llamafile_text": 40,
    }
    assert bodies["lab_theirs"]["min_p"] == 0.1
    assert not [name for name, body in bodies.items() if "extra_body" in body]


def test_each_model_that_does_not_use_it_warns_once(tmp_path):
    models = {
        "openai": "gpt-6-luna",
        "groq": "openai/gpt-oss-20b",
        "gemini": "gemini-3.8-flash",
        "anthropic": "claude-opus-5-5",
    }
    actions = ""
    for vendor, model in models.items():
        own = (f"model_vendor: {vendor}", f"api_key: {vendor.upper()}_API_KEY")
        actions += _schema(_action(vendor, *own, model=model))

    code, output = _agac(_project(tmp_path, actions, default="  top_k: 40\n"), "inspect")

    assert code == 0, output
    for warning in (
        "Action 'openai': vendor 'openai' takes no top_k, so it has no effect.",
        "Action 'groq': vendor 'groq' takes no top_k, so it has no effect.",
        "Action 'gemini': model 'gemini-3.8-flash' takes no top_k: Gemini 3.6 and later ignore "
        "it.",
        "Action 'anthropic': model 'claude-opus-5-5' takes only the default top_k: Claude 4.7 "
        "and later refuse top_k: 40 on every record.",
    ):
        assert output.count(warning) == 1, output
    assert output.count("Hint: Write top_k: null on this action.") == 4


@pytest.mark.parametrize("value", ["0", "2.5", "{ near: 3 }"])
def test_a_value_that_is_no_whole_number_of_1_or_more_is_refused(tmp_path, value):
    root = _project(tmp_path, _schema(_action("label", f"top_k: {value}")))

    code, output = _agac(root, "inspect")

    assert code != 0
    assert "top_k" in output
    assert "integer" in output or "greater than or equal to 1" in output
