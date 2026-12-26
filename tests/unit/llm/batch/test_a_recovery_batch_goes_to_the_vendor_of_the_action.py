"""After an edit of `model_vendor` while a batch is out, the old vendor gives its answers, and
each further batch goes to the new vendor: it names the new vendor's model.
"""

from typing import Any

import pytest

from agent_actions.errors import ConfigurationError
from agent_actions.llm.batch.core.batch_constants import BatchStatus

from . import test_retry_provider_errored_record as retry_world
from .judge_batch_world import JudgingProvider, Run, answers, judge_rule, judged_config, verdict


def _edited(config: dict[str, Any]) -> dict[str, Any]:
    return {**config, "model_vendor": "anthropic", "model_name": "claude-haiku-5-5"}


def test_each_retry_goes_to_the_new_vendor(monkeypatch):
    monkeypatch.setattr(retry_world, "AGENT_CONFIG", _edited(retry_world.AGENT_CONFIG))
    harness = retry_world._Harness(recovery_results=[retry_world._errored(retry_world.ERR_ID)])
    new_client = harness.service._client_resolver.get_for_config.return_value
    senders = []

    def submit(*, provider, missing_ids, **kwargs):
        senders.append(provider)
        return harness._submit(missing_ids=missing_ids)

    harness.service._retry_service.submit_retry_batch.side_effect = submit

    harness.run_pass()
    harness.mark_recovery("batch_retry_1", BatchStatus.COMPLETED)
    harness.run_pass()

    assert senders[0] is new_client
    assert len(senders) == 2
    jobs = harness.manager.get_all_jobs()
    assert jobs[retry_world.PARENT].provider == "ollama_local"
    assert [e.provider for name, e in jobs.items() if name != retry_world.PARENT] == ["anthropic"]


class _NewVendorRun(Run):
    """A run whose main batch came back from the vendor that the action had before."""

    def __init__(self, config: dict[str, Any], old: Any, new: JudgingProvider) -> None:
        super().__init__(config, old)
        self._new = new

    def _service(self):
        service = super()._service()
        service._client_resolver.get_for_config.return_value = self._new
        return service


def _run(rules: list[dict[str, Any]]) -> tuple[Run, JudgingProvider, JudgingProvider]:
    clients = [
        JudgingProvider(lambda *_: verdict(True), repair=lambda _id: {"options": ["one"]})
        for _ in range(2)
    ]
    return _NewVendorRun(judged_config(rules, max_iterations=3), *clients), *clients


def test_a_judge_batch_goes_to_the_new_vendor():
    run, old, new = _run([judge_rule()])
    run.config = _edited(run.config)

    assert run.main_batch_returns(answers({"r1": ["a", "b"]})) is False

    assert (len(old.batches), len(new.batches)) == (0, 1)
    assert run.live_entry().provider == "anthropic"


@pytest.mark.parametrize("edited_before_round", [1, 2])
def test_a_repair_round_goes_to_the_new_vendor(edited_before_round):
    run, old, new = _run([{"type": "item_count", "field": "options", "params": {"equals": 2}}])
    if edited_before_round == 1:
        run.config = _edited(run.config)

    assert run.main_batch_returns(answers({"r1": ["one"]})) is False
    if edited_before_round == 2:
        assert (len(old.batches), len(new.batches)) == (1, 0)
        assert run.live_entry().provider == "openai"
        run.config = _edited(run.config)
        assert run.recovery_batch_returns() is None

    assert (len(old.batches), len(new.batches)) == (edited_before_round - 1, 1)
    assert run.live_entry().provider == "anthropic"


# ── The action's server now takes no batch ────────────────────────────

NO_BATCH = [
    pytest.param({"model_vendor": "cohere", "model_name": "command-a-03-2025"}, id="cohere"),
    pytest.param({"base_url": "http://localhost:8080/v1", "model_name": "local"}, id="own-server"),
]


def _refuse(config):
    raise ConfigurationError("Unknown client type")


@pytest.mark.parametrize("edit", NO_BATCH)
def test_no_retry_goes_out_and_the_answered_record_is_written(monkeypatch, edit):
    config = {**retry_world.AGENT_CONFIG, "model_vendor": "openai", **edit}
    monkeypatch.setattr(retry_world, "AGENT_CONFIG", config)
    harness = retry_world._Harness()
    harness.service._client_resolver.get_for_config.side_effect = _refuse

    harness.run_pass()

    assert harness.submitted == []
    (written,) = harness.finalized
    answered = [r.custom_id for r in written["batch_results"] if r.success]
    assert answered == [retry_world.OK_ID]
    assert set(written["exhausted_recovery"]) == {retry_world.ERR_ID}


def _no_batch_run(rules, edit) -> tuple[Run, JudgingProvider]:
    run, old, new = _run(rules)
    run.config = {**run.config, **edit}
    service = run._service

    def with_no_batch():
        made = service()
        made._client_resolver.get_for_config.side_effect = _refuse
        return made

    run._service = with_no_batch
    return run, old


@pytest.mark.parametrize("edit", NO_BATCH)
def test_no_repair_round_goes_out(edit):
    rule = {"type": "item_count", "field": "options", "params": {"equals": 2}}
    run, old = _no_batch_run([rule], edit)

    assert run.main_batch_returns(answers({"r1": ["one"]})) is True

    assert old.batches == []


@pytest.mark.parametrize("edit", NO_BATCH)
def test_a_second_repair_round_that_cannot_go_out_ends_the_loop(edit):
    rule = {"type": "item_count", "field": "options", "params": {"equals": 2}}
    run, old, _ = _run([rule])
    assert run.main_batch_returns(answers({"r1": ["one"], "r2": ["a", "b"]})) is False
    run.config = {**run.config, **edit}
    run._new = None
    service = run._service

    def with_no_batch():
        made = service()
        made._client_resolver.get_for_config.side_effect = _refuse
        return made

    run._service = with_no_batch

    assert run.recovery_batch_returns() == "/out.json"

    assert len(old.batches) == 1
    assert sorted(r.custom_id for r in run.finalized) == ["r1", "r2"]


@pytest.mark.parametrize("edit", NO_BATCH)
def test_the_judge_calls_go_out_online(edit):
    run, old = _no_batch_run([judge_rule()], edit)

    assert run.main_batch_returns(answers({"r1": ["a", "b"]})) is True

    assert old.batches == []
    assert len(run.online) == 1


def test_a_round_at_the_new_vendor_is_asked_there():
    """The old vendor does not know the round, and its error would fail the whole file."""
    run, old, new = _run([{"type": "item_count", "field": "options", "params": {"equals": 2}}])
    run.config = _edited(run.config)
    assert run.main_batch_returns(answers({"r1": ["one"]})) is False
    old.check_status = lambda batch_id: pytest.fail("the old vendor was asked")
    new.check_status = lambda batch_id: BatchStatus.FAILED
    service = run._service

    def by_batch():
        made = service()
        made._client_resolver.get_for_batch_id.side_effect = lambda *_a, **_k: new
        return made

    run._service = by_batch

    assert run.main_batch_returns(answers({"r1": ["one"]})) is False

    assert len(new.batches) == 2


def test_a_password_in_the_base_url_is_not_in_the_log(monkeypatch, caplog):
    url = "https://user:Made-Up-Value-1@gw.example.com/v1"
    config = {**retry_world.AGENT_CONFIG, "model_vendor": "openai", "base_url": url}
    monkeypatch.setattr(retry_world, "AGENT_CONFIG", config)

    with caplog.at_level("DEBUG"):
        retry_world._Harness().run_pass()

    assert "cannot be submitted" in caplog.text
    assert "Made-Up-Value-1" not in caplog.text
