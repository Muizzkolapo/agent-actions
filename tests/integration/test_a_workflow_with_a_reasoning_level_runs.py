"""``reasoning`` from the YAML to the requests of a run, and the runs that it never stops.

The project sets a bare ``off``, which YAML reads as false. A tool action inherits it, and so
does each LLM action that a sandbox run gives to the mock.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

WORKFLOW = "levels"
PAGES = [{"page_id": f"p{n}", "text": text} for n, text in enumerate(["calm sea", "high wind"])]

PROJECT = """\
default_agent_config:
  model_name: m
  reasoning: off
schema_path: schema
tool_path: [tools]
endpoints:
  lab: { url: "${LAB_URL}", auth: none }
"""
CONFIG = """\
name: levels
description: "Actions with a reasoning level"
version: "0.1.0"
defaults:
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: clean
    kind: tool
    impl: clean_page
    intent: "Clean a page"
    schema: {{ text: string }}
    context_scope: {{ observe: [source.text] }}
{actions}"""
TOOL = """\
from typing import Any

from agent_actions import udf_tool


@udf_tool()
def clean_page(data: dict[str, Any]) -> dict[str, Any]:
    return {"text": data["source"]["text"]}
"""


def _action(name: str, *lines: str) -> str:
    own = "".join(f"    {line}\n" for line in lines)
    return f"""\
  - name: {name}
    intent: "Label a page"
    dependencies: [clean]
    prompt: "Label {{{{ clean.text }}}}."
    schema: {{ label: string }}
    context_scope: {{ observe: [clean.text] }}
{own}"""


def _project(root: Path, *actions: str) -> Path:
    workflow = root / "agent_workflow" / WORKFLOW
    for folder in ("agent_config", "agent_io/staging"):
        (workflow / folder).mkdir(parents=True)
    for folder in ("schema", "prompt_store", "templates", "tools"):
        (root / folder).mkdir()
    (root / "agent_actions.yml").write_text(PROJECT)
    (root / "tools" / "clean.py").write_text(TOOL)
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(
        CONFIG.format(actions="".join(actions))
    )
    (workflow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(PAGES))
    return root


def _agac(root: Path, *args: str, url: str = "http://127.0.0.1:9/v1") -> tuple[int, str]:
    env = {"LAB_URL": url, "OPENAI_API_KEY": "sk-not-a-key"}
    result = run_agac(root, *args, "-w", WORKFLOW, env=env)
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def test_each_request_holds_the_level_of_its_action(tmp_path):
    lab = "model_vendor: lab"
    root = _project(
        tmp_path / "p",
        _action("inherits", lab, "model_name: model-of-inherits"),
        _action("own", lab, "model_name: model-of-own", "reasoning: max"),
        _action("drops", lab, "model_name: model-of-drops", "reasoning: null"),
        _action(
            "rated",
            lab,
            "model_name: 'model-of-{{ i }}'",
            'reasoning: "{{ i }}"',
            'versions: { param: i, range: ["off", low, high] }',
        ),
    )

    with FakeEndpoint() as server:
        code, output = _agac(root, "run", "--fresh", url=server.base_url)

    assert code == 0, output
    efforts: dict[str, set] = {}
    for request in server.requests:
        body = request["body"]
        efforts.setdefault(body["model"], set()).add(body.get("reasoning_effort"))
    assert efforts == {
        "model-of-inherits": {"none"},
        "model-of-own": {"high"},
        "model-of-drops": {None},
        "model-of-off": {"none"},
        "model-of-low": {"low"},
        "model-of-high": {"high"},
    }


def test_a_level_the_model_cannot_do_stops_a_real_run_and_no_sandbox_run(tmp_path):
    openai = ("model_vendor: openai", "api_key: OPENAI_API_KEY")
    root = _project(tmp_path / "p", _action("label", *openai, "model_name: gpt-6-luna"))

    code, output = _agac(root, "inspect")
    assert code == 0, output

    code, output = _agac(root, "run", "--fresh", "--model", "label=gpt-5")
    assert code != 0
    assert "model 'gpt-5' takes no reasoning: off, only low, medium, high or max." in output

    code, output = _agac(root, "run", "--sandbox", "--fresh", "--model", "label=gpt-5")
    assert code == 0, output
