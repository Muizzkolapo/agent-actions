"""Version output correlation for parallel map-reduce patterns."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agent_actions.errors import AgentActionsError, ConfigurationError, DataValidationError
from agent_actions.logging.diagnostics import DIAGNOSTIC
from agent_actions.record.state import CASCADE_BLOCKING_VALUES
from agent_actions.utils.content import get_existing_content
from agent_actions.utils.limits import forget_slice_observation
from agent_actions.workflow.managers.output import AllVersionsFilteredError
from agent_actions.workflow.merge import (
    consumed_into_another,
    merge_branch_records,
    rows_folded_into,
)

if TYPE_CHECKING:
    from agent_actions.storage.backend import StorageBackend

logger = logging.getLogger(__name__)

_CORRELATION_KEYS = frozenset({"_correlation_sources", "_missing_iterations"})


class CorrelatedInput(Mapping[str, list[dict[str, Any]]]):
    """A version merge's input by file path, correlated each time a file is looked up.

    Holds no rows, so the walk holds one file's merged input at a time.
    """

    def __init__(
        self,
        paths: Iterable[str],
        correlate: Callable[[str], list[dict[str, Any]]],
    ) -> None:
        self._paths = tuple(sorted(paths))
        self._known = frozenset(self._paths)
        self._correlate = correlate

    def __getitem__(self, path: str) -> list[dict[str, Any]]:
        if path not in self._known:
            raise KeyError(path)
        return self._correlate(path)

    def __contains__(self, path: object) -> bool:
        return path in self._known

    def __iter__(self) -> Iterator[str]:
        return iter(self._paths)

    def __len__(self) -> int:
        return len(self._paths)


def _correlation_failed(
    agent_name: str, version_sources: list[str], error: Exception
) -> ConfigurationError:
    """A raw backend or OS fault, as a clean, loud error naming the merge."""
    return ConfigurationError(
        f"Version correlation failed for '{agent_name}' from sources {version_sources}: {error}",
        context={"action_name": agent_name, "version_sources": version_sources},
    )


class VersionOutputCorrelator:
    """Correlates outputs from parallel version executions for downstream consumption."""

    def __init__(
        self,
        agent_folder: Path,
        storage_backend: StorageBackend | None = None,
    ):
        self.agent_folder = agent_folder
        self.storage_backend = storage_backend
        # Per file, the source records whose versions were merged apart (see below).
        self.split_records: dict[str, list[str]] = {}

    def detect_explicit_version_consumption(
        self, execution_order: list[str], agent_configs: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        """Return map of agent names to their version consumption configurations."""
        version_consumption_map = {}
        version_groups: dict[str, list[str]] = {}
        for agent_name in execution_order:
            if "_" in agent_name and agent_name.count("_") >= 1:
                parts = agent_name.rsplit("_", 1)
                if len(parts) == 2:
                    base_name, suffix = parts
                    if suffix.isdigit():
                        if base_name not in version_groups:
                            version_groups[base_name] = []
                        version_groups[base_name].append(agent_name)
        for agent_name in execution_order:
            agent_config = agent_configs.get(agent_name, {})
            version_consumption_config = agent_config.get("version_consumption_config")
            if version_consumption_config:
                source_base_name = version_consumption_config.get("source")
                pattern = version_consumption_config.get("pattern", "merge")
                version_agents = version_groups.get(source_base_name, [])
                if version_agents:
                    version_consumption_map[agent_name] = {
                        "source_base_name": source_base_name,
                        "pattern": pattern,
                        "version_agents": version_agents,
                    }
                else:
                    logger.warning(
                        "Agent '%s' consumes version '%s' but no version agents found",
                        agent_name,
                        source_base_name,
                    )
        return version_consumption_map

    def _read_version_file(
        self, version_agent: str, relative_path: str, lost: list[str]
    ) -> list[dict[str, Any]] | None:
        """One version's rows of *relative_path*, dropped from the store's cache; None if gone."""
        assert self.storage_backend is not None
        try:
            rows = self.storage_backend.read_target(version_agent, relative_path)
        except FileNotFoundError:
            lost.append(relative_path)
            logger.warning(
                "Target %s/%s listed but not found (possible TOCTOU race) — skipping",
                version_agent,
                relative_path,
                extra=DIAGNOSTIC,
            )
            return None
        finally:
            self.storage_backend.forget_reconstructed(version_agent, relative_path)
        for record in rows:
            record["_source_file"] = relative_path
        return rows

    def _versions_of_file(
        self, relative_path: str, version_agents: list[str], lost: list[str]
    ) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
        """Each version's rows of one file where it holds any, and the versions whose read found
        it."""
        outputs: dict[str, list[dict[str, Any]]] = {}
        found: list[str] = []
        for version_agent in version_agents:
            rows = self._read_version_file(version_agent, relative_path, lost)
            if rows is None:
                continue
            found.append(version_agent)
            if rows:
                outputs[version_agent] = rows
        return outputs, found

    def _correlate_file(
        self, file_version_outputs: dict[str, list[dict[str, Any]]], *, warn_of_folds: bool
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """One file's merged records, and the source records merged apart in it."""
        records = self._correlate_by_source_record(
            file_version_outputs, warn_of_folds=warn_of_folds
        )
        split = _split_across_ids(records)
        merged = [
            {k: v for k, v in record.items() if k not in _CORRELATION_KEYS} for record in records
        ]
        return merged, split

    def prepare_correlated_input(
        self,
        agent_name: str,
        version_sources: list[str],
        _current_idx: int,
        *,
        repairing: bool = False,
        besides_versions: Sequence[str] = (),
    ) -> CorrelatedInput:
        """Return the merged input of each file a version source lists, by its path.

        Handed to the consumer's walk rather than stored: the consumer's own target
        holds its answers, which a run carries records from. Correlation pairs rows
        within one file, so each file is read and correlated here to check it, then
        again when the walk asks for it; no rows are held between. Raises
        AllVersionsFilteredError when every version source produced zero records
        (nothing to merge — the caller cascade-skips), ConfigurationError on a
        storage fault, or DataValidationError when a version record cannot be aligned.
        """
        try:
            if self.storage_backend is None:
                logger.warning(
                    "No storage backend configured — cannot load version outputs for %s",
                    version_sources,
                )
                raise AllVersionsFilteredError(agent_name, version_sources)
            listed: dict[str, list[str]] = {}
            for version_agent in version_sources:
                for relative_path in self.storage_backend.list_target_files(version_agent):
                    listed.setdefault(relative_path, []).append(version_agent)
            lost: list[str] = []
            found: dict[str, list[str]] = {}
            holding: set[str] = set()
            split_records: dict[str, list[str]] = {}
            for relative_path in sorted(listed):
                outputs, found[relative_path] = self._versions_of_file(
                    relative_path, listed[relative_path], lost
                )
                holding.update(outputs)
                merged, split = self._correlate_file(outputs, warn_of_folds=True)
                if split:
                    split_records[relative_path] = split
                # Let go before the next file is read, not when its rows replace these.
                del outputs, merged
            if lost:
                # A source that vanished between listing and reading is skipped
                # rather than raised, so the correlated input the consumer then
                # walks is already short and its slice never sees the records.
                forget_slice_observation(self.storage_backend, agent_name)
            if not holding:
                raise AllVersionsFilteredError(agent_name, version_sources)

            self.split_records = split_records
            if self.split_records:
                _warn_of_versions_merged_apart(agent_name, version_sources, self.split_records)
            # A repair touches only the records it named, and a version file lost on
            # the way may hold a record this pass did not see: then only the records the
            # gone files held go, as after a walk that lost a file.
            self._forget_files_no_version_holds(
                agent_name,
                version_sources,
                besides_versions,
                judge_by_the_input=not (repairing or lost),
            )
            # A version that holds no row in any file names no file of the input.
            versions_of = {
                path: kept
                for path, versions in found.items()
                if (kept := [version for version in versions if version in holding])
            }
            return CorrelatedInput(
                versions_of,
                lambda path: self._correlated_file(agent_name, path, versions_of[path]),
            )
        except (AllVersionsFilteredError, AgentActionsError):
            raise
        except Exception as e:
            raise _correlation_failed(agent_name, version_sources, e) from e

    def _correlated_file(
        self, agent_name: str, relative_path: str, version_agents: list[str]
    ) -> list[dict[str, Any]]:
        """The merged input of one file, read again from each version that holds it."""
        try:
            lost: list[str] = []
            outputs, _found = self._versions_of_file(relative_path, version_agents, lost)
            if lost:
                forget_slice_observation(self.storage_backend, agent_name)
            # The check pass warned of each record a version folded away.
            merged, _split = self._correlate_file(outputs, warn_of_folds=False)
            return merged
        except AgentActionsError:
            raise
        except Exception as e:
            raise _correlation_failed(agent_name, version_agents, e) from e

    def _forget_files_no_version_holds(
        self,
        agent_name: str,
        version_sources: list[str],
        besides_versions: Sequence[str] = (),
        *,
        judge_by_the_input: bool = False,
    ) -> None:
        """Delete the merge's stored files that no version source lists: their input is gone.

        Under a file limit and a repair too, where the walk does not delete what its
        input no longer holds: every version file is listed, so a file none lists is
        gone, not unopened. The records those files held lose their dispositions and
        checkpoints too, and with *judge_by_the_input* every record of the merge no longer
        in its versions or in the dependencies read beside them (*besides_versions*), whose
        rows a merged record takes its identity from. A failure only warns.
        """
        from agent_actions.workflow.runner_file_processing import forget_files_of_inputs_gone

        backend = self.storage_backend
        if backend is None:
            return
        try:
            listed = {
                name for source in version_sources for name in backend.list_target_files(source)
            }
            gone = [name for name in backend.list_target_files(agent_name) if name not in listed]
            if gone:
                inputs = (
                    self._identities_of([*version_sources, *besides_versions])
                    if judge_by_the_input
                    else None
                )
                forget_files_of_inputs_gone(
                    backend, agent_name, gone, forget_their_records=True, inputs=inputs
                )
        except Exception as e:
            logger.warning(
                "Could not delete what '%s' stores for input that is gone: %s", agent_name, e
            )

    def _identities_of(self, sources: list[str]) -> set[str] | None:
        """Every record the stored rows of *sources* hold; None when one cannot be read."""
        backend = self.storage_backend
        if backend is None:
            return None
        try:
            return {
                guid
                for source in sources
                for identity in backend.target_row_identities(source)
                for guid in identity
                if guid
            }
        except Exception as e:
            logger.warning(
                "Could not read the input of the merge, so only the records of the files "
                "that are gone lose their dispositions: %s",
                e,
            )
            return None

    def _build_correlation_groups(
        self, version_outputs: dict[str, list[dict[str, Any]]]
    ) -> defaultdict:
        """Build correlation groups from version outputs."""
        correlation_groups: defaultdict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for version_agent, outputs in version_outputs.items():
            for record in outputs:
                record_copy = {k: v for k, v in record.items() if k != "_source_file"}
                correlation_key = record_copy.get("version_correlation_id")
                if not correlation_key:
                    source_guid = record_copy.get("source_guid", "unknown")
                    raise DataValidationError(
                        f"Could not align versions for source record '{source_guid}': "
                        f"version '{version_agent}' produced a record with no "
                        f"version_correlation_id. All N parallel versions of a source "
                        f"record must share one id before a merge consumer can group them.",
                        {
                            "source_guid": source_guid,
                            "version_agent": version_agent,
                            "operation": "correlate_version_outputs",
                        },
                    )
                correlation_groups[correlation_key][version_agent] = record_copy
        return correlation_groups

    def _create_merged_record(
        self,
        agent_records: dict[str, dict[str, Any]],
        version_outputs: dict[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        """Create a merged record from agent records."""
        # The base gives the merged record its state: one that failed would stop the consumer
        # for a record that the other versions answered.
        agent_records = dict(
            sorted(
                agent_records.items(),
                key=lambda item: item[1].get("_state") in CASCADE_BLOCKING_VALUES,
            )
        )
        base_record = next(iter(agent_records.values()))

        if base_record.get("source_guid") is None:
            logger.warning(
                "Missing 'source_guid' in base record during version output correlation; "
                "merged record will have source_guid=None",
                extra=DIAGNOSTIC,
            )

        # Version-specific invariant: every record must have its own namespace.
        # merge_branch_records warns and skips; version merge requires strict enforcement.
        for agent_name, record in agent_records.items():
            content = get_existing_content(record)
            if agent_name not in content:
                raise DataValidationError(
                    f"Version record missing own namespace '{agent_name}' in content",
                    {"agent_name": agent_name, "content_keys": list(content.keys())},
                )

        merged_record = merge_branch_records(agent_records)
        merged_record["_correlation_sources"] = list(agent_records.keys())

        all_expected_versions = set(version_outputs.keys())
        present_versions = set(agent_records.keys())
        missing_versions = all_expected_versions - present_versions
        if missing_versions:
            merged_record["_missing_iterations"] = list(missing_versions)
        return merged_record

    def _correlate_by_source_record(
        self, version_outputs: dict[str, list[dict[str, Any]]], *, warn_of_folds: bool = True
    ) -> list[dict[str, Any]]:
        """Correlate version outputs by source record ID using merge pattern."""
        correlation_groups = self._build_correlation_groups(version_outputs)
        # A version's own folds only: one made above it is every version's, and a record a
        # version lacks below it was filtered or dropped there, not folded.
        folded_into = {
            version: rows_folded_into(rows, by={version, version.rsplit("_", 1)[0]})
            for version, rows in version_outputs.items()
        }
        correlated_records = []
        for agent_records in correlation_groups.values():
            if agent_records:
                merged_record = self._create_merged_record(agent_records, version_outputs)
                correlated_records.append(
                    _left_for_the_version_that_folded_it(
                        merged_record, agent_records, folded_into, warn=warn_of_folds
                    )
                )
        return correlated_records


def _split_across_ids(records: list[dict[str, Any]]) -> list[str]:
    """Source records merged short of a version while another merged record holds it.

    Each version of a source record carries the same correlation id, so its versions
    merge into one record. Ids minted by an earlier agac took the project's path in,
    and a version answered again from another path took another id: the record is
    then merged twice, each half short of the versions the other holds.
    """
    short: defaultdict[str, list[set[str]]] = defaultdict(list)
    for record in records:
        guid = record.get("source_guid")
        if guid and record.get("_missing_iterations"):
            short[str(guid)].append(set(record.get("_correlation_sources") or ()))
    return sorted(
        guid
        for guid, halves in short.items()
        if len(halves) > 1 and sum(len(h) for h in halves) == len(set().union(*halves))
    )


def _warn_of_versions_merged_apart(
    agent_name: str, version_sources: list[str], split: dict[str, list[str]]
) -> None:
    """Name the records whose versions were merged apart, and the rerun that joins them."""
    guids = sorted({guid for guids in split.values() for guid in guids})
    base = version_sources[0].rsplit("_", 1)[0] if version_sources else agent_name
    shown = ", ".join(guids[:3]) + (f" (and {len(guids) - 3} more)" if len(guids) > 3 else "")
    logger.warning(
        "Version merge '%s': the versions of %d source record(s) carry different "
        "correlation ids, so each was merged in parts short of a version: %s. Ids from "
        "an earlier agac depended on the project's path. Run `agac run --rerun %s` to "
        "answer every version under one id.",
        agent_name,
        len(guids),
        shown,
        base,
    )


def _left_for_the_version_that_folded_it(
    merged: dict[str, Any],
    agent_records: dict[str, dict[str, Any]],
    folded_into: dict[str, dict[str, tuple[str, dict[str, Any]]]],
    *,
    warn: bool = True,
) -> dict[str, Any]:
    """*merged* blocked when a version holding no record of it folded it into another row.

    As a fan-in leaves such a record (``merge_fan_in``), so the merge action leaves it
    unprocessed with reason ``consumed_into_another_record`` rather than run it without
    that version's output.
    """
    if merged.get("_state") in CASCADE_BLOCKING_VALUES:
        return merged
    guids = sorted({str(r["source_guid"]) for r in agent_records.values() if r.get("source_guid")})
    for version in sorted(folded_into.keys() - agent_records.keys()):
        for guid in guids:
            if guid in folded_into[version]:
                action, row = folded_into[version][guid]
                if warn:
                    logger.warning(
                        "Version merge: record %s was consumed into another record's output (%s) "
                        "by '%s', which holds no record of it; it is left unprocessed here with "
                        "reason consumed_into_another_record",
                        guid,
                        row.get("source_guid"),
                        action,
                    )
                return consumed_into_another(merged, action=action, row=row)
    return merged


__all__ = ["CorrelatedInput", "VersionOutputCorrelator"]
