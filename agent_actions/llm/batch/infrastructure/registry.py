"""Thread-safe batch registry with in-memory caching, backed by StorageBackend."""

import dataclasses
import json
import logging
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from agent_actions.errors.classification import mark_action_fatal
from agent_actions.llm.batch.core.batch_constants import BatchStatus, UnknownRecoveryState
from agent_actions.llm.batch.core.batch_models import BatchJobEntry, BatchRegistryStats
from agent_actions.logging.core.manager import fire_event
from agent_actions.logging.events.cache_events import (
    CacheHitEvent,
    CacheLoadEvent,
    CacheMissEvent,
    CacheUpdateEvent,
)

if TYPE_CHECKING:
    from agent_actions.storage.backend import StorageBackend

logger = logging.getLogger(__name__)


class BatchRegistryManager:
    """Thread-safe CRUD for batch registry with in-memory caching.

    Persists to StorageBackend metadata store under key
    ``{METADATA_KEY_PREFIX}{action_name}``.
    """

    METADATA_KEY_PREFIX = "batch_registry:"

    def __init__(self, storage_backend: "StorageBackend", action_name: str):
        self._backend = storage_backend
        self._action_name = action_name
        self._metadata_key = f"{self.METADATA_KEY_PREFIX}{action_name}"
        self._cache: dict[str, BatchJobEntry] | None = None
        self._unreadable: dict[str, Any] = {}
        self._batch_id_index: dict[str, str] | None = None
        self._lock = threading.Lock()
        logger.debug("Initialized BatchRegistryManager for action %s", action_name)

    @property
    def action_name(self) -> str:
        return self._action_name

    @classmethod
    def list_action_names(cls, storage_backend: "StorageBackend") -> list[str]:
        """Return the action names that have a batch registry in the given backend."""
        keys = storage_backend.list_metadata_prefix(cls.METADATA_KEY_PREFIX)
        return [k.removeprefix(cls.METADATA_KEY_PREFIX) for k in keys]

    def batch_id_at(self, file_name: str) -> str | None:
        """The batch id this key names, whether or not the entry parses.

        An overwrite has to release what it displaces, and `get_batch_job`
        answers None for an entry the load could not read — which would let the
        record of a batch nothing names any more sit there for good.

        "Could not read" here is the entry a field made unusable, which
        `_load_registry` keeps. An unknown recovery type is not
        one of those: that refuses the whole registry, so this raises with it.
        """
        with self._lock:
            entry = self._get_cache().get(file_name)
            if entry is not None:
                return entry.batch_id
            stored = self._unreadable.get(file_name)
            if isinstance(stored, dict):
                batch_id = stored.get("batch_id")
                if isinstance(batch_id, str):
                    return batch_id
            return None

    @classmethod
    def batch_ids(cls, storage_backend: "StorageBackend", action_name: str) -> list[str]:
        """Every batch id this action's registry names, read as stored.

        Not through ``BatchJobEntry``: an unknown recovery type refuses the whole
        registry and a spoiled entry is skipped, so a caller about to delete the
        registry would never learn the ids it was holding. Anything unreadable
        reads as no ids rather than an error — a registry nothing can read names
        no batch anything could reclaim.
        """
        return [entry["batch_id"] for entry in cls._stored_entries(storage_backend, action_name)]

    @classmethod
    def uncollected_batch_ids(
        cls, storage_backend: "StorageBackend", action_name: str
    ) -> list[str]:
        """The ids among ``batch_ids`` whose results nothing has written yet.

        Still out, or finished and waiting. One the provider failed or cancelled has
        no results to wait for.
        """
        ended = {BatchStatus.FAILED.value, BatchStatus.CANCELLED.value}
        return [
            entry["batch_id"]
            for entry in cls._stored_entries(storage_backend, action_name)
            if entry.get("collected_at") is None and entry.get("status") not in ended
        ]

    @classmethod
    def _stored_entries(cls, storage_backend: "StorageBackend", action_name: str) -> list[dict]:
        raw = storage_backend.load_metadata(cls.METADATA_KEY_PREFIX + action_name)
        if not isinstance(raw, str):
            return []
        try:
            stored = json.loads(raw)
        except json.JSONDecodeError as e:
            logger.error("Corrupted registry metadata for %s: %s", action_name, e)
            return []
        if not isinstance(stored, dict):
            return []
        return [
            entry
            for entry in stored.values()
            if isinstance(entry, dict) and isinstance(entry.get("batch_id"), str)
        ]

    # ============================================================
    # PUBLIC API - Thread-safe operations
    # ============================================================

    def save_batch_job(
        self, file_name: str, entry: BatchJobEntry, beside: Mapping[str, str] | None = None
    ) -> None:
        """Store *entry*, and the metadata rows of *beside* in the same transaction."""
        with self._lock:
            cache = self._get_cache()
            old = cache.get(file_name)
            if old and self._batch_id_index is not None and old.batch_id != entry.batch_id:
                self._batch_id_index.pop(old.batch_id, None)
            cache[file_name] = entry
            if self._batch_id_index is not None:
                self._batch_id_index[entry.batch_id] = file_name
            self._persist_registry(cache, beside)
            logger.info("Saved batch job %s for file %s", entry.batch_id, file_name)
            fire_event(CacheUpdateEvent(cache_type="batch_registry", key=file_name))

    def remove_batch_job(self, file_name: str) -> bool:
        with self._lock:
            cache = self._get_cache()
            unreadable = self._unreadable.pop(file_name, None)
            if file_name not in cache:
                if unreadable is not None:
                    self._persist_registry(cache)
                    logger.info("Removed unreadable batch job entry for %s", file_name)
                    return True
                return False
            old_entry = cache[file_name]
            if self._batch_id_index is not None and old_entry.batch_id in self._batch_id_index:
                del self._batch_id_index[old_entry.batch_id]
            del cache[file_name]
            self._persist_registry(cache)
            logger.info("Removed batch job entry for %s", file_name)
            return True

    def get_batch_job(self, file_name: str) -> BatchJobEntry | None:
        with self._lock:
            cache = self._get_cache()
            entry = cache.get(file_name)
            if entry is not None:
                fire_event(CacheHitEvent(cache_type="batch_registry", key=file_name))
            else:
                fire_event(
                    CacheMissEvent(
                        cache_type="batch_registry", key=file_name, reason="file_name not in cache"
                    )
                )
            return entry

    def get_batch_job_by_id(self, batch_id: str) -> BatchJobEntry | None:
        with self._lock:
            cache = self._get_cache()
            if self._batch_id_index is None:
                self._rebuild_batch_id_index()
            assert self._batch_id_index is not None
            file_name = self._batch_id_index.get(batch_id)
            if file_name and file_name in cache:
                fire_event(CacheHitEvent(cache_type="batch_registry", key=f"batch_id:{batch_id}"))
                return cache[file_name]
            fire_event(
                CacheMissEvent(
                    cache_type="batch_registry",
                    key=f"batch_id:{batch_id}",
                    reason="batch_id not found",
                )
            )
            return None

    def update_status(self, batch_id: str, new_status: str) -> bool:
        with self._lock:
            cache = self._get_cache()
            if self._batch_id_index is None:
                self._rebuild_batch_id_index()
            assert self._batch_id_index is not None
            file_name = self._batch_id_index.get(batch_id)
            if file_name and file_name in cache:
                updated_entry = dataclasses.replace(cache[file_name], status=new_status)
                cache[file_name] = updated_entry
                self._persist_registry(cache)
                logger.info("Updated batch %s status to %s", batch_id, new_status)
                return True
            logger.warning("Batch ID %s not found in registry", batch_id)
            return False

    def get_all_jobs(self) -> dict[str, BatchJobEntry]:
        with self._lock:
            return self._get_cache().copy()

    def get_registry_stats(self) -> BatchRegistryStats:
        with self._lock:
            cache = self._get_cache()
            stats = BatchRegistryStats(
                total_jobs=len(cache), completed=0, failed=0, in_progress=0, cancelled=0
            )
            for entry in cache.values():
                if entry.status == BatchStatus.COMPLETED:
                    stats.completed += 1
                elif entry.is_settled:
                    stats.settled += 1
                elif entry.status == BatchStatus.FAILED:
                    stats.failed += 1
                elif entry.status == BatchStatus.CANCELLED:
                    stats.cancelled += 1
                elif entry.is_in_flight:
                    stats.in_progress += 1
            return stats

    def get_overall_status(self) -> str:
        stats = self.get_registry_stats()
        return stats.overall_status

    def are_all_jobs_completed(self, check_provider: Callable[[str], str] | None = None) -> bool:
        with self._lock:
            cache = self._get_cache()

            if not cache:
                return True

            if check_provider:
                to_check = [
                    (file_name, entry)
                    for file_name, entry in cache.items()
                    if not entry.is_terminal
                ]
            else:
                to_check = []

            if not check_provider:
                return all(entry.is_terminal for entry in cache.values())

        updates: list[tuple[str, str]] = []
        for file_name, entry in to_check:
            try:
                actual_status = check_provider(entry.batch_id)
                if actual_status != entry.status:
                    updates.append((file_name, actual_status))
            except (OSError, ConnectionError) as e:
                logger.warning("Transient error checking status for %s: %s", entry.batch_id, e)
                return False

        with self._lock:
            if self._cache is None:
                raise RuntimeError(
                    "BatchRegistryManager._cache is None after modification; "
                    "cache was unexpectedly cleared during status checks"
                )
            cache_modified = False
            for file_name, new_status in updates:
                if file_name in self._cache:
                    current = self._cache[file_name]
                    if not current.is_terminal:
                        self._cache[file_name] = dataclasses.replace(current, status=new_status)
                        cache_modified = True

            if cache_modified:
                self._persist_registry(self._cache)

            return all(entry.is_terminal for entry in self._cache.values())

    def has_jobs(self) -> bool:
        """Return True if the registry has any jobs."""
        with self._lock:
            return bool(self._get_cache())

    def mark_collected(self, file_name: str, when: str | None = None) -> bool:
        """Record that this file's results have been written.

        Keyed on the file, not the batch id: a recovery round finalises under
        its own id, and the cleanup that follows removes that entry — so a
        stamp placed on it is discarded with it, leaving the parent, which is
        the entry that survives, reading as never collected.
        """
        with self._lock:
            cache = self._get_cache()
            if file_name not in cache:
                logger.warning("No registry entry for %s — cannot mark collected", file_name)
                return False
            stamp = when or datetime.now(UTC).isoformat()
            cache[file_name] = dataclasses.replace(cache[file_name], collected_at=stamp)
            self._persist_registry(cache)
            return True

    def has_uncollected_jobs(self) -> bool:
        """Whether any entry still owes results.

        Keyed on ``collected_at``, not on COMPLETED: ``are_all_jobs_completed``
        persists whatever a provider poll returned, so an entry reads COMPLETED
        from the moment the batch finishes — before anything is retrieved.
        Reading that as spent completes the action with none of its records and
        strands the batch, which nothing collects afterwards.

        An entry written before this field existed has no stamp and so reads as
        uncollected. That is the pre-existing behaviour and the safe direction:
        waiting on a finished batch costs a run, assuming a spent one loses it.
        """
        with self._lock:
            return any(entry.collected_at is None for entry in self._get_cache().values())

    # ============================================================
    # PRIVATE METHODS
    # ============================================================

    def _rebuild_batch_id_index(self) -> None:
        self._batch_id_index = {
            entry.batch_id: file_name for file_name, entry in (self._cache or {}).items()
        }

    def _ensure_cache_loaded(self) -> None:
        if self._cache is None:
            self._cache = self._load_registry()
            self._rebuild_batch_id_index()
        if self._cache is None:
            # The registry is the action's, not one file's.
            raise mark_action_fatal(RuntimeError("Cache initialization failed"))

    def _get_cache(self) -> dict[str, BatchJobEntry]:
        self._ensure_cache_loaded()
        if self._cache is None:
            raise RuntimeError(
                "BatchRegistryManager._cache is None after _ensure_cache_loaded(); "
                "cache initialization failed"
            )
        return self._cache

    def _load_registry(self) -> dict[str, BatchJobEntry]:
        raw = self._backend.load_metadata(self._metadata_key)
        if raw is None:
            fire_event(
                CacheLoadEvent(
                    cache_type="batch_registry", entries_loaded=0, source="backend (not found)"
                )
            )
            return {}

        try:
            raw_data = json.loads(raw)
        except json.JSONDecodeError as e:
            logger.error("Corrupted registry metadata for %s: %s", self._action_name, e)
            fire_event(
                CacheLoadEvent(
                    cache_type="batch_registry", entries_loaded=0, source="backend (corrupted)"
                )
            )
            return {}

        registry = {}
        for file_name, entry_dict in raw_data.items():
            try:
                registry[file_name] = BatchJobEntry.from_dict(entry_dict)
            except UnknownRecoveryState as e:
                # `agac batch` resolves an action by sweeping every registry, so a
                # refusal has to say which one to re-run.
                raise UnknownRecoveryState(
                    f"Batch registry entry '{file_name}' for action "
                    f"'{self._action_name}' cannot be read. {e}"
                ) from e
            except (TypeError, ValueError) as e:
                logger.warning("Invalid entry for %s in registry: %s", file_name, e)
                self._unreadable[file_name] = entry_dict
                continue

        logger.debug("Loaded %d entries from registry", len(registry))
        fire_event(
            CacheLoadEvent(
                cache_type="batch_registry", entries_loaded=len(registry), source="backend"
            )
        )
        return registry

    def _persist_registry(
        self, registry: dict[str, BatchJobEntry], beside: Mapping[str, str] | None = None
    ) -> None:
        # Entries the load could not read are written back as they came. Dropping
        # one here would erase the only record of a batch id, and the id is what
        # anything reclaiming that batch's payload has to go on. A parsed entry
        # under the same key supersedes it, which is what saving over one means.
        raw_data = dict(self._unreadable)
        raw_data.update({file_name: entry.to_dict() for file_name, entry in registry.items()})
        text = json.dumps(raw_data, ensure_ascii=False)
        if beside:
            self._backend.save_metadata_rows({self._metadata_key: text, **beside})
        else:
            self._backend.save_metadata(self._metadata_key, text)
        logger.debug(
            "Registry persisted for action %s (%d entries)", self._action_name, len(registry)
        )
