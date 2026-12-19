"""What a tuning run changes in the workflow it loads.

It loads only the tuned action and what it reads, so nothing that reads the action runs
(a tool that writes a file, a costly reply). It scores first answers: repair off, run
online even for a batch action, and on the held-back records each judge votes more,
wherever its rules are declared.
"""

from agent_actions.tune import override
from agent_actions.tune.override import TuneOverride, tuning_run

AGENTS = [{"agent_type": "classify"}, {"agent_type": "reply"}, {"agent_type": "write"}]


def _configs():
    return {
        "classify": {
            "prompt": "old",
            "run_mode": "batch",
            "expect": {
                "repair": "auto",
                "max_iterations": 3,
                "judge_mode": "batch",
                "expectations": [
                    {"id": "known", "type": "accepted_values", "params": {"values": ["a"]}},
                    {"id": "judge", "type": "llm_judge", "params": {"rule": "r", "votes": 1}},
                    {"id": "judge5", "type": "llm_judge", "params": {"rule": "r", "votes": 5}},
                ],
            },
        },
        "reply": {"prompt": "reply"},
    }


def test_outside_a_tuning_run_nothing_changes():
    configs = _configs()
    assert override.keep_only(AGENTS) == AGENTS
    override.apply(configs)
    assert configs == _configs()


def test_a_tuning_run_loads_only_the_kept_actions():
    with tuning_run(TuneOverride("classify", "new", frozenset({"classify"}))):
        assert override.keep_only(AGENTS) == [{"agent_type": "classify"}]
    assert override.current() is None


def test_a_scoring_run_has_the_new_prompt_no_repair_and_runs_online():
    configs = _configs()
    with tuning_run(TuneOverride("classify", "new", frozenset({"classify"}))):
        override.apply(configs)

    action = configs["classify"]
    assert action["prompt"] == "new"
    assert action["run_mode"] == "online"
    assert action["expect"]["repair"] == "none"
    assert action["expect"]["structural"] == "retry"
    assert "judge_mode" not in action["expect"]
    assert configs["reply"] == {"prompt": "reply"}


def _held_back(rules, votes=3):
    return TuneOverride("classify", "new", frozenset({"classify"}), judge_votes=votes, rules=rules)


def test_a_held_back_run_raises_each_judges_votes_and_leaves_other_rules():
    configs = _configs()
    with tuning_run(_held_back(tuple(_configs()["classify"]["expect"]["expectations"]))):
        override.apply(configs)

    rules = {rule["id"]: rule for rule in configs["classify"]["expect"]["expectations"]}
    assert rules["judge"]["params"]["votes"] == 3
    assert rules["judge5"]["params"]["votes"] == 5
    assert "votes" not in rules["known"]["params"]


def test_a_held_back_run_writes_a_suites_judge_rules_inline_with_their_votes():
    configs = {"classify": {"prompt": "old", "expect": {"suite": "labels"}}}
    rules = ({"id": "judged", "type": "llm_judge", "field": "label", "params": {"rule": "r"}},)

    with tuning_run(_held_back(rules)):
        override.apply(configs)

    expect = configs["classify"]["expect"]
    assert "suite" not in expect
    assert expect["expectations"] == [{**rules[0], "params": {"rule": "r", "votes": 3}}]


def test_a_sample_run_keeps_where_the_rules_are_declared():
    configs = {"classify": {"prompt": "old", "expect": {"suite": "labels"}}}
    rules = ({"id": "judged", "type": "llm_judge", "field": "label", "params": {"rule": "r"}},)

    with tuning_run(_held_back(rules, votes=None)):
        override.apply(configs)

    assert configs["classify"]["expect"]["suite"] == "labels"
    assert "expectations" not in configs["classify"]["expect"]


def test_a_run_with_repair_keeps_the_actions_repair():
    configs = _configs()
    with tuning_run(TuneOverride("classify", "new", frozenset({"classify"}), repair=True)):
        override.apply(configs)

    assert configs["classify"]["expect"]["repair"] == "auto"
