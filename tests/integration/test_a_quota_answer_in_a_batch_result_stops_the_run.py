"""A batch whose result lines say the quota is used up stops the run, failing nothing.

The provider took the batch, then answered some of its lines with a quota or billing stop
(OpenAI: HTTP 429 with the code ``insufficient_quota``). Each such line was stored as a
failed record, and ``agac retry`` sent it again into the same stop. Now the collect pass
stores the answers beside it, raises ``ProviderQuotaStop`` (exit code 5) and writes no failure,
so the next run sends the refused records, and no answer is paid for twice.

The pipeline, store and registry are real; only the provider is a stand-in.
"""

from __future__ import annotations

from typing import Any

import pytest

from agent_actions.errors import ProviderQuotaStop, VendorAPIError
from agent_actions.llm.batch.core.batch_constants import BatchStatus
from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
from agent_actions.llm.batch.services.processing import BatchProcessingService
from agent_actions.llm.providers.batch_base import BatchResult
from tests.integration.test_a_collect_pass_leaves_collected_files_alone import (
    _Action,
    _item,
    _Provider,
)
from tests.integration.test_batch_rerun_matches_online import ACTION, rec

QUOTA_TEXT = "HTTP 429: You exceeded your current quota. (insufficient_quota)"
RATE_LIMIT_TEXT = "HTTP 429: Rate limit reached for requests"
NO_UPSTREAM = {"dependencies": [], "context_scope": {"observe": ["source.*"]}, "guard": None}


class _QuotaLines(_Provider):
    """Answers the inputs named in ``refused`` with *text*, until the quota is back."""

    def __init__(self, text: str = QUOTA_TEXT) -> None:
        super().__init__()
        self.refused: set[str] = set()
        self.text = text
        self.retry_refused = False

    def retrieve_results(self, batch_id: str, output_directory: str | None = None):
        results = super().retrieve_results(batch_id, output_directory)
        retry = self.names[batch_id].endswith("_retry")
        by_id = {str(r.custom_id): r for r in results}
        for task in self.batches[batch_id]:
            if (retry and self.retry_refused) or (not retry and _item(task) in self.refused):
                by_id[str(task["custom_id"])] = _refused(task, self.text)
        return list(by_id.values())


def _refused(task: dict[str, Any], text: str) -> BatchResult:
    return BatchResult(
        custom_id=task["custom_id"], content=None, success=False, error=text, error_status=429
    )


def _failures(action: _Action) -> list[tuple[str, str]]:
    return [
        (row["record_id"], row["disposition"])
        for row in action.backend.get_disposition(ACTION, snapshots=False)
        if row["disposition"] in ("failed", "exhausted")
    ]


def _sent(action: _Action) -> list[list[str]]:
    """The inputs of each batch, in the order the batches were sent."""
    return [[_item(task) for task in tasks] for tasks in action.provider.batches.values()]


def _registry(action: _Action) -> list[str]:
    return sorted(BatchRegistryManager(action.backend, ACTION).get_all_jobs())


def _action(tmp_path, extra: dict[str, Any] | None = None, text: str = QUOTA_TEXT) -> _Action:
    action = _Action(tmp_path, extra)
    action.provider = _QuotaLines(text)
    return action


FILES = {"page1.json": [rec("a1", keep=True)], "page2.json": [rec("b1", keep=True)]}


def test_a_quota_line_stops_the_run_and_names_the_provider_and_its_text(tmp_path):
    action = _action(tmp_path)
    action.provider.refused = {"b1"}

    with pytest.raises(ProviderQuotaStop) as stopped:
        action.run(FILES)

    assert stopped.value.provider == "openai"
    assert "insufficient_quota" in stopped.value.provider_message


def test_the_file_is_forgotten_its_records_hold_no_failure_and_the_other_file_is_kept(tmp_path):
    action = _action(tmp_path)
    action.provider.refused = {"b1"}

    with pytest.raises(ProviderQuotaStop):
        action.run(FILES)

    assert _failures(action) == []
    assert _registry(action) == ["page1.json"]
    assert action.held("page1.json") == ["processed:a1@batch-1"]
    assert action.backend.list_metadata_prefix(f"recovery_state:{ACTION}:") == []


def test_the_next_run_sends_the_file_again_once_the_quota_is_back(tmp_path):
    action = _action(tmp_path)
    action.provider.refused = {"b1"}
    with pytest.raises(ProviderQuotaStop):
        action.run(FILES)

    action.provider.refused = set()
    action.run(FILES)

    assert action.provider.names["batch-3"] == "page2.json"
    assert action.files() == {
        "page1.json": ["processed:a1@batch-1"],
        "page2.json": ["processed:b1@batch-3"],
    }
    assert _failures(action) == []


def test_a_quota_line_sends_no_retry_batch(tmp_path):
    action = _action(tmp_path, {**NO_UPSTREAM, "retry": {"enabled": True, "max_attempts": 3}})
    action.provider.refused = {"a2"}
    files = {"page.json": [rec("a1", keep=True), rec("a2", keep=True)]}

    with pytest.raises(ProviderQuotaStop):
        action.run(files)

    assert not any(name.endswith("_retry") for name in action.provider.names.values())
    assert _failures(action) == []
    assert action.held("page.json") == ["processed:a1@batch-1"]

    action.provider.refused = set()
    action.run(files)

    assert _sent(action) == [["a1", "a2"], ["a2"]]
    assert action.held("page.json") == ["processed:a1@batch-1", "processed:a2@batch-2"]
    assert _failures(action) == []


def test_a_quota_line_in_a_retry_batch_keeps_the_answers_of_the_file(tmp_path):
    action = _action(tmp_path, {**NO_UPSTREAM, "retry": {"enabled": True, "max_attempts": 3}})
    # a2 is lost in the first batch, so a retry batch is sent for it.
    action.provider.withheld = {"a2"}
    files = {"page.json": [rec("a1", keep=True), rec("a2", keep=True)]}
    action.run(files)
    assert _registry(action) == ["page.json", "page.json_retry_1"]
    action.provider.retry_refused = True

    with pytest.raises(ProviderQuotaStop):
        action.collect()

    assert _registry(action) == ["page.json"]
    assert action.backend.list_metadata_prefix(f"recovery_state:{ACTION}:") == []
    assert _failures(action) == []

    action.provider.retry_refused = False
    action.run(files)
    action.collect()

    assert _sent(action) == [["a1", "a2"], ["a2"], ["a2"]]
    assert action.held("page.json") == ["processed:a1@batch-1", "processed:a2@batch-3"]
    assert _failures(action) == []


def test_a_rate_limit_line_is_not_a_quota_stop(tmp_path):
    action = _action(tmp_path, text=RATE_LIMIT_TEXT)
    action.provider.refused = {"b1"}

    action.run(FILES)

    assert ("page2.json" in _registry(action)) and _failures(action)


class _PaymentRequired(Exception):
    """What a provider SDK raises for HTTP 402."""

    status_code = 402


def test_a_retry_batch_refused_for_quota_stops_the_run_and_fails_nothing(tmp_path):
    action = _action(tmp_path, {**NO_UPSTREAM, "retry": {"enabled": True, "max_attempts": 3}})
    action.provider.withheld = {"a2"}
    take = action.provider.submit_batch

    def refuse_the_retry(tasks, batch_name, output_directory):
        if batch_name.endswith("_retry"):
            cause = _PaymentRequired("Your credit balance is too low")
            raise VendorAPIError("API error during batch submission", cause=cause) from cause
        return take(tasks, batch_name, output_directory)

    action.provider.submit_batch = refuse_the_retry
    files = {"page.json": [rec("a1", keep=True), rec("a2", keep=True)]}

    with pytest.raises(ProviderQuotaStop) as stopped:
        action.run(files)

    assert "credit balance" in stopped.value.provider_message
    assert _registry(action) == ["page.json"]
    assert _failures(action) == []

    action.provider.submit_batch = take
    action.run(files)
    action.collect()

    assert _sent(action) == [["a1", "a2"], ["a2"]]
    assert action.held("page.json") == ["processed:a1@batch-1", "processed:a2@batch-2"]


def test_a_quota_stop_in_finalize_keeps_the_batch_and_the_next_run_does_not_resend_it(
    tmp_path, monkeypatch
):
    """An online judge call in finalize can raise the stop. The batch is answered and paid
    for, so the file keeps it, and the next run collects it again instead of resending."""
    action = _action(tmp_path)
    finalize = BatchProcessingService._finalize_batch_output

    def judge_out_of_quota(self, **kwargs):
        if kwargs["identity"].file_name == "page2.json":
            raise ProviderQuotaStop("openai", "You exceeded your current quota")
        return finalize(self, **kwargs)

    monkeypatch.setattr(BatchProcessingService, "_finalize_batch_output", judge_out_of_quota)

    with pytest.raises(ProviderQuotaStop):
        action.run(FILES)

    assert _registry(action) == ["page1.json", "page2.json"]

    monkeypatch.undo()
    action.run(FILES)

    assert sorted(action.provider.names.values()) == ["page1.json", "page2.json"]
    assert action.files() == {
        "page1.json": ["processed:a1@batch-1"],
        "page2.json": ["processed:b1@batch-2"],
    }
    assert _failures(action) == []


def test_a_result_download_refused_for_quota_does_not_forget_the_batch(tmp_path):
    """The batch is finished at the provider: only reading its results failed."""
    action = _action(tmp_path)
    download = action.provider.retrieve_results

    def refuse_the_download(batch_id, output_directory=None):
        if action.provider.names[batch_id] == "page2.json":
            cause = _PaymentRequired("Your credit balance is too low")
            raise VendorAPIError("API error retrieving batch results", cause=cause) from cause
        return download(batch_id, output_directory)

    action.provider.retrieve_results = refuse_the_download

    action.run(FILES)

    assert _registry(action) == ["page1.json", "page2.json"]
    assert sorted(action.provider.names.values()) == ["page1.json", "page2.json"]


@pytest.mark.parametrize("on_exhausted", ["return_last", "raise", "fail"])
def test_a_quota_line_in_a_repair_batch_fails_no_rule_and_is_sent_again(tmp_path, on_exhausted):
    """It took the last answer of the record, which failed a rule, as its final one."""
    rule = {"id": "repaired", "type": "matches_regex", "field": "answer"}
    rule["params"] = {"pattern": r".*@batch-[2-9]$"}
    expect = {"max_iterations": 2, "on_exhausted": on_exhausted, "expectations": [rule]}
    schema = {"name": "s", "fields": [{"id": "answer", "type": "string"}]}
    action = _action(tmp_path, {**NO_UPSTREAM, "expect": expect, "schema": schema})
    files = {"page.json": [rec("a1", keep=True), rec("a2", keep=True)]}
    action.run(files)
    assert _sent(action) == [["a1", "a2"], ["a1", "a2"]]
    # As the poll before each collect pass does.
    BatchRegistryManager(action.backend, ACTION).update_status("batch-1", BatchStatus.COMPLETED)
    action.provider.refused = {"a2"}

    with pytest.raises(ProviderQuotaStop) as stopped:
        action.collect()

    assert "insufficient_quota" in stopped.value.provider_message
    assert action.held("page.json") == ["processed:a1@batch-2"]
    assert _failures(action) == []

    action.provider.refused = set()
    action.run(files)
    action.collect()

    assert _sent(action)[2:] == [["a2"]]
    assert action.held("page.json") == ["processed:a1@batch-2", "processed:a2@batch-3"]
    assert _failures(action) == []


def test_a_new_batch_does_not_go_on_from_the_repair_of_the_last_one(tmp_path, monkeypatch):
    """A run killed between the end of a repair and the delete of its state left the state,
    and the first repair round of the next batch counted as the second one."""
    rule = {"id": "repaired", "type": "matches_regex", "field": "answer"}
    rule["params"] = {"pattern": r".*@batch-([24-9])$"}
    expect = {"max_iterations": 2, "expectations": [rule]}
    schema = {"name": "s", "fields": [{"id": "answer", "type": "string"}]}
    action = _action(tmp_path, {**NO_UPSTREAM, "expect": expect, "schema": schema})
    action.run({"page.json": [rec("a1", keep=True)]})
    key = f"recovery_state:{ACTION}:page.json"
    left = action.backend.load_metadata(key)
    assert left is not None
    BatchRegistryManager(action.backend, ACTION).update_status("batch-1", BatchStatus.COMPLETED)
    action.collect()
    assert action.held("page.json") == ["processed:a1@batch-2"]
    action.backend.save_metadata(key, left)

    action.run({"page.json": [rec("a1", keep=True), rec("a3", keep=True)]})

    assert _sent(action) == [["a1"], ["a1"], ["a3"], ["a3"]]
