"""``compare:`` sets how ``agac traces --stats`` compares two runs, and runs nothing again."""

import pytest
from pydantic import ValidationError

from agent_actions.config.schema import CompareConfig
from agent_actions.output.response.expander_merge import merge_compare
from agent_actions.workflow import executor


def test_a_full_block_is_accepted():
    block = CompareConfig.model_validate(
        {
            "exclude": ["debug_notes"],
            "metrics": [{"name": "score", "direction": "higher_is_better", "margin": 0.5}],
            "margin": 0.03,
            "fail_on": "inferior",
            "alpha": 0.01,
            "min_pairs": 30,
            "correction": "holm",
        }
    )

    assert (block.metrics[0].margin, block.correction) == (0.5, "holm")


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ({"margins": 0.03}, "Extra inputs are not permitted"),
        ({"margin": 0}, "greater than 0"),
        ({"fail_on": "better"}, "'inferior' or 'worse'"),
        ({"correction": "bonferroni"}, "'benjamini-hochberg' or 'holm'"),
        ({"metrics": [{"name": "x"}, {"name": "x"}]}, "names field.x more than once"),
        ({"metrics": [{"name": "x"}, {"name": "field.x"}]}, "names field.x more than once"),
        ({"metrics": [{"name": "x", "test": "t"}]}, "Extra inputs are not permitted"),
    ],
)
def test_a_wrong_block_is_refused(block, message):
    with pytest.raises(ValidationError, match=message):
        CompareConfig.model_validate(block)


def test_an_actions_block_merges_over_the_workflows_and_its_metrics_by_name():
    workflow = {
        "margin": 0.03,
        "exclude": ["notes"],
        "metrics": [{"name": "score", "direction": "higher_is_better", "margin": 1.0}],
    }
    action = {"alpha": 0.01, "metrics": [{"name": "field.score", "margin": 0.5}, {"name": "tone"}]}

    merged = merge_compare(workflow, action)

    assert merged == {
        "margin": 0.03,
        "exclude": ["notes"],
        "alpha": 0.01,
        "metrics": [
            {"name": "field.score", "direction": "higher_is_better", "margin": 0.5},
            {"name": "field.tone"},
        ],
    }
    assert merge_compare(None, None) is None


def test_a_compare_edit_changes_no_hash_that_runs_an_action_again():
    action = {"prompt": "Score it.", "schema": "score", "kind": "llm", "model_name": "m"}
    edited = {**action, "compare": {"margin": 0.05, "metrics": [{"name": "score"}]}}

    assert executor._compute_action_config_hash(action) == executor._compute_action_config_hash(
        edited
    )
    for _key, _label, digest in executor._READS_STAMPS:
        if _key == "udf_source_hash":
            continue
        assert digest(action) == digest(edited), _key
