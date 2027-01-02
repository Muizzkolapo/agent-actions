"""A batch's record dies with the registry entry that names it.

Four places stop naming a batch id — finalising a file, superseding a recovery
round, dropping an unreadable one, and overwriting a failed entry on
resubmission — and a record left by any of them is a payload nothing can reach.

The parent entry is none of these: it survives finalisation and `agac retry`
replays the batch id it still holds.
"""

from unittest.mock import MagicMock

import pytest

from agent_actions.llm.batch.core.batch_constants import BatchStatus, RecoveryType
from agent_actions.llm.batch.core.batch_models import (
    BatchIdentity,
    BatchJobEntry,
    RecoveryContext,
)
from agent_actions.llm.batch.infrastructure.recovery_state import RecoveryState
from agent_actions.llm.batch.services import processing_recovery as pr
from agent_actions.llm.batch.services.processing import BatchProcessingService
from agent_actions.llm.batch.services.submission import BatchSubmissionService
from agent_actions.llm.providers.agac.batch_client import AgacBatchClient, MockBatchState

PARENT = "pages.json"
ROUND_1 = f"{PARENT}_{RecoveryType.RETRY}_1"
ACTION = "summarize"


@pytest.fixture
def project(tmp_path):
    """A project root the provider records its batches under."""
    from agent_actions.config.paths import PathManager
    from agent_actions.utils import path_utils

    root = tmp_path / "project"
    root.mkdir()
    (root / "agent_actions.yml").write_text("version: '1.0'\n")

    previous = path_utils._global_path_manager
    path_utils.set_path_manager(PathManager(project_root=root))
    AgacBatchClient._batches.clear()
    AgacBatchClient._tasks_by_batch.clear()
    yield root
    AgacBatchClient._batches.clear()
    AgacBatchClient._tasks_by_batch.clear()
    path_utils._global_path_manager = previous


def _submit(batch_id: str) -> None:
    """Record a batch the way a submission does, payload and all."""
    AgacBatchClient._write_state(
        MockBatchState(batch_id=batch_id),
        [{"custom_id": "r1", "user_content": f"content of {batch_id}"}],
    )


def _records(project) -> list[str]:
    state = project / ".agac" / "batch_state"
    return sorted(p.name for p in state.glob("*")) if state.is_dir() else []


def _entry(
    batch_id, parent=None, attempt=None, status=BatchStatus.COMPLETED, key=None
) -> BatchJobEntry:
    return BatchJobEntry(
        batch_id=batch_id,
        status=status,
        timestamp="t",
        provider="agac-provider",
        # Production always stores an entry under its own key.
        file_name=key or (PARENT if parent is None else ROUND_1),
        parent_file_name=parent,
        recovery_type=None if parent is None else RecoveryType.RETRY,
        recovery_attempt=attempt,
    )


class _Registry:
    """Enough of BatchRegistryManager to be saved to, read and removed from."""

    action_name = ACTION

    def __init__(self, jobs):
        self._jobs = dict(jobs)

    def get_all_jobs(self):
        return dict(self._jobs)

    def get_batch_job(self, file_name):
        return self._jobs.get(file_name)

    def batch_id_at(self, file_name):
        entry = self._jobs.get(file_name)
        return entry.batch_id if entry is not None else None

    def save_batch_job(self, file_name, entry, beside=None):
        self._jobs[file_name] = entry

    def remove_batch_job(self, file_name):
        return self._jobs.pop(file_name, None) is not None


def test_releasing_a_batch_takes_its_record_and_its_half_written_tmp(project):
    """`atomic_json_write` mkstemps beside the target, so an interrupted write
    leaves a `.tmp` under a name nothing else looks for, holding the payload."""
    from agent_actions.llm.providers.local_batch_records import release_local_batch_record

    _submit("spent")
    _submit("live")
    orphan = project / ".agac" / "batch_state" / "spent_kj38fa.tmp"
    orphan.write_text('{"tasks": [{"user_content": "content of spent"}]}')

    release_local_batch_record("spent")

    assert _records(project) == ["live.json"]


def test_a_batch_that_was_never_recorded_releases_quietly(project):
    """Every other provider keeps its copy at the vendor, so its batch ids name
    nothing here — releasing one must not be an error."""
    from agent_actions.llm.providers.local_batch_records import release_local_batch_record

    _submit("live")

    reclaimed = release_local_batch_record("batch_abc123_from_openai")

    # False here would make --fresh refuse to clear the registry, and clean --all
    # refuse to remove the store, for every batch of every other provider.
    assert reclaimed is True
    assert _records(project) == ["live.json"]


def test_a_superseded_round_loses_its_record(project):
    """One live recovery per parent: registering attempt 2 drops attempt 1."""
    for batch_id in ("batch-parent", "batch-retry-1", "batch-retry-2"):
        _submit(batch_id)
    manager = _Registry(
        {PARENT: _entry("batch-parent"), ROUND_1: _entry("batch-retry-1", PARENT, 1)}
    )

    pr.register_recovery_batch(
        manager,
        ("batch-retry-2", 1),
        PARENT,
        "agac-provider",
        RecoveryType.RETRY,
        2,
        state=RecoveryState(),
    )

    assert _records(project) == ["batch-parent.json", "batch-retry-2.json"]


def test_an_unreadable_recovery_entry_loses_its_record(project, monkeypatch):
    """Its entry is dropped so the parent goes back to the from-scratch path;
    nothing can be sent back to the round's own batch after that."""
    _submit("batch-parent")
    _submit("batch-retry-1")
    entry = _entry("batch-retry-1", PARENT, 1)
    manager = _Registry({PARENT: _entry("batch-parent"), ROUND_1: entry})
    monkeypatch.setattr(pr.RecoveryStateManager, "load", staticmethod(lambda *a, **k: None))
    service = MagicMock()
    service._resolve_action_name = lambda override=None: ACTION
    service._storage_backend = MagicMock()

    result = pr.process_recovery_batch(
        service, "batch-retry-1", ROUND_1, entry, "/out", {}, manager, ACTION
    )

    assert result is None
    assert _records(project) == ["batch-parent.json"]


def _finalise(project, jobs, finalised):
    """The cleanup that follows a finalised output for PARENT."""
    service = MagicMock()
    service._cleanup_recovery_entries = BatchProcessingService._cleanup_recovery_entries
    manager = _Registry(jobs)
    context = RecoveryContext(
        service=service,
        manager=manager,
        provider=MagicMock(),
        agent_config={},
        output_directory="/out",
        action_name=ACTION,
        start_time=0.0,
    )
    pr.cleanup_recovery(
        context, BatchIdentity(batch_id=finalised, file_name=PARENT, entry=jobs[PARENT])
    )
    return manager


def test_finalising_a_file_reads_the_ids_before_the_entries_go(project, monkeypatch):
    """The entries are what name the rounds. Releasing after they are removed
    would have nothing left to look them up by — the one site here that drops
    the name before reclaiming the record, so the read has to come first."""
    order = []
    _submit("batch-parent")
    _submit("batch-retry-1")
    jobs = {PARENT: _entry("batch-parent"), ROUND_1: _entry("batch-retry-1", PARENT, 1)}
    monkeypatch.setattr(
        pr, "release_local_batch_record", lambda batch_id: order.append(f"release:{batch_id}")
    )

    service = MagicMock()

    def _remove_and_note(manager, parent):
        order.append("remove")
        BatchProcessingService._cleanup_recovery_entries(manager, parent)

    service._cleanup_recovery_entries = _remove_and_note
    manager = _Registry(jobs)
    context = RecoveryContext(
        service=service,
        manager=manager,
        provider=MagicMock(),
        agent_config={},
        output_directory="/out",
        action_name=ACTION,
        start_time=0.0,
    )

    pr.cleanup_recovery(
        context, BatchIdentity(batch_id="batch-retry-1", file_name=PARENT, entry=jobs[PARENT])
    )

    assert order == ["remove", "release:batch-retry-1"]


def test_finalising_a_file_loses_the_record_of_the_round_it_drops(project):
    _submit("batch-parent")
    _submit("batch-retry-1")
    jobs = {PARENT: _entry("batch-parent"), ROUND_1: _entry("batch-retry-1", PARENT, 1)}

    _finalise(project, jobs, finalised="batch-retry-1")

    assert _records(project) == ["batch-parent.json"]


def test_finalising_a_file_keeps_the_parent_whose_entry_survives(project):
    """`agac retry` replays the batch id a COMPLETED parent entry still names."""
    _submit("batch-parent")
    jobs = {PARENT: _entry("batch-parent")}

    manager = _finalise(project, jobs, finalised="batch-parent")

    assert PARENT in manager.get_all_jobs()
    assert _records(project) == ["batch-parent.json"]


def test_a_resubmission_over_a_failed_batch_loses_the_failed_record(tmp_path, project):
    """A FAILED entry does not block resubmission — it is overwritten, and the
    batch it named stops being reachable at that moment."""
    _submit("batch-failed")
    _submit("live")
    service = BatchSubmissionService(
        task_preparator=MagicMock(),
        client_resolver=MagicMock(),
        context_manager=MagicMock(),
        registry_manager_factory=MagicMock(),
    )
    prepared = MagicMock(
        tasks=[{"target_id": "r1", "content": "x", "prompt": "p"}],
        context_map={},
        task_count=1,
        stats=MagicMock(total_filtered=0, total_skipped=0),
    )
    service._task_preparator.prepare_tasks.return_value = prepared
    service._client_resolver.get_for_config.return_value = MagicMock(
        submit_batch=MagicMock(return_value=("batch-new", BatchStatus.SUBMITTED))
    )
    registry = _Registry(
        {"my_action": _entry("batch-failed", status=BatchStatus.FAILED, key="my_action")}
    )
    service._registry_manager_factory = lambda _name: registry

    service.submit_batch_job(
        agent_config={"model_vendor": "agac-provider"},
        batch_name="my_action",
        data=[{"id": 1}],
        output_directory=str(tmp_path),
    )

    assert registry.get_batch_job("my_action").batch_id == "batch-new"
    assert _records(project) == ["live.json"]


def test_a_registry_entry_nothing_can_parse_still_gives_up_its_id(project, tmp_path):
    """--fresh reads ids to release, then deletes the registry holding them.

    An unknown recovery type refuses to become a `BatchJobEntry`, and the remedy
    the framework prints for that is --fresh — so reading through the model would
    strand exactly the record the user was told to clear.
    """
    import json

    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

    backend = MagicMock()
    backend.load_metadata.return_value = json.dumps(
        {
            "pages.json": {"batch_id": "batch-parent", "status": "completed"},
            "pages.json_made_up_1": {"batch_id": "batch-unknown", "recovery_type": "made_up"},
        }
    )

    assert BatchRegistryManager.batch_ids(backend, ACTION) == ["batch-parent", "batch-unknown"]


def test_a_corrupt_registry_gives_up_no_id_rather_than_raising(project):
    """Nothing to release is not an error: the clear it precedes must still run."""
    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

    backend = MagicMock()
    backend.load_metadata.return_value = "{not json at all"

    assert BatchRegistryManager.batch_ids(backend, ACTION) == []


def test_a_record_that_cannot_be_reclaimed_does_not_undo_the_work(project, monkeypatch):
    """Every caller is mid-way through work that already succeeded — a submitted
    batch, a written output, a cleared workflow. A file left behind is reported,
    never raised."""
    from agent_actions.llm.providers import local_batch_records

    _submit("live")
    monkeypatch.setattr(
        AgacBatchClient,
        "release_batch",
        classmethod(lambda cls, batch_id: (_ for _ in ()).throw(OSError("read-only .agac"))),
    )

    local_batch_records.release_local_batch_record("live")

    assert _records(project) == ["live.json"], "a failed reclaim half-deleted the record"


def test_a_temp_file_a_write_is_still_holding_survives_the_sweep(project):
    """`atomic_json_write` creates its temp here and renames a moment later;
    taking it in between fails that write."""
    from agent_actions.llm.providers.local_batch_records import discard_partial_batch_records

    state_dir = project / ".agac" / "batch_state"
    state_dir.mkdir(parents=True)
    live = state_dir / "mock_batch_being_written_ab12.tmp"
    live.write_text("{}")
    abandoned = state_dir / "mock_batch_killed_cd34.tmp"
    abandoned.write_text('{"tasks": [{"user_content": "secret"}]}')
    import os

    long_ago = 1700000000
    os.utime(abandoned, (long_ago, long_ago))

    discard_partial_batch_records()

    assert live.exists()
    assert not abandoned.exists()


def test_a_resubmission_records_its_successor_before_spending_the_old_record(project):
    """A crash between the two must leave a batch this run paid for named by
    something, not a registry pointing at a record that is already gone."""
    _submit("batch-failed")
    order = []
    registry = _Registry(
        {"my_action": _entry("batch-failed", status=BatchStatus.FAILED, key="my_action")}
    )
    real_save = registry.save_batch_job
    registry.save_batch_job = lambda name, entry: (order.append("save"), real_save(name, entry))[1]

    service = BatchSubmissionService(
        task_preparator=MagicMock(),
        client_resolver=MagicMock(),
        context_manager=MagicMock(),
        registry_manager_factory=MagicMock(),
    )
    service._task_preparator.prepare_tasks.return_value = MagicMock(
        tasks=[{"target_id": "r1", "content": "x", "prompt": "p"}],
        context_map={},
        task_count=1,
        stats=MagicMock(total_filtered=0, total_skipped=0),
    )
    service._client_resolver.get_for_config.return_value = MagicMock(
        submit_batch=MagicMock(return_value=("batch-new", BatchStatus.SUBMITTED))
    )
    service._registry_manager_factory = lambda _name: registry

    from agent_actions.llm.batch.services import submission as sub

    original = sub.release_local_batch_record

    def _watched(batch_id):
        order.append("release")
        original(batch_id)

    sub.release_local_batch_record = _watched
    try:
        service.submit_batch_job(
            agent_config={"model_vendor": "agac-provider"},
            batch_name="my_action",
            data=[{"id": 1}],
            output_directory=str(project),
        )
    finally:
        sub.release_local_batch_record = original

    assert order == ["save", "release"]


def test_an_entry_no_model_will_read_survives_a_save(project, tmp_path):
    """The persisted blob is the only place an id lives. Rewriting it from the
    parsed cache erases whatever the parse dropped, and with it the last thing
    that could ever name — and so reclaim — that batch."""
    import json

    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

    stored = {
        "pages.json": {
            "batch_id": "b-good",
            "status": "completed",
            "timestamp": "t",
            "provider": "agac-provider",
        },
        "pages.json_bad_1": {
            "batch_id": "b-bad",
            "status": "completed",
            "provider": "agac-provider",
        },
    }
    written = {}
    backend = MagicMock()
    backend.load_metadata.return_value = json.dumps(stored)
    backend.save_metadata.side_effect = lambda key, raw: written.update(json.loads(raw))
    manager = BatchRegistryManager(backend, ACTION)

    manager.save_batch_job("other.json", _entry("b-new"))

    assert sorted(e["batch_id"] for e in written.values()) == ["b-bad", "b-good", "b-new"]


def test_a_batch_id_can_only_name_a_file_in_the_state_directory(project):
    """Every provider's ids reach release now, so one is no longer a string this
    client minted."""
    from agent_actions.llm.providers.local_batch_records import release_local_batch_record

    _submit("live")
    outside = project / "please-do-not.json"
    outside.write_text("{}")

    release_local_batch_record("../../please-do-not")

    assert outside.exists()
    assert _records(project) == ["live.json"]


def test_a_round_saved_over_its_own_key_loses_the_record_it_replaces(project):
    """A retried attempt number lands on the key its predecessor holds. The
    supersession loop skips that name, so only this branch reaches it."""
    for batch_id in ("batch-parent", "batch-round-a", "batch-round-b"):
        _submit(batch_id)
    manager = _Registry(
        {PARENT: _entry("batch-parent"), ROUND_1: _entry("batch-round-a", PARENT, 1)}
    )

    pr.register_recovery_batch(
        manager,
        ("batch-round-b", 1),
        PARENT,
        "agac-provider",
        RecoveryType.RETRY,
        1,
        state=RecoveryState(),
    )

    assert manager.get_batch_job(ROUND_1).batch_id == "batch-round-b"
    assert _records(project) == ["batch-parent.json", "batch-round-b.json"]


def test_a_round_records_its_successor_before_spending_the_one_it_replaces(project, monkeypatch):
    """Same rule as a resubmission: a crash in between must leave the successor
    registered, not a key pointing at a record that is already gone."""
    _submit("batch-round-a")
    order = []
    manager = _Registry({ROUND_1: _entry("batch-round-a", PARENT, 1)})
    real_save = manager.save_batch_job

    def _watched_save(name, entry, beside=None):
        order.append("save")
        real_save(name, entry, beside)

    manager.save_batch_job = _watched_save
    monkeypatch.setattr(pr, "release_local_batch_record", lambda batch_id: order.append("release"))

    pr.register_recovery_batch(
        manager,
        ("batch-round-b", 1),
        PARENT,
        "agac-provider",
        RecoveryType.RETRY,
        1,
        state=RecoveryState(),
    )

    assert order == ["save", "release"]


def _registry_over(stored):
    """A real BatchRegistryManager over a backend that just holds one blob."""
    import json

    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

    state = {"raw": json.dumps(stored)}
    backend = MagicMock()
    backend.load_metadata.side_effect = lambda _key: state["raw"]
    backend.save_metadata.side_effect = lambda _key, raw: state.update(raw=raw)
    return BatchRegistryManager(backend, ACTION), state


def _unreadable_entry(batch_id):
    return {
        "batch_id": batch_id,
        "status": "completed",
        "provider": "agac-provider",
    }


def test_an_unreadable_entry_still_says_which_batch_its_key_names(project):
    """An overwrite has to release what it displaces, and the parsed view of an
    unreadable entry is None — which would leave that record named by nothing."""
    manager, _state = _registry_over({"pages.json": _unreadable_entry("b-unreadable")})

    assert manager.get_batch_job("pages.json") is None
    assert manager.batch_id_at("pages.json") == "b-unreadable"


def test_saving_over_an_unreadable_entry_retires_it(project):
    """It occupied the key; the successor does now, and storage says so."""
    import json

    manager, state = _registry_over({"pages.json": _unreadable_entry("b-unreadable")})

    manager.save_batch_job("pages.json", _entry("b-new"))

    assert list(json.loads(state["raw"])) == ["pages.json"]
    assert json.loads(state["raw"])["pages.json"]["batch_id"] == "b-new"


def test_a_key_that_was_unreadable_names_its_successor(project):
    """The cache answers before the entries the load could not read — the factory
    keeps one manager per action, so a second save-over on this key would
    otherwise read the stale id and strand the first successor's record."""
    manager, _state = _registry_over({"pages.json": _unreadable_entry("b-unreadable")})

    manager.save_batch_job("pages.json", _entry("b-new"))

    assert manager.batch_id_at("pages.json") == "b-new"


def test_removing_an_unreadable_entry_really_removes_it(project):
    """`remove_batch_job` means the key is gone — a write that put it back would
    hand a spent attempt to the next run as if it were live."""
    import json

    manager, state = _registry_over(
        {
            "pages.json": _unreadable_entry("b-unreadable"),
            "other.json": {
                "batch_id": "b-good",
                "status": "completed",
                "timestamp": "t",
                "provider": "agac-provider",
            },
        }
    )

    assert manager.remove_batch_job("pages.json") is True

    manager.save_batch_job("third.json", _entry("b-third"))
    assert sorted(json.loads(state["raw"])) == ["other.json", "third.json"]


def test_a_reclaim_that_fails_says_so(project, monkeypatch):
    """The callers that are about to destroy the name need to hear it."""
    from agent_actions.llm.providers import local_batch_records

    _submit("live")
    assert local_batch_records.release_local_batch_record("live") is True

    _submit("stuck")
    monkeypatch.setattr(
        AgacBatchClient,
        "release_batch",
        classmethod(lambda cls, batch_id: (_ for _ in ()).throw(OSError("read-only .agac"))),
    )

    assert local_batch_records.release_local_batch_record("stuck") is False


def test_fresh_keeps_the_registry_when_a_record_would_not_go(project, monkeypatch):
    """Clearing the registry over a record that stayed strands that payload for
    good: the registry is the only thing naming it."""
    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
    from agent_actions.workflow.coordinator import AgentWorkflow

    _submit("stuck")
    monkeypatch.setattr(
        AgacBatchClient,
        "release_batch",
        classmethod(lambda cls, batch_id: (_ for _ in ()).throw(OSError("read-only .agac"))),
    )
    monkeypatch.setattr(
        BatchRegistryManager, "batch_ids", classmethod(lambda cls, backend, action: ["stuck"])
    )
    workflow = MagicMock(spec=AgentWorkflow)
    workflow.storage_backend = MagicMock()

    kept = AgentWorkflow._release_batch_records(workflow, ACTION)

    assert kept is False
    assert _records(project) == ["stuck.json"]


def test_fresh_clears_the_registry_once_the_records_are_gone(project, monkeypatch):
    from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager
    from agent_actions.workflow.coordinator import AgentWorkflow

    _submit("spent")
    monkeypatch.setattr(
        BatchRegistryManager, "batch_ids", classmethod(lambda cls, backend, action: ["spent"])
    )
    workflow = MagicMock(spec=AgentWorkflow)
    workflow.storage_backend = MagicMock()

    cleared = AgentWorkflow._release_batch_records(workflow, ACTION)

    assert cleared is True
    assert _records(project) == []


def test_a_batch_id_that_looks_like_a_pattern_takes_only_its_own(project):
    """The id becomes a glob for the temp sweep; unescaped, one batch's release
    reaches every other batch's half-written record."""
    from agent_actions.llm.providers.local_batch_records import release_local_batch_record

    state_dir = project / ".agac" / "batch_state"
    state_dir.mkdir(parents=True)
    for name in ("batch_1_aaaa.tmp", "batch_2_bbbb.tmp", "batch_[12]_cccc.tmp"):
        (state_dir / name).write_text("{}")

    release_local_batch_record("batch_[12]")

    assert _records(project) == ["batch_1_aaaa.tmp", "batch_2_bbbb.tmp"]


class TestAnOverwriteOverAnEntryNothingCanRead:
    """The unreadable case reaches the two save-over sites through a real
    registry, not the double above — whose `batch_id_at` and `get_batch_job`
    answer alike and so cannot tell the two apart.

    It is the live case, not a corner: the resubmission guard reads the key with
    `get_batch_job`, an unreadable entry answers None there too, so the guard
    falls through to a fresh submit and the overwrite is the only moment that
    key stops naming the old batch.
    """

    @staticmethod
    def _real_registry(key, batch_id):
        import json

        from agent_actions.llm.batch.infrastructure.registry import BatchRegistryManager

        state = {
            "raw": json.dumps(
                {
                    key: {
                        "batch_id": batch_id,
                        "status": "completed",
                        "provider": "agac-provider",
                    }
                }
            )
        }
        backend = MagicMock()
        backend.load_metadata.side_effect = lambda _key: state["raw"]
        backend.save_metadata.side_effect = lambda _key, raw: state.update(raw=raw)
        return BatchRegistryManager(backend, ACTION)

    def test_a_resubmission_releases_what_it_displaced(self, project, tmp_path):
        _submit("b-unreadable")
        registry = self._real_registry("my_action", "b-unreadable")
        service = BatchSubmissionService(
            task_preparator=MagicMock(),
            client_resolver=MagicMock(),
            context_manager=MagicMock(),
            registry_manager_factory=MagicMock(),
        )
        service._task_preparator.prepare_tasks.return_value = MagicMock(
            tasks=[{"target_id": "r1", "content": "x", "prompt": "p"}],
            context_map={},
            task_count=1,
            stats=MagicMock(total_filtered=0, total_skipped=0),
        )
        service._client_resolver.get_for_config.return_value = MagicMock(
            submit_batch=MagicMock(return_value=("b-new", BatchStatus.SUBMITTED))
        )
        service._registry_manager_factory = lambda _name: registry

        service.submit_batch_job(
            agent_config={"model_vendor": "agac-provider"},
            batch_name="my_action",
            data=[{"id": 1}],
            output_directory=str(tmp_path),
        )

        assert _records(project) == []

    def test_a_recovery_round_releases_what_it_displaced(self, project):
        _submit("b-unreadable")
        _submit("b-parent")
        registry = self._real_registry(ROUND_1, "b-unreadable")

        pr.register_recovery_batch(
            registry,
            ("b-new", 1),
            PARENT,
            "agac-provider",
            RecoveryType.RETRY,
            1,
            state=RecoveryState(),
        )

        assert _records(project) == ["b-parent.json"]
