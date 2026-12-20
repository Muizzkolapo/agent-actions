"""``agac run --model ACTION=MODEL`` answers one run with another model, offline.

The sandbox template runs once to its end. Each test reruns some actions of a copy with
``--model``: the traces, the run label and the run history name the model each action
answered with, and the next plain run uses the config's model again.
"""

from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest

from tests._support.agac_cli import run_agac

WORKFLOW = "support_desk"
ENV = {"OPENAI_API_KEY": ""}
CONFIG_MODEL = "gemma4:e2b"
RUNS = Path("agent_workflow") / WORKFLOW / "agent_io" / "sandbox" / "artefact" / "runs.json"


@pytest.fixture(scope="module")
def finished(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("model_override")
    created = run_agac(root, "init", "starter", "--template", "sandbox", env=ENV)
    assert created.returncode == 0, created.stdout + created.stderr
    project = root / "starter"
    first = run_agac(project, "run", "-w", WORKFLOW, "--sandbox", "--wait", env=ENV)
    assert first.returncode == 0, first.stdout + first.stderr
    return project


@pytest.fixture
def project(finished: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "starter"
    shutil.copytree(finished, copy)
    return copy


def _agac(project: Path, *args: str) -> str:
    result = run_agac(project, *args, env=ENV)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _run(project: Path, *flags: str) -> str:
    return _agac(project, "run", "-w", WORKFLOW, "--sandbox", *flags)


def _models_of_run(project: Path, run: str) -> Counter:
    """(action, model_name) of each trace of *run*."""
    out = run_agac(
        project, "traces", "-w", WORKFLOW, "--sandbox", "--run", run, "--vendor",
        "agac-provider", "--json", env=ENV,
    )  # fmt: skip
    assert out.returncode == 0, out.stdout + out.stderr
    return Counter((trace["action_name"], trace["model_name"]) for trace in json.loads(out.stdout))


def _newest_run(project: Path) -> dict:
    return json.loads((project / RUNS).read_text(encoding="utf-8"))["executions"][0]


def test_the_named_action_answers_with_the_model_and_the_others_with_theirs(project):
    _run(project, "--rerun", "score", "--model", "score_2=model-b")

    # Each version of score and every action reading them answered again; only score_2
    # changed its model.
    models = _models_of_run(project, "model score_2=model-b")
    assert models == {
        ("score_1", CONFIG_MODEL): 12,
        ("score_2", "model-b"): 12,
        ("tag_reply", CONFIG_MODEL): 12,
    }
    newest = _newest_run(project)
    assert newest["label"] == "model score_2=model-b"
    assert {name: entry.get("model") for name, entry in newest["actions"].items()} == {
        "score_1": CONFIG_MODEL,
        "score_2": "model-b",
        "tag_reply": CONFIG_MODEL,
        **{
            name: None
            for name in newest["actions"]
            if name not in {"score_1", "score_2", "tag_reply"}
        },
    }

    compared = run_agac(
        project, "traces", "-w", WORKFLOW, "--sandbox", "-A", "score_2", "--diff",
        "previous", "model score_2=model-b", "--json", env=ENV,
    )  # fmt: skip
    assert compared.returncode == 0, compared.stdout + compared.stderr
    diff = json.loads(compared.stdout)
    assert diff["b"]["label"] == "model score_2=model-b"
    assert diff["summary"]["model_changed"] == 12
    assert diff["summary"]["models_a"] == [f"agac-provider {CONFIG_MODEL}"]
    assert diff["summary"]["models_b"] == ["agac-provider model-b"]


def test_a_star_sets_every_llm_action_an_exact_name_wins_and_a_label_stays(project):
    _run(
        project, "--rerun", "score", "--model", "*=model-all", "--model", "score_2=model-b",
        "--label", "ab-test",
    )  # fmt: skip

    assert _models_of_run(project, "ab-test") == {
        ("score_1", "model-all"): 12,
        ("score_2", "model-b"): 12,
        ("tag_reply", "model-all"): 12,
    }


def test_a_loop_name_sets_each_llm_action_of_its_iterations_and_one_iteration_wins(project):
    _run(
        project, "--rerun", "reply_round", "--model", "reply_round_iter2__draft_reply=model-two",
        "--model", "reply_round=model-loop", "--label", "loop",
    )  # fmt: skip

    models = _models_of_run(project, "loop")
    assert {action for action, _ in models} == {
        "reply_round_iter1__draft_reply",
        "reply_round_iter2__draft_reply",
        "tag_reply",
    }
    assert {model for action, model in models if action.endswith("iter1__draft_reply")} == {
        "model-loop"
    }
    assert {model for action, model in models if action.endswith("iter2__draft_reply")} == {
        "model-two"
    }
    assert {model for action, model in models if action == "tag_reply"} == {CONFIG_MODEL}


def test_the_next_plain_run_uses_the_config_model_and_names_the_stored_change(project):
    _run(project, "--rerun", "tag_reply", "--model", "tag_reply=model-b")

    plain = _run(project)

    # A plain run answers nothing again: the answers of model-b stand, and the run says
    # that the stored model differs from the config's. Its history lists each action as
    # kept from the earlier run, with no model.
    assert "tag_reply was edited since it completed (model)" in " ".join(plain.split())
    kept = _newest_run(project)["actions"]
    assert "tag_reply" in kept
    assert {entry["skip_reason"] for entry in kept.values()} == {"already completed"}
    assert {entry.get("model") for entry in kept.values()} == {None}
    _run(project, "--rerun", "tag_reply", "--label", "back")
    assert _models_of_run(project, "back") == {("tag_reply", CONFIG_MODEL): 12}
    again = _run(project)
    assert "edited since it completed" not in again


@pytest.mark.parametrize(
    ("flags", "says"),
    [
        (
            ("--model", "check_facts=model-b"),
            "--model: 'check_facts' names no LLM action of support_desk. LLM actions: "
            "ticket_facts, score_1, score_2, answer_card, reply_round_iter1__draft_reply, "
            "reply_round_iter2__draft_reply, tag_reply",
        ),
        (("--model", "nope=model-b"), "--model: 'nope' names no LLM action of support_desk."),
        (("--model", "tag_reply"), "'tag_reply' is not ACTION=MODEL"),
        (
            ("--model", "tag_reply=a", "--model", "tag_reply=b"),
            "'tag_reply' is given two models: a and b",
        ),
        (
            ("--rerun", "tag_reply", "--where", "true", "--model", "tag_reply=b"),
            "--model does not go with --where / --records",
        ),
    ],
)
def test_a_model_override_that_cannot_apply_is_refused_before_any_call(project, flags, says):
    result = run_agac(project, "run", "-w", WORKFLOW, "--sandbox", *flags, env=ENV)

    assert result.returncode != 0
    assert says in " ".join((result.stdout + result.stderr).split())
    assert _newest_run(project).get("label") is None


def test_a_batch_run_says_to_continue_with_its_model_and_its_batch_counts_under_it(
    tmp_path,
):
    created = run_agac(tmp_path, "init", "starter", "--template", "sandbox", env=ENV)
    assert created.returncode == 0, created.stdout + created.stderr
    project = tmp_path / "starter"
    config = project / "agent_workflow" / WORKFLOW / "agent_config" / f"{WORKFLOW}.yml"
    text = config.read_text(encoding="utf-8")
    assert "  run_mode: online\n" in text
    config.write_text(text.replace("  run_mode: online\n", "  run_mode: batch\n"))

    def run(*flags: str) -> str:
        result = run_agac(project, "run", "-w", WORKFLOW, "--sandbox", *flags, env=ENV)
        assert result.returncode == 4, result.stdout + result.stderr
        return " ".join((result.stdout + result.stderr).split())

    sent = run("--model", "*=model-b")
    assert (
        "Run again to check status and continue: "
        f"agac run -w {WORKFLOW} --sandbox --model '*=model-b'" in sent
    )
    assert "Warning: a batch is out under --model '*=model-b'." in sent

    # A plain run collects the batch under the config's model, yet the batch was sent to
    # model-b, and its calls are counted as model-b's.
    collected = run()
    assert re.search(rf"continue: agac run -w {WORKFLOW} --sandbox(?! --model)", collected)
    assert "Warning: a batch is out under" not in collected
    (main,) = _newest_run(project)["actions"]["ticket_facts"]["usage"]["by_kind"]
    assert (main["kind"], main["batch"], main["model"]) == ("main", True, "model-b")

    stopped = run("--model", "*=model-b", "--wait", "--wait-timeout", "0")
    assert (
        f"to check them and continue: agac run -w {WORKFLOW} --sandbox --model '*=model-b' "
        "--wait" in stopped
    )
    assert "Warning: a batch is out under --model '*=model-b'." in stopped
