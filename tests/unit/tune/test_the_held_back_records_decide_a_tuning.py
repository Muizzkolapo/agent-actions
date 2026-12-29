"""The tuning loop: the sample picks the best rewrite, the held-back records decide.

A rewrite that is the current prompt is never called better, and it costs no held-back
run. The loop stops at the target, after two rounds without gain, or when the tuner's
rewrite is refused.
"""

from pathlib import Path

import pytest

from agent_actions.tune import loop
from agent_actions.tune.evaluate import Evaluation, Workspace
from agent_actions.tune.loop import Prepared, TuneSettings, ancestors, resolved_rules, tune
from agent_actions.tune.proposal import BETTER, NOT_BETTER, UNCHANGED
from agent_actions.tune.sample import Selection
from agent_actions.tune.scoring import Score, score_records

ACTION = "classify"
CURRENT = "Label {{ source.message }}."


def _score(passed: int, total: int, ids) -> Score:
    rows = [
        {
            "source_guid": guid,
            "content": {ACTION: {"expect": {"outcomes": [{"id": "r", "passed": i < passed}]}}},
        }
        for i, guid in enumerate(ids)
    ]
    return score_records(rows, ACTION, ids, rule_count=1)


@pytest.fixture
def prepared(tmp_path):
    workspace = Workspace(
        project_root=tmp_path,
        workflow="wf",
        action=ACTION,
        source_store=tmp_path / "wf.db",
        source_status=tmp_path / ".agent_status.json",
        folder=tmp_path / "tune" / ACTION,
        keep=frozenset({ACTION}),
        rule_count=1,
    )
    selection = Selection(
        sample=("s1", "s2"), holdout=("h1", "h2"), keys={}, failing=2, answered=10
    )
    return Prepared(
        workspace=workspace,
        template=CURRENT,
        action_config={"model_name": "m"},
        selection=selection,
        hints={},
        output_fields=("label",),
        judge_rules=0,
        tuner_model=None,
        prompt_source=None,
    )


def _fake_evaluate(sample_scores, holdout_scores, runs, folders=None):
    """Score a template by its text: on the sample from *sample_scores*, held back likewise."""

    def evaluate(
        workspace,
        template,
        record_ids,
        label,
        *,
        repair=False,
        judge_votes=None,
        folder_name=None,
        fresh=True,
    ):
        runs.append((label, template, judge_votes))
        if folders is not None:
            folders.append((label, folder_name, fresh))
        table = holdout_scores if label.startswith("holdout") else sample_scores
        passed = table[template]
        return Evaluation(
            label, template, Path(label), _score(passed, 2, list(record_ids)), {"main": 2}, {}, 0
        )

    return evaluate


def _ask_with(*templates):
    replies = iter({"prompt": t, "changes": f"rewrite {i}"} for i, t in enumerate(templates))
    return lambda prompt: next(replies)


def test_no_better_round_keeps_the_current_prompt_without_a_held_back_run(prepared, monkeypatch):
    runs = []
    worse = CURRENT + " Be careful."
    monkeypatch.setattr(loop, "evaluate", _fake_evaluate({CURRENT: 1, worse: 0}, {}, runs))

    proposal = tune(
        prepared, TuneSettings(rounds=3), ask=_ask_with(worse, worse), say=lambda s: None
    )

    assert proposal["verdict"] == UNCHANGED
    assert proposal["tuned_prompt"] == CURRENT
    assert proposal["holdout_check"] is None
    assert proposal["stopped"] == "no_gain"
    assert [label for label, _, _ in runs] == ["round-0", "round-1", "round-2"]


def test_a_rewrite_better_held_back_is_better(prepared, monkeypatch):
    runs = []
    tuned = CURRENT + " The label is good or bad."
    monkeypatch.setattr(
        loop,
        "evaluate",
        _fake_evaluate({CURRENT: 0, tuned: 2}, {CURRENT: 1, tuned: 2}, runs),
    )

    proposal = tune(prepared, TuneSettings(rounds=3), ask=_ask_with(tuned), say=lambda s: None)

    assert proposal["verdict"] == BETTER
    assert proposal["tuned_prompt"] == tuned
    assert proposal["stopped"] == "target"
    assert proposal["best_round"] == 1
    assert proposal["holdout_check"]["tuned"]["score"] == 1.0
    assert ("holdout-current", CURRENT, 3) in runs and ("holdout-tuned", tuned, 3) in runs
    assert proposal["calls"] == {"main": 8, "tuner": 1, "total": 9}


def test_the_rounds_share_one_store_copy_and_the_held_back_runs_another(prepared, monkeypatch):
    folders = []
    tuned = CURRENT + " The label is good or bad."
    monkeypatch.setattr(
        loop,
        "evaluate",
        _fake_evaluate({CURRENT: 0, tuned: 2}, {CURRENT: 1, tuned: 2}, [], folders),
    )

    proposal = tune(prepared, TuneSettings(rounds=3), ask=_ask_with(tuned), say=lambda s: None)

    assert folders == [
        ("round-0", "sample", True),
        ("round-1", "sample", False),
        ("holdout-current", "holdout", True),
        ("holdout-tuned", "holdout", False),
    ]
    assert [(r["run"], r["label"]) for r in proposal["rounds"]] == [
        ("runs/sample", "round-0"),
        ("runs/sample", "round-1"),
    ]
    check = proposal["holdout_check"]
    assert (check["run"], check["a"], check["b"]) == (
        "runs/holdout",
        "holdout-current",
        "holdout-tuned",
    )


def test_a_rewrite_better_on_the_sample_only_is_not_better(prepared, monkeypatch):
    tuned = CURRENT + " Copy the sample's labels."
    monkeypatch.setattr(
        loop, "evaluate", _fake_evaluate({CURRENT: 0, tuned: 2}, {CURRENT: 2, tuned: 1}, [])
    )

    proposal = tune(prepared, TuneSettings(), ask=_ask_with(tuned), say=lambda s: None)

    assert proposal["verdict"] == NOT_BETTER


def test_a_refused_rewrite_ends_the_loop(prepared, monkeypatch):
    monkeypatch.setattr(loop, "evaluate", _fake_evaluate({CURRENT: 0}, {}, []))
    said = []

    proposal = tune(prepared, TuneSettings(), ask=lambda prompt: "no json", say=said.append)

    assert proposal["stopped"] == "refused"
    assert proposal["verdict"] == UNCHANGED
    assert proposal["calls"]["tuner"] == 2
    assert any("refused" in line for line in said)


def test_ancestors_are_what_the_action_reads_directly_or_through_others():
    configs = {
        "load": {"dependencies": []},
        "classify": {"dependencies": ["load"]},
        "reply": {"dependencies": ["classify"]},
        "other": {"dependencies": []},
    }
    assert ancestors("classify", configs) == {"classify", "load"}
    assert ancestors("reply", configs) == {"reply", "classify", "load"}


def test_ancestors_of_a_vote_are_every_version_and_their_base_name():
    configs = {
        "vote_1": {"dependencies": ["load"], "version_base_name": "vote"},
        "vote_2": {"dependencies": ["load"], "version_base_name": "vote"},
        "load": {"dependencies": []},
        "count": {"dependencies": ["vote"]},
    }
    assert ancestors("count", configs) == {"count", "vote", "vote_1", "vote_2", "load"}
    assert ancestors("vote_1", configs) == {"vote", "vote_1", "load"}


def test_the_rules_come_from_the_schema_when_expect_lists_none():
    judge = {
        "id": "polite",
        "type": "llm_judge",
        "params": {"rule": "Polite?"},
        "hint": "Be kind.",
    }
    schema = {
        "name": "reply",
        "fields": [{"id": "reply", "type": "string", "expectations": [judge]}],
    }

    rules = resolved_rules({"repair": "auto"}, {"schema": schema}, "reply")

    assert [(r["id"], r["type"], r["field"], r["hint"]) for r in rules] == [
        ("polite", "llm_judge", "reply", "Be kind.")
    ]


def test_an_unnamed_rule_carries_the_id_its_outcomes_are_recorded_under():
    rule = {"type": "not_null", "field": "label"}

    (resolved,) = resolved_rules({"expectations": [rule]}, {}, "classify")

    assert resolved["id"].startswith("not_null_")
