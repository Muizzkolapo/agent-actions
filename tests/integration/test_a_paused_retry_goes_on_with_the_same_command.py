"""`agac retry` that pauses for its batch goes on when the same command is given again."""

import json
from pathlib import Path

import pytest
import yaml

from tests._support.agac_cli import run_agac


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A batch action whose three records all fail in their first batch."""
    flow = tmp_path / "agent_workflow" / "facts"
    (flow / "agent_config").mkdir(parents=True)
    (flow / "agent_io" / "staging").mkdir(parents=True)
    rows = [{"text": f"page {n}"} for n in range(3)]
    (flow / "agent_io" / "staging" / "pages.json").write_text(json.dumps(rows))
    (tmp_path / "agent_actions.yml").write_text("default_agent_config: {}\nschema_path: schema\n")
    action = {
        "name": "extract",
        "intent": "x",
        "model_vendor": "openai",
        "model_name": "m",
        "run_mode": "batch",
        "prompt": "Read: {{ source.text }}",
        "schema": {"fact": "string"},
        "context_scope": {"observe": ["source.text"]},
    }
    whole = {"name": "facts", "description": "x", "version": "1.0.0", "actions": [action]}
    (flow / "agent_config" / "facts.yml").write_text(yaml.safe_dump(whole, sort_keys=False))
    return tmp_path


def _agac(root: Path, *args: str) -> tuple[int, str]:
    done = run_agac(root, args[0], "-w", "facts", "--sandbox", *args[1:])
    return done.returncode, " ".join((done.stdout + done.stderr).split())


def _answers(root: Path) -> int:
    done = run_agac(root, "records", "-w", "facts", "--sandbox", "--field", "content.extract.fact")
    return sum(value is not None for value in json.loads(done.stdout or "[]"))


def _failed_once(root: Path, polls: int = 0) -> None:
    (root / "sandbox.yml").write_text(
        "actions: {extract: {errors: {rate: 1, kinds: [server_error], heal_on_attempt: 2}}}\n"
        f"batch: {{polls_until_complete: {polls}}}\n"
    )
    code = 4
    while code == 4:
        code, said = _agac(root, "run")
    assert code in (1, 3), said
    assert _answers(root) == 0


@pytest.mark.parametrize("passes", [(), ("--all",)])
def test_the_second_retry_collects_the_batch_of_the_first(root, passes):
    _failed_once(root)
    code, said = _agac(root, "retry", *passes)
    assert code == 4, said
    assert "agac retry -w facts --sandbox" in said

    code, said = _agac(root, "retry", *passes)

    assert code == 0, said
    assert _answers(root) == 3


def test_a_retry_says_that_the_batch_is_still_out(root):
    _failed_once(root, polls=1)
    assert _agac(root, "retry")[0] == 4

    assert "would collect them" in _agac(root, "retry", "--dry-run")[1]
    code, said = _agac(root, "retry")
    assert (code, "Nothing to retry" in said) == (4, False), said
    assert _agac(root, "retry")[0] == 0
    assert _answers(root) == 3


def test_a_retry_that_pauses_beside_another_failure_names_agac_run(root):
    """Given again, the retry would start at the other failure and be refused."""
    config = root / "agent_workflow/facts/agent_config/facts.yml"
    whole = yaml.safe_load(config.read_text())
    whole["actions"].append({**whole["actions"][0], "name": "side", "run_mode": "online"})
    config.write_text(yaml.safe_dump(whole, sort_keys=False))
    error = "errors: {rate: 1, kinds: [server_error]"
    (root / "sandbox.yml").write_text(
        f"actions: {{extract: {{{error}, heal_on_attempt: 2}}}}, side: {{{error}}}}}}}\n"
    )
    code = 4
    while code == 4:
        code, said = _agac(root, "run")

    code, said = _agac(root, "retry", "--from", "extract")
    assert code == 4, said
    assert "Collect them with: agac run -w facts --sandbox" in said
    _agac(root, "run")
    assert _answers(root) == 3
