"""An action's ``seed`` is sent to the model. ``context_scope.seed`` and the ``seed`` of
``sandbox.yml`` are other settings, and none of the three reaches another.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac
from tests._support.fake_endpoint import FakeEndpoint

WORKFLOW = "seeded"
TEXTS = ["calm sea", "high wind", "low tide", "grey sky", "warm rain", "cold dawn"]
PAGES = [{"page_id": f"p{n}", "text": text} for n, text in enumerate(TEXTS)]

PROJECT = """\
default_agent_config:
  model_name: m
{project_default}schema_path: schema
endpoints:
  lab: {{ url: "${{LAB_URL}}", auth: none }}
"""

CONFIG = """\
name: seeded
description: "Actions with a seed and with seed data"
version: "0.1.0"
defaults:
  model_vendor: lab
  run_mode: {run_mode}
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
{default}actions:
{actions}"""


def _action(name: str, *lines: str, prompt: str = "Label it.", scope: str = "") -> str:
    own = "".join(f"    {line}\n" for line in lines)
    return f"""\
  - name: {name}
    intent: "Label a page"
    model_name: model-of-{name}
    prompt: "{prompt}"
    schema: {{ label: string }}
    context_scope: {{ observe: [source.text]{scope} }}
{own}"""


FILE = ", seed: { rules: $file:rules.json }"
READS_THE_FILE = "Write in a {{ seed.rules.tone }} tone."
GUARD = "guard: { condition: 'seed.rules.tone == \"formal\"', on_false: filter }"


def _project(
    base: Path,
    actions: str,
    *,
    default: str = "",
    project_default: str = "",
    run_mode: str = "online",
    sandbox: str | None = None,
) -> Path:
    root = base / "project"
    workflow = root / "agent_workflow" / WORKFLOW
    for folder in ("agent_config", "seed_data", "agent_io/staging"):
        (workflow / folder).mkdir(parents=True)
    for folder in ("schema", "prompt_store", "templates"):
        (root / folder).mkdir()
    (root / "agent_actions.yml").write_text(PROJECT.format(project_default=project_default))
    (workflow / "agent_config" / f"{WORKFLOW}.yml").write_text(
        CONFIG.format(actions=actions, default=default, run_mode=run_mode)
    )
    (workflow / "seed_data" / "rules.json").write_text('{"tone": "formal"}')
    (workflow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(PAGES))
    if sandbox is not None:
        (root / "sandbox.yml").write_text(sandbox)
    return root


def _agac(root: Path, *args: str, url: str = "http://127.0.0.1:9/v1") -> tuple[int, str]:
    result = run_agac(root, *args, "-w", WORKFLOW, env={"LAB_URL": url, "ANTHROPIC_API_KEY": "k"})
    return result.returncode, " ".join((result.stdout + result.stderr).split())


def test_each_request_holds_the_seed_of_its_action_and_the_data_of_its_file(tmp_path):
    root = _project(
        tmp_path,
        _action("both", "seed: 7", GUARD, prompt=READS_THE_FILE, scope=FILE)
        + _action("only_file", GUARD, prompt=READS_THE_FILE, scope=FILE)
        + _action("only_seed", "seed: 0")
        + _action("rated", 'seed: "{{ 100 + i }}"', "versions: { param: i, range: [1, 3] }"),
    )

    with FakeEndpoint() as server:
        code, output = _agac(root, "run", "--fresh", url=server.base_url)

    assert code == 0, output
    seeds: dict[str, set] = {}
    for request in server.requests:
        body = request["body"]
        seeds.setdefault(body["model"], set()).add(body.get("seed"))
        reads_the_file = body["model"] in ("model-of-both", "model-of-only_file")
        assert ("Write in a formal tone." in json.dumps(body["messages"])) is reads_the_file
    assert seeds == {
        "model-of-both": {7},
        "model-of-only_file": {None},
        "model-of-only_seed": {0},
        "model-of-rated": {101, 102, 103},
    }


def test_a_seed_declares_no_seed_data(tmp_path):
    root = _project(tmp_path, _action("only_seed", "seed: 7", prompt=READS_THE_FILE))

    code, output = _agac(root, "inspect")

    assert code != 0
    assert "context_scope.seed" in output


def test_a_seed_on_a_claude_action_is_a_warning(tmp_path):
    claude = ("model_vendor: anthropic", "api_key: ANTHROPIC_API_KEY")
    root = _project(tmp_path, _action("label", "seed: 7", *claude))

    code, output = _agac(root, "inspect")

    assert code == 0, output
    assert "Action 'label': vendor 'anthropic' takes no seed, so it has no effect." in output


@pytest.mark.parametrize(
    "written",
    [
        {"actions": _action("label", "seed: { rules: $file:rules.json }")},
        {"actions": _action("label"), "default": "  seed: { rules: $file:rules.json }\n"},
        {"actions": _action("label"), "project_default": "  seed: { rules: $file:rules.json }\n"},
    ],
    ids=["action", "defaults", "default_agent_config"],
)
def test_seed_data_that_is_not_under_context_scope_is_refused(tmp_path, written):
    code, output = _agac(_project(tmp_path, **written), "inspect")

    assert code != 0
    assert "seed" in output
    assert "valid integer" in output


def _sandbox_run(base: Path, action: str, scenario_seed: int, run_mode: str) -> list[dict]:
    """The records a sandbox run with half of its calls refused stores."""
    scenario = f"seed: {scenario_seed}\ndefaults:\n  errors: {{rate: 0.5, kinds: [refusal]}}\n"
    root = _project(base, action, run_mode=run_mode, sandbox=scenario)
    code, output = _agac(root, "run", "--sandbox", "--fresh")
    if run_mode == "batch":
        assert code == 4, output
        code, output = _agac(root, "run", "--sandbox")
    assert code == 3, output
    shown = run_agac(root, "records", "-w", WORKFLOW, "-A", "label", "--sandbox")
    return [record["content"] for record in json.loads(shown.stdout)]


@pytest.mark.parametrize("run_mode", ["online", "batch"])
def test_the_seed_of_an_action_changes_nothing_in_a_sandbox_run(tmp_path, run_mode):
    plain, seeded = _action("label"), _action("label", "seed: 12")

    answers = _sandbox_run(tmp_path / "plain", plain, 11, run_mode)

    assert _sandbox_run(tmp_path / "seeded", seeded, 11, run_mode) == answers
    assert _sandbox_run(tmp_path / "other", plain, 12, run_mode) != answers
