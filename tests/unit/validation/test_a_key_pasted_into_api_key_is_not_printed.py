"""`api_key` takes the name of an environment variable. A key pasted in its place reaches no
message: a message goes to a terminal, a CI log and the run's log file.
"""

import json

import pytest
from pydantic import SecretStr

from agent_actions.errors import ConfigurationError
from agent_actions.llm.providers.client_base import BaseClient
from agent_actions.validation.preflight.resolution_service import WorkflowResolutionService

NOT_A_KEY = "Made-Up-Value-1"
PASTED = [NOT_A_KEY, SecretStr(NOT_A_KEY), f"${{{NOT_A_KEY}}}", "madeUpValue", "made_up_9", "0a1b"]


def _preflight(api_key, *, sends_requests):
    actions = {
        name: {"model_vendor": "cohere", "api_key": api_key} for name in ("summarize", "score")
    }
    service = WorkflowResolutionService(action_configs=actions)
    service.sends_requests = sends_requests
    errors, warnings, _targets = service._check_api_keys()
    return errors or warnings


def _text(api_key) -> str:
    value = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
    return value.strip("${}")


@pytest.mark.parametrize("sends_requests", [True, False])
@pytest.mark.parametrize("api_key", PASTED)
def test_preflight_names_the_mistake_and_not_the_key(monkeypatch, api_key, sends_requests):
    monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

    issues = _preflight(api_key, sends_requests=sends_requests)

    assert issues
    for issue in issues:
        assert _text(api_key) not in repr(issue)
        assert "api_key does not hold the name of an environment variable" in issue.message
        assert "Write the name of a variable in api_key" in issue.hint


@pytest.mark.parametrize("api_key", PASTED)
def test_a_client_names_the_mistake_and_not_the_key(api_key):
    with pytest.raises(ConfigurationError) as raised:
        BaseClient.get_api_key({"agent_type": "summarize", "api_key": api_key})

    assert _text(api_key) not in f"{raised.value} {json.dumps(raised.value.context)}"
    assert "Write the name of a variable in api_key" in raised.value.context["hint"]


@pytest.mark.parametrize("name", ["TEAM_KEY_2", "_KEY", "team_key"])
def test_the_name_of_an_unset_variable_is_still_named(monkeypatch, name):
    monkeypatch.delenv(name, raising=False)

    (error, _) = _preflight(name, sends_requests=True)

    assert error.message.startswith(f"API key environment variable '{name}' is not set")
    assert error.hint == f"Set the environment variable: export {name}=..."


def test_a_variable_with_an_unusual_name_is_read(monkeypatch):
    monkeypatch.setenv("Team-Key1", "k")

    assert BaseClient.get_api_key({"agent_type": "a", "api_key": "Team-Key1"}) == "k"
