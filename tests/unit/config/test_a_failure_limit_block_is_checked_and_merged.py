"""``failure_limit:`` is checked at load, merges over ``defaults:``, and runs nothing again."""

import pytest
from pydantic import ValidationError

from agent_actions.config.schema import ActionConfig, DefaultsConfig, FailureLimitConfig
from agent_actions.output.response.expander_merge import merge_failure_limit
from agent_actions.workflow import executor


def test_an_empty_block_takes_the_defaults():
    block = FailureLimitConfig.model_validate({})

    assert (block.max_share, block.min_records, block.count) == (0.2, 20, ["failed", "exhausted"])


def test_a_full_block_is_accepted_on_defaults_and_on_an_action():
    block = {"max_share": 0.1, "min_records": 5, "count": ["failed", "failed_checks"]}

    assert DefaultsConfig.model_validate({"failure_limit": block}).failure_limit is not None
    action = ActionConfig.model_validate({"name": "a", "intent": "i", "failure_limit": block})
    assert action.failure_limit is not None
    assert action.failure_limit.count == ["failed", "failed_checks"]


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ({"max_share": 1.5}, "less than or equal to 1"),
        ({"max_share": -0.1}, "greater than or equal to 0"),
        ({"max_share": True}, "valid number"),
        ({"min_records": 0}, "greater than or equal to 1"),
        ({"min_records": 2.5}, "valid integer"),
        ({"count": []}, "at least 1 item"),
        ({"count": ["filtered"]}, "'failed', 'exhausted', 'failed_checks' or 'passthrough'"),
        ({"count": "failed"}, "valid list"),
        ({"maxshare": 0.2}, "unknown failure_limit key 'maxshare' — did you mean 'max_share'"),
    ],
)
def test_a_wrong_block_is_refused(block, message):
    with pytest.raises(ValidationError, match=message):
        FailureLimitConfig.model_validate(block)


def test_an_actions_block_merges_over_the_workflows_key_by_key():
    workflow = {"max_share": 0.2, "min_records": 20}

    assert merge_failure_limit(workflow, {"max_share": 0.5}) == {
        "max_share": 0.5,
        "min_records": 20,
    }
    assert merge_failure_limit(workflow, None) == workflow
    assert merge_failure_limit(None, {}) == {}
    assert merge_failure_limit(None, None) is None


def test_a_failure_limit_edit_changes_no_hash_that_runs_an_action_again():
    action = {"prompt": "Score it.", "schema": "score", "kind": "llm", "model_name": "m"}
    edited = {**action, "failure_limit": {"max_share": 0.05}}

    assert executor._compute_action_config_hash(action) == executor._compute_action_config_hash(
        edited
    )
    for _key, _label, digest in executor._READS_STAMPS:
        if _key == "udf_source_hash":
            continue
        assert digest(action) == digest(edited), _key
