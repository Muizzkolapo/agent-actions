"""`agac batch status` and `agac batch retrieve` ask the vendor of the batch with the API key
its action names, and never send it a key that belongs to another vendor.
"""

from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from agent_actions.cli.main import cli
from agent_actions.llm.batch.core.batch_constants import BatchStatus
from agent_actions.llm.batch.core.batch_models import BatchJobEntry
from agent_actions.llm.batch.infrastructure import batch_client_resolver
from agent_actions.llm.batch.infrastructure.batch_client_resolver import BatchClientResolver
from agent_actions.llm.batch.infrastructure.context import BatchContextManager
from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
from agent_actions.llm.config.vendor_settings import load_project_vendor_settings
from agent_actions.storage import get_storage_backend

_CONFIG = """\
name: reviews
description: "One batch action"
version: "0.1.0"
defaults:
  json_mode: false
  granularity: Record
  run_mode: batch
  data_source: {{ type: local, folder: ./staging, file_type: [json] }}
actions:
  - name: score
    intent: "Score a review"
    model_vendor: {vendor}
    model_name: {model}
    api_key: {api_key}
    prompt: "Score this review: {{{{ source.text }}}}"
    context_scope: {{ observe: [source.text] }}
"""


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    """A workflow whose `score` action has the batch `b1` out at OpenAI."""
    (tmp_path / "agent_actions.yml").write_text("{}\n")
    (tmp_path / "templates").mkdir()
    folder = tmp_path / "agent_workflow" / "reviews"
    (folder / "agent_config").mkdir(parents=True)
    (folder / "agent_io" / "staging").mkdir(parents=True)
    (folder / "agent_io" / "store").mkdir()
    backend = get_storage_backend(
        workflow_path=str(folder), workflow_name="reviews", backend_type="sqlite"
    )
    backend.initialize()
    try:
        BatchRegistryManager(backend, "score").save_batch_job(
            "reviews.json",
            BatchJobEntry(
                batch_id="b1",
                status=BatchStatus.IN_PROGRESS,
                timestamp="2026-11-01T09:00:00Z",
                provider="openai",
                file_name="reviews.json",
            ),
        )
        BatchContextManager().save_batch_context_map(
            backend, "score", {"r1": {"source_guid": "r1", "text": "Good."}}, "reviews.json"
        )
    finally:
        backend.close()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "usual-openai-key")
    monkeypatch.setenv("TEAM_KEY", "team-openai-key")
    monkeypatch.setenv("TEAM_CLAUDE_KEY", "team-claude-key")
    return folder / "agent_config" / "reviews.yml"


@pytest.fixture
def clients(monkeypatch) -> list[tuple[str, str | None]]:
    """The vendor and the API key of each client that is built."""
    built: list[tuple[str, str | None]] = []

    def create_client(client_type, config):
        built.append((client_type, config.get("api_key")))
        client = MagicMock()
        client.check_status.return_value = BatchStatus.COMPLETED
        client.retrieve_results.return_value = []
        return client

    monkeypatch.setattr(
        batch_client_resolver.BatchClientFactory, "create_client", staticmethod(create_client)
    )
    return built


@pytest.mark.parametrize("command", ["status", "retrieve"])
def test_the_vendor_is_asked_with_the_key_the_action_names(workflow, clients, command):
    workflow.write_text(_CONFIG.format(vendor="openai", model="gpt-5.5-nano", api_key="TEAM_KEY"))

    result = CliRunner().invoke(cli, ["batch", command, "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "team-openai-key")]
    assert "Warning" not in result.stderr


@pytest.mark.parametrize("command", ["status", "retrieve"])
def test_a_new_vendor_s_key_is_not_sent_to_the_vendor_of_the_batch(workflow, clients, command):
    workflow.write_text(
        _CONFIG.format(vendor="anthropic", model="claude-haiku-5-5", api_key="TEAM_CLAUDE_KEY")
    )

    result = CliRunner().invoke(cli, ["batch", command, "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "usual-openai-key")]
    assert "Warning" not in result.stderr


@pytest.mark.parametrize("command", ["status", "retrieve"])
def test_the_key_of_a_new_base_url_is_not_sent_to_openai(workflow, clients, command):
    config = _CONFIG.format(vendor="openai", model="gpt-5.5-nano", api_key="TEAM_KEY")
    workflow.write_text(
        config.replace("run_mode: batch", "run_mode: online").replace(
            "    api_key:", "    base_url: http://gateway.invalid/v1\n    api_key:"
        )
    )

    result = CliRunner().invoke(cli, ["batch", command, "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "usual-openai-key")]


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ("status", "usual API key variable"),
        ("retrieve", "raw answers of the provider"),
    ],
)
def test_a_workflow_that_does_not_load_warns_and_uses_the_usual_key(
    workflow, clients, command, says
):
    workflow.write_text("name: reviews\nactions: [\n")

    result = CliRunner().invoke(cli, ["batch", command, "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "usual-openai-key")]
    assert "Warning: workflow 'reviews' did not load" in result.stderr
    assert says in result.stderr


def test_status_for_an_action_the_workflow_lacks_warns_about_the_key_not_the_answers(
    workflow, clients
):
    config = _CONFIG.format(vendor="openai", model="gpt-5.5-nano", api_key="TEAM_KEY")
    workflow.write_text(config.replace("name: score", "name: grade"))

    result = CliRunner().invoke(cli, ["batch", "status", "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "usual-openai-key")]
    assert "Warning: workflow 'reviews' has no action 'score'." in result.stderr
    assert "usual API key variable" in result.stderr
    assert "raw answers" not in result.stderr


def test_a_run_asks_the_vendor_of_the_batch_with_no_setting_of_a_new_vendor(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "usual-openai-key")
    monkeypatch.setenv("TEAM_CLAUDE_KEY", "team-claude-key")
    built = []
    monkeypatch.setattr(
        batch_client_resolver.BatchClientFactory,
        "create_client",
        staticmethod(lambda client_type, config: built.append((client_type, config))),
    )
    registry = MagicMock()
    registry.get_batch_job_by_id.return_value = MagicMock(provider="openai")

    BatchClientResolver().get_for_batch_id(
        "b1",
        registry,
        agent_config={
            "agent_type": "score",
            "model_vendor": "anthropic",
            "api_key": "TEAM_CLAUDE_KEY",
            "enable_prompt_caching": True,
        },
    )

    assert built == [("openai", {"api_key": "usual-openai-key"})]


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ({"openai": {"api_key": "TEAM_KEY"}}, "team-openai-key"),
        # The key of a gateway is not for OpenAI, which holds the batch.
        (
            {"openai": {"api_key": "TEAM_KEY", "base_url": "https://gateway.invalid/v1"}},
            "usual-openai-key",
        ),
        ({"anthropic": {"api_key": "TEAM_CLAUDE_KEY"}}, "usual-openai-key"),
    ],
    ids=["its-own-key", "a-gateway", "another-vendor"],
)
def test_after_a_change_of_vendor_the_vendors_block_gives_the_key(monkeypatch, block, expected):
    monkeypatch.setenv("OPENAI_API_KEY", "usual-openai-key")
    monkeypatch.setenv("TEAM_KEY", "team-openai-key")
    monkeypatch.setenv("TEAM_CLAUDE_KEY", "team-claude-key")
    load_project_vendor_settings({"vendors": block})
    built = []
    monkeypatch.setattr(
        batch_client_resolver.BatchClientFactory,
        "create_client",
        staticmethod(lambda client_type, config: built.append((client_type, config))),
    )
    registry = MagicMock()
    registry.get_batch_job_by_id.return_value = MagicMock(provider="openai")

    BatchClientResolver().get_for_batch_id(
        "b1", registry, agent_config={"model_vendor": "anthropic", "api_key": "TEAM_CLAUDE_KEY"}
    )

    assert built == [("openai", {"api_key": expected})]


def test_the_command_reads_the_block_of_the_project(workflow, clients):
    """The whole path: the config of the project, then the client."""
    project = next(p for p in workflow.parents if (p / "agent_actions.yml").exists())
    (project / "agent_actions.yml").write_text("vendors: {openai: {api_key: TEAM_KEY}}\n")
    workflow.write_text(
        _CONFIG.format(vendor="anthropic", model="claude-haiku-5-5", api_key="TEAM_CLAUDE_KEY")
    )

    result = CliRunner().invoke(cli, ["batch", "status", "--batch-id", "b1"])

    assert result.exit_code == 0, result.output
    assert clients == [("openai", "team-openai-key")]


def _registry():
    registry = MagicMock()
    registry.get_batch_job_by_id.return_value = MagicMock(provider="openai")
    return registry


MOVED = {"agent_type": "score", "model_vendor": "anthropic", "api_key": "TEAM_CLAUDE_KEY"}


def test_an_unset_variable_of_the_vendors_block_gives_way_to_the_usual_one(monkeypatch, clients):
    monkeypatch.setenv("OPENAI_API_KEY", "usual-openai-key")
    monkeypatch.delenv("TEAM_KEY", raising=False)
    load_project_vendor_settings({"vendors": {"openai": {"api_key": "TEAM_KEY"}}})

    BatchClientResolver().get_for_batch_id("b1", _registry(), agent_config=MOVED)

    assert clients == [("openai", "usual-openai-key")]


def test_the_client_of_another_action_is_not_used_after_a_change_of_vendor(monkeypatch, clients):
    monkeypatch.setenv("OPENAI_API_KEY", "usual-openai-key")
    monkeypatch.setenv("TEAM_KEY", "team-openai-key")
    resolver = BatchClientResolver()
    sibling = {"agent_type": "b", "model_vendor": "openai", "api_key": "TEAM_KEY"}
    resolver._client_cache[resolver._build_cache_key("openai", sibling)] = MagicMock()

    resolver.get_for_batch_id("b1", _registry(), agent_config=MOVED)

    assert clients == [("openai", "usual-openai-key")]
