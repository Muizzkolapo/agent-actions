"""Tests for key_verifier.py — lightweight API key probing."""

import ssl
from unittest.mock import MagicMock, patch

import httpx
import pytest

from agent_actions.validation.preflight import key_verifier
from agent_actions.validation.preflight.key_verifier import (
    ProbeResult,
    ProbeTarget,
    _probe_anthropic,
    _probe_gemini,
    _probe_groq,
    _probe_openai,
    verify_keys,
)


@pytest.fixture(autouse=True)
def _no_real_requests(monkeypatch):
    """Fail any test here whose probe reaches a real vendor API."""
    sent: list[str] = []

    def refuse(self, request, *args, **kwargs):
        sent.append(str(request.url))
        raise httpx.ConnectError("unit tests must not reach the network", request=request)

    monkeypatch.setattr(httpx.Client, "send", refuse)
    yield
    assert not sent, f"a unit test sent a real request: {sent}"


class TestProbeOpenai:
    """Unit tests for the OpenAI probe function."""

    def test_successful_probe(self):
        mock_client = MagicMock()
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is True
        assert result.vendor == "openai"
        mock_client.models.list.assert_called_once()

    def test_auth_failure(self):
        from openai import AuthenticationError

        mock_client = MagicMock()
        mock_client.models.list.side_effect = AuthenticationError(
            message="Invalid API Key",
            response=MagicMock(status_code=401),
            body=None,
        )
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-expired12345678901234567890"))
        assert result.ok is False
        assert "Invalid API Key" in result.error

    def test_api_timeout_treated_as_ok(self):
        """SDK APITimeoutError is transient — proceed anyway."""
        from openai import APITimeoutError

        mock_client = MagicMock()
        mock_client.models.list.side_effect = APITimeoutError(request=MagicMock())
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is True

    def test_api_connection_error_treated_as_ok(self):
        """SDK APIConnectionError is transient — proceed anyway."""
        from openai import APIConnectionError

        mock_client = MagicMock()
        mock_client.models.list.side_effect = APIConnectionError(request=MagicMock())
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is True

    def test_rate_limit_treated_as_ok(self):
        """429 rate limit is not an auth failure — proceed anyway."""
        from openai import RateLimitError

        mock_client = MagicMock()
        mock_client.models.list.side_effect = RateLimitError(
            message="Rate limit exceeded",
            response=MagicMock(status_code=429),
            body=None,
        )
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is True

    def test_ssl_error_fails(self):
        """SSL certificate error is an infrastructure problem — must fail."""
        mock_client = MagicMock()
        mock_client.models.list.side_effect = ssl.SSLError("certificate verify failed")
        with patch("openai.OpenAI", return_value=mock_client):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is False
        assert "Infrastructure error" in result.error

    def test_import_error_fails(self):
        """Missing openai package must fail with install hint."""
        with patch.dict("sys.modules", {"openai": None}):
            result = _probe_openai(ProbeTarget("openai", "sk-validkey12345678901234567890"))
        assert result.ok is False
        assert "not installed" in result.error
        assert "pip install openai" in result.error


class TestProbeAnthropic:
    """Unit tests for the Anthropic probe function."""

    def test_successful_probe(self):
        mock_client = MagicMock()
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = _probe_anthropic(ProbeTarget("anthropic", "sk-ant-validkey"))
        assert result.ok is True
        assert result.vendor == "anthropic"

    def test_auth_failure(self):
        import anthropic

        mock_client = MagicMock()
        mock_client.models.list.side_effect = anthropic.AuthenticationError(
            message="Invalid API Key",
            response=MagicMock(status_code=401),
            body=None,
        )
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = _probe_anthropic(ProbeTarget("anthropic", "sk-ant-expired"))
        assert result.ok is False
        assert "Invalid API Key" in result.error

    def test_rate_limit_treated_as_ok(self):
        import anthropic

        mock_client = MagicMock()
        mock_client.models.list.side_effect = anthropic.RateLimitError(
            message="Rate limited",
            response=MagicMock(status_code=429),
            body=None,
        )
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = _probe_anthropic(ProbeTarget("anthropic", "sk-ant-validkey"))
        assert result.ok is True

    def test_ssl_error_fails(self):
        mock_client = MagicMock()
        mock_client.models.list.side_effect = ssl.SSLError("certificate verify failed")
        with patch("anthropic.Anthropic", return_value=mock_client):
            result = _probe_anthropic(ProbeTarget("anthropic", "sk-ant-validkey"))
        assert result.ok is False
        assert "Infrastructure error" in result.error

    def test_import_error_fails(self):
        with patch.dict("sys.modules", {"anthropic": None}):
            result = _probe_anthropic(ProbeTarget("anthropic", "sk-ant-validkey"))
        assert result.ok is False
        assert "pip install anthropic" in result.error


class TestProbeGroq:
    """Unit tests for the Groq probe function."""

    def test_successful_probe(self):
        mock_client = MagicMock()
        with patch("groq.Groq", return_value=mock_client):
            result = _probe_groq(ProbeTarget("groq", "gsk_validkey"))
        assert result.ok is True
        assert result.vendor == "groq"

    def test_auth_failure(self):
        from groq import AuthenticationError

        mock_client = MagicMock()
        mock_client.models.list.side_effect = AuthenticationError(
            message="Invalid API Key",
            response=MagicMock(status_code=401),
            body=None,
        )
        with patch("groq.Groq", return_value=mock_client):
            result = _probe_groq(ProbeTarget("groq", "gsk_expired"))
        assert result.ok is False
        assert "Invalid API Key" in result.error

    def test_ssl_error_fails(self):
        mock_client = MagicMock()
        mock_client.models.list.side_effect = ssl.SSLError("certificate verify failed")
        with patch("groq.Groq", return_value=mock_client):
            result = _probe_groq(ProbeTarget("groq", "gsk_validkey"))
        assert result.ok is False
        assert "Infrastructure error" in result.error

    def test_import_error_fails(self):
        with patch.dict("sys.modules", {"groq": None}):
            result = _probe_groq(ProbeTarget("groq", "gsk_validkey"))
        assert result.ok is False
        assert "pip install groq" in result.error


class TestVerifyKeys:
    """Tests for the top-level verify_keys() function."""

    def test_parallel_execution(self):
        """Multiple vendors are probed and results returned."""
        ok_openai = ProbeResult(vendor="openai", ok=True)
        ok_groq = ProbeResult(vendor="groq", ok=True)

        probes = {"openai": lambda _target: ok_openai, "groq": lambda _target: ok_groq}
        with patch.dict(key_verifier._PROBE_REGISTRY, probes):
            results = verify_keys(
                [
                    ProbeTarget("openai", "sk-validkey12345678901234567890"),
                    ProbeTarget("groq", "gsk_validkey1234567890123456"),
                ]
            )

        assert len(results) == 2
        vendors = {r.vendor for r in results}
        assert vendors == {"openai", "groq"}
        assert all(r.ok for r in results)

    def test_vendor_without_probe_skipped(self):
        """Vendors not in the registry are silently skipped."""
        results = verify_keys([ProbeTarget("cohere", "some-key-value")])
        assert len(results) == 0

    def test_empty_input(self):
        results = verify_keys([])
        assert len(results) == 0

    def test_auth_failure_propagated(self):
        """Auth failure from a probe is returned as ok=False."""
        fail = ProbeResult(vendor="openai", ok=False, error="Incorrect API key")

        # verify_keys calls the registry entry; patching _probe_openai would not reach it.
        with patch.dict(key_verifier._PROBE_REGISTRY, {"openai": lambda _target: fail}):
            results = verify_keys([ProbeTarget("openai", "sk-badkey123456789012345678901")])

        assert len(results) == 1
        assert results[0].ok is False
        assert "Incorrect API key" in results[0].error


class TestVerifyKeysIntegration:
    """Integration tests via WorkflowResolutionService.resolve_all()."""

    def test_verify_keys_flag_triggers_probes(self, monkeypatch):
        """When verify_keys=True, probes are called."""
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )

        monkeypatch.setenv("OPENAI_API_KEY", "sk-validkey12345678901234567890")
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

        ok = ProbeResult(vendor="openai", ok=True)
        with patch(
            "agent_actions.validation.preflight.key_verifier.verify_keys",
            return_value=[ok],
        ) as mock_verify:
            svc = WorkflowResolutionService(
                action_configs={"summarizer": {"model_vendor": "openai"}},
                verify_keys=True,
            )
            result = svc.resolve_all()

        assert result.is_valid
        mock_verify.assert_called_once()

    def test_verify_keys_false_skips_probes(self, monkeypatch):
        """When verify_keys=False (default), no probes are made."""
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )

        monkeypatch.setenv("OPENAI_API_KEY", "sk-validkey12345678901234567890")
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

        with patch(
            "agent_actions.validation.preflight.key_verifier.verify_keys",
        ) as mock_verify:
            svc = WorkflowResolutionService(
                action_configs={"summarizer": {"model_vendor": "openai"}},
                verify_keys=False,
            )
            svc.resolve_all()

        mock_verify.assert_not_called()

    def test_auth_failure_blocks_workflow(self, monkeypatch):
        """Invalid key detected by probe produces a blocking error."""
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )

        monkeypatch.setenv("OPENAI_API_KEY", "sk-expired1234567890123456789")
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

        fail = ProbeResult(vendor="openai", ok=False, error="Invalid API Key")
        with patch(
            "agent_actions.validation.preflight.key_verifier.verify_keys",
            return_value=[fail],
        ):
            svc = WorkflowResolutionService(
                action_configs={"summarizer": {"model_vendor": "openai"}},
                verify_keys=True,
            )
            result = svc.resolve_all()

        assert not result.is_valid
        assert len(result.errors) == 1
        assert "invalid" in result.errors[0].message.lower()
        assert "openai" in result.errors[0].message

    def test_skip_env_validation_bypasses_probes(self, monkeypatch):
        """AA_SKIP_ENV_VALIDATION=1 skips probes even with verify_keys=True."""
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )

        monkeypatch.setenv("AA_SKIP_ENV_VALIDATION", "1")
        monkeypatch.setenv("OPENAI_API_KEY", "sk-expired1234567890123456789")

        with patch(
            "agent_actions.validation.preflight.key_verifier.verify_keys",
        ) as mock_verify:
            svc = WorkflowResolutionService(
                action_configs={"summarizer": {"model_vendor": "openai"}},
                verify_keys=True,
            )
            svc.resolve_all()

        mock_verify.assert_not_called()

    def test_probes_skipped_when_keys_missing(self, monkeypatch):
        """If keys are missing (presence error), don't bother probing."""
        from agent_actions.validation.preflight.resolution_service import (
            WorkflowResolutionService,
        )

        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("AA_SKIP_ENV_VALIDATION", raising=False)

        with patch(
            "agent_actions.validation.preflight.key_verifier.verify_keys",
        ) as mock_verify:
            svc = WorkflowResolutionService(
                action_configs={"summarizer": {"model_vendor": "openai"}},
                verify_keys=True,
            )
            result = svc.resolve_all()

        assert len(result.errors) == 1
        assert "not set" in result.errors[0].message
        mock_verify.assert_not_called()


def test_the_gemini_probe_waits_the_probe_timeout():
    with patch("google.genai.Client") as sdk:
        _probe_gemini(ProbeTarget("gemini", "AIza-validkey"))

    assert sdk.call_args.kwargs["http_options"] == {"timeout": 5000}


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("timed out"), httpx.ConnectError("refused"), TimeoutError("timed out")],
    ids=["read_timeout", "connect_error", "builtin_timeout"],
)
def test_a_gemini_probe_that_cannot_reach_the_vendor_proceeds(error):
    with patch("google.genai.Client") as sdk:
        sdk.return_value.models.list.side_effect = error
        result = _probe_gemini(ProbeTarget("gemini", "AIza-validkey"))

    assert (result.ok, result.error) == (True, None)


def test_a_gemini_probe_with_a_refused_key_fails():
    from google.genai import errors as genai_errors

    with patch("google.genai.Client") as sdk:
        sdk.return_value.models.list.side_effect = genai_errors.ClientError(
            400, {"error": {"message": "API key not valid. Please pass a valid API key."}}
        )
        result = _probe_gemini(ProbeTarget("gemini", "AIza-badkey"))

    assert result.ok is False
    assert "API key not valid" in result.error
