"""The tuner: what it is shown, how its reply is read, and when its rewrite is refused."""

from pathlib import Path

import pytest

from agent_actions.tune.evaluate import Evaluation
from agent_actions.tune.scoring import score_records
from agent_actions.tune.tuner import (
    ATTEMPTS,
    failure_report,
    parse_reply,
    rewrite_by_rules,
    rewrite_with_model,
    rule_hints,
    tuner_config,
    tuner_prompt,
)

ACTION = "classify"
TEMPLATE = "Label the message.\nMessage: {{ source.message }}"
HINTS = {"known_label": "label is exactly one of: good, bad."}


def _evaluation(template=TEMPLATE, gold=None):
    rows = [
        {
            "source_guid": "g1",
            "content": {
                "source": {"id": "R-1"},
                ACTION: {
                    "label": "meh",
                    "expect": {
                        "outcomes": [
                            {
                                "id": "known_label",
                                "passed": False,
                                "detail": "'meh' is not allowed",
                            }
                        ]
                    },
                },
            },
        },
        {
            "source_guid": "g2",
            "content": {
                "source": {"id": "R-2"},
                ACTION: {
                    "label": "good",
                    "expect": {"outcomes": [{"id": "known_label", "passed": True}]},
                },
            },
        },
    ]
    score = score_records(rows, ACTION, ["g1", "g2"], rule_count=1, gold=gold)
    return Evaluation("round-0", template, Path("."), score, {}, {"g1": "Message: so-so"}, 0)


def test_the_report_shows_each_failed_record_with_input_answer_rule_and_hint():
    (block,) = failure_report(_evaluation(), HINTS, gold_fields=False)

    assert block.splitlines() == [
        "Record R-1",
        "  Input: Message: so-so",
        '  Answer: {"label": "meh"}',
        "  Failed known_label: 'meh' is not allowed (hint: label is exactly one of: good, bad.)",
    ]


def test_the_report_shows_the_expected_label_when_gold_is_given():
    evaluation = _evaluation(gold={"R-1": {"label": "bad"}})
    (block,) = failure_report(evaluation, HINTS, gold_fields=True)

    assert block.splitlines()[-1] == "  Expected: label: bad"


def test_the_prompt_names_the_variables_to_keep_and_a_refusal():
    prompt = tuner_prompt(TEMPLATE, ["label"], ["Record R-1"], refused=["it drops source.message"])

    assert "Keep every template variable exactly as written: source.message." in prompt
    assert "=== TEMPLATE ===\n" + TEMPLATE in prompt
    assert "=== OUTPUT FIELDS ===\nlabel" in prompt
    assert "=== YOUR LAST REWRITE WAS REFUSED ===\nit drops source.message" in prompt


def test_a_reply_is_read_as_parsed_json_text_or_fenced_text():
    expected = ("New {{ source.message }}", "shorter")
    assert parse_reply({"prompt": "New {{ source.message }}\n", "changes": "shorter"}) == expected
    assert parse_reply('{"prompt": "New {{ source.message }}", "changes": "shorter"}') == expected
    fenced = '```json\n{"prompt": "New {{ source.message }}", "changes": "shorter"}\n```'
    assert parse_reply(fenced) == expected
    assert parse_reply("Sure! Here it is.") == ("", "")
    assert parse_reply(None) == ("", "")


def test_a_refused_rewrite_is_asked_again_with_the_reason():
    prompts = []
    replies = iter(
        [
            {"prompt": "Label it.", "changes": "dropped the message"},
            {"prompt": TEMPLATE + "\nThe label is exactly one of: good, bad.", "changes": "added"},
        ]
    )

    def ask(prompt):
        prompts.append(prompt)
        return next(replies)

    rewrite = rewrite_with_model(
        TEMPLATE, _evaluation(), ask=ask, hints=HINTS, output_fields=["label"], gold_fields=False
    )

    assert rewrite.usable and rewrite.calls == 2
    assert rewrite.template.endswith("exactly one of: good, bad.")
    assert "YOUR LAST REWRITE WAS REFUSED ===\nit drops source.message" in prompts[1]


def test_a_rewrite_refused_on_every_attempt_keeps_the_template():
    rewrite = rewrite_with_model(
        TEMPLATE,
        _evaluation(),
        ask=lambda prompt: "not json",
        hints=HINTS,
        output_fields=[],
        gold_fields=False,
    )

    assert not rewrite.usable
    assert rewrite.template == TEMPLATE
    assert rewrite.calls == ATTEMPTS


def test_the_sandbox_tuner_adds_one_line_per_failed_rule_and_replaces_its_own_section():
    first = rewrite_by_rules(TEMPLATE, _evaluation(), HINTS, gold_fields=False)
    second = rewrite_by_rules(
        first.template, _evaluation(first.template), HINTS, gold_fields=False
    )

    assert first.usable and first.calls == 0
    assert first.template.endswith(
        "Rules learned from review:\n- label is exactly one of: good, bad."
    )
    assert second.template == first.template


def test_the_sandbox_tuner_has_nothing_to_write_without_a_failure():
    evaluation = _evaluation()
    clean = Evaluation("r", TEMPLATE, Path("."), score_records([], ACTION, [], 1), {}, {}, 0)
    assert not rewrite_by_rules(TEMPLATE, clean, HINTS, gold_fields=False).usable
    assert evaluation.score.records[0].failed


def test_rule_hints_are_read_by_rule_id():
    rules = [
        {"id": "a", "type": "not_null", "hint": "Do A."},
        {"id": "not_null_0f3a", "type": "not_null"},
    ]
    assert rule_hints(rules) == {"a": "Do A."}


def test_the_tuner_call_asks_for_structured_output_from_the_tuner_model():
    config = tuner_config({"model_vendor": "openai", "model_name": "small"}, "large")

    assert config["json_mode"] is True
    assert config["model_name"] == "large"
    assert [f["id"] for f in config["schema"]["fields"]] == ["prompt", "changes"]
    assert tuner_config({"model_name": "small"}, None)["model_name"] == "small"


def test_the_tuner_call_drops_the_actions_answer_limits():
    action = {
        "model_name": "small",
        "max_tokens": 40,
        "stop": ["\n"],
        "vendor_params": {"max_completion_tokens": 40, "options": {"num_predict": 40}, "top_p": 1},
    }

    config = tuner_config(action, "big")

    assert config["model_name"] == "big"
    assert config["max_tokens"] is None and config["stop"] is None
    assert config["vendor_params"] == {"options": {}, "top_p": 1}
    assert action["max_tokens"] == 40


@pytest.mark.parametrize(
    ("settings", "limit"),
    [
        ({"max_tokens": 32000}, 32000),
        ({"max_tokens": 200, "vendor_params": {"max_tokens": 16000}}, 16000),
        ({"max_tokens": 200}, None),
        ({}, None),
        ({"model_vendor": "openai", "max_tokens": 32000}, None),
    ],
)
def test_a_claude_tuner_keeps_the_room_that_the_action_has(settings, limit):
    """With no max_tokens, a Claude request gets 4096 for its thinking and the new prompt."""
    config = tuner_config({"model_vendor": "anthropic", "model_name": "small", **settings}, None)

    assert config["max_tokens"] == limit
    assert "max_tokens" not in (config.get("vendor_params") or {})


def test_the_tuner_call_drops_the_actions_seed():
    """A round with no gain sends the same prompt again: one seed would get one rewrite."""
    action = {"model_name": "small", "seed": 7, "vendor_params": {"options": {"seed": 7}}}

    config = tuner_config(action, None)

    assert config["seed"] is None
    assert config["vendor_params"] == {"options": {}}
    assert action["seed"] == 7
