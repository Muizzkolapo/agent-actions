"""The Ollama server refuses a penalty that is no number, and the whole request with it.

`default_agent_config:` may hold one: a quoted number, or a variable that agac does not read
there. Before Ollama got the penalties, a project with such a value ran.
"""

import pytest

from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

from .test_the_key_table_changes_no_request import CASES, _body

OLLAMA = [case for case in CASES if "ollama" in case[1]]


@pytest.mark.parametrize("value", ["0.5", "${PENALTY}", False, 5])
@pytest.mark.parametrize(("path", "vendor", "mode"), OLLAMA)
def test_it_is_not_sent_and_the_other_settings_are(path, vendor, mode, value):
    settings = {"frequency_penalty": value, "presence_penalty": 0.5}

    assert _body(path, vendor, mode, settings) == _body(
        path, vendor, mode, {"presence_penalty": 0.5}
    )


@pytest.mark.parametrize("value", [-2, 0, 0.5, 2.0])
@pytest.mark.parametrize(("path", "vendor", "mode"), OLLAMA)
def test_a_number_that_the_config_takes_is_sent(path, vendor, mode, value):
    body = _body(path, vendor, mode, {"frequency_penalty": value})

    where = body["body"] if path == "batch" else body["options"]
    assert where["frequency_penalty"] == value


def test_preflight_names_it():
    action = {"model_vendor": "ollama_local", "model_name": "m", "frequency_penalty": "0.5"}

    result = WorkflowResolutionService(action_configs={"classify": action}).resolve_all()

    assert [w.message for w in result.warnings] == [
        "Action 'classify': vendor 'ollama_local' takes a frequency_penalty from -2 to 2, so agac "
        "does not send frequency_penalty: '0.5'."
    ]
