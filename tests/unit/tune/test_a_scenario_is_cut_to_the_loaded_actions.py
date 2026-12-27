"""A tuning loads some actions, and its scenario names no other one."""

import yaml

from agent_actions.tune.evaluate import scoped_scenario


def test_the_batch_rules_name_only_the_loaded_actions(tmp_path):
    batch = {"drop_rate": 0.1, "fail": ["draft", "later"], "expire": {"draft": 0.5, "later": 0.5}}
    (tmp_path / "sandbox.yml").write_text(yaml.safe_dump({"batch": batch}))

    path = scoped_scenario(tmp_path, "w", frozenset({"draft"}), tmp_path / "cut")

    with open(path) as cut:
        kept = yaml.safe_load(cut)["batch"]
    assert kept == {"drop_rate": 0.1, "fail": ["draft"], "expire": {"draft": 0.5}}
