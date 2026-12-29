"""An error of a provider call names that provider, also when only its context does."""

import pytest

from agent_actions.errors import ExternalServiceError
from agent_actions.logging.errors import format_user_error


@pytest.mark.parametrize(
    ("message", "says"),
    [
        ("Error code: 401 - Incorrect API key provided", "OPENAI_API_KEY"),
        ("Error code: 404 - model_not_found", "provider 'openai'"),
    ],
)
def test_an_error_names_the_vendor_of_its_context(message, says):
    error = ExternalServiceError(message, context={"vendor": "openai"})
    assert says in format_user_error(error)
