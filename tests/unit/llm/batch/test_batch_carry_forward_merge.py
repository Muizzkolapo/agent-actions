"""Tests for batch carry-forward merge at retrieve time.

Tests cover: parent spec items 6, 17 (cleanup part).
What is carried is every row of the file being written that the batch did not
answer for — the rows exist and the output is replaced whole, so a row left out
is a row deleted. Their dispositions do not enter into it, and neither do the
action's other files: these rows go straight into this one.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

_sentinel = object()
if sys.modules.get("agent_actions.workflow.pipeline_file_mode", _sentinel) is _sentinel:
    sys.modules["agent_actions.workflow.pipeline_file_mode"] = MagicMock()

# Imported only once the module stub above is in place.
from agent_actions.errors import ConfigurationError  # noqa: E402
from agent_actions.llm.batch.services.processing import BatchProcessingService  # noqa: E402


def _make_service(
    *,
    storage_backend: Any | None = None,
    action_name: str = "test_action",
) -> BatchProcessingService:
    return BatchProcessingService(
        client_resolver=MagicMock(),
        context_manager=MagicMock(),
        result_processor=MagicMock(),
        registry_manager_factory=MagicMock(),
        workflow_name=action_name,
        storage_backend=storage_backend,
    )


def _mock_backend(
    target_files: list[str] | None = None,
    prior_output: dict[str, list[dict]] | None = None,
) -> MagicMock:
    backend = MagicMock()
    backend.list_target_files.return_value = target_files or []

    def read_target(action_name: str, rel_path: str) -> list[dict]:
        if prior_output and rel_path in prior_output:
            return prior_output[rel_path]
        raise FileNotFoundError(f"No file: {rel_path}")

    backend.read_target_for_rewrite.side_effect = read_target
    return backend


class TestMergeCarryForward:
    """Spec test 6: carry-forward records merged into batch output."""

    def test_carry_forward_merged_into_output(self):
        """9 carry-forward + 1 batch-processed -> 10 in output."""
        prior_records = [
            {"source_guid": f"r{i}", "score_quality": {"score": 0.9}} for i in range(9)
        ]
        backend = _mock_backend(
            target_files=["data.json"],
            prior_output={"data.json": prior_records},
        )
        service = _make_service(storage_backend=backend)

        batch_output = [{"source_guid": "r9", "score_quality": {"score": 0.7}}]
        result = service._merge_carry_forward("test_action", batch_output, "data.json")

        assert len(result) == 10
        assert result[-1]["source_guid"] == "r9"
        guids = {r["source_guid"] for r in result}
        assert guids == {f"r{i}" for i in range(10)}

    def test_no_stored_rows_returns_unchanged(self):
        """The action holds no rows of its own -> nothing to carry."""
        backend = _mock_backend()
        service = _make_service(storage_backend=backend)

        batch_output = [{"source_guid": "r0"}]
        result = service._merge_carry_forward("test_action", batch_output, "data.json")
        assert result == batch_output

    def test_carry_forward_records_have_prior_run_data(self):
        """Carry-forward records contain the action's prior output data."""
        prior_records = [
            {"source_guid": "r0", "enriched_ns": {"key": "value"}, "lineage": {"parent": "abc"}}
        ]
        backend = _mock_backend(
            target_files=["data.json"],
            prior_output={"data.json": prior_records},
        )
        service = _make_service(storage_backend=backend)

        result = service._merge_carry_forward("test_action", [], "data.json")

        assert len(result) == 1
        assert result[0]["enriched_ns"] == {"key": "value"}
        assert result[0]["lineage"] == {"parent": "abc"}


class TestCarryForwardEdgeCases:
    def test_unreadable_prior_output_is_not_a_crash(self):
        """The file being written has no stored rows yet -> nothing to carry."""
        backend = _mock_backend(target_files=["data1.json"], prior_output={})
        service = _make_service(storage_backend=backend)

        result = service._merge_carry_forward("test_action", [{"source_guid": "r9"}], "data1.json")

        assert result == [{"source_guid": "r9"}]

    def test_a_duplicate_identity_elsewhere_is_not_carried_twice(self):
        """The shape the real store was left in: a second file holding the first's
        identities. Narrowing only which identities to carry is not enough — the
        rows must be fetched from the file being written, or the duplicate in the
        other file is appended beside the real one.
        """
        backend = _mock_backend(
            target_files=["a.json", "b.json"],
            prior_output={
                "a.json": [{"source_guid": "a0"}, {"source_guid": "a1", "from": "a"}],
                "b.json": [{"source_guid": "a1", "from": "b"}],
            },
        )
        service = _make_service(storage_backend=backend)

        result = service._merge_carry_forward("test_action", [{"source_guid": "a0"}], "a.json")

        assert [r["source_guid"] for r in result] == ["a0", "a1"], (
            f"the duplicate in b.json was carried into a.json as well: {result}"
        )
        assert result[1]["from"] == "a", "the row came from the wrong file"

    def test_another_file_s_rows_are_not_pulled_in(self):
        """The defect this rule exists to stop: rows are handed straight to the
        write, so reading a file other than the one being written puts that
        file's records into this one."""
        backend = _mock_backend(
            target_files=["a.json", "b.json"],
            prior_output={
                "a.json": [{"source_guid": "a0"}, {"source_guid": "a1"}],
                "b.json": [{"source_guid": "b0"}],
            },
        )
        service = _make_service(storage_backend=backend)

        result = service._merge_carry_forward("test_action", [{"source_guid": "a0"}], "a.json")

        assert [r["source_guid"] for r in result] == ["a0", "a1"], (
            "b.json's rows were written into a.json"
        )

    def test_overlap_deduplication(self):
        """Overlapping GUIDs between batch and carry-forward -> deduplicated."""
        prior_records = [
            {"source_guid": "r0", "data": "old"},
            {"source_guid": "r1", "data": "old"},
        ]
        backend = _mock_backend(
            target_files=["data.json"],
            prior_output={"data.json": prior_records},
        )
        service = _make_service(storage_backend=backend)

        batch_output = [{"source_guid": "r0", "data": "new"}]
        result = service._merge_carry_forward("test_action", batch_output, "data.json")

        assert len(result) == 2
        r0s = [r for r in result if r["source_guid"] == "r0"]
        assert len(r0s) == 1
        assert r0s[0]["data"] == "new"

    def test_a_non_terminal_row_is_carried(self):
        """The half a terminal-disposition rule gets wrong. `failed` is not a
        terminal disposition, so a rule reading dispositions drops this row and
        leaves its disposition naming a record with no data."""
        backend = _mock_backend(
            target_files=["data.json"],
            prior_output={"data.json": [{"source_guid": "r0", "data": "kept"}]},
        )
        service = _make_service(storage_backend=backend)

        result = service._merge_carry_forward("test_action", [{"source_guid": "r1"}], "data.json")

        assert [r["source_guid"] for r in result] == ["r0", "r1"]
        backend.get_terminal_record_ids.assert_not_called()

    def test_a_corrupt_store_is_not_swallowed_into_row_loss(self):
        """`read_target_for_rewrite` reconstructs and lifecycle-validates, and raises
        on a store it cannot read — the loud "delete agent_io/target/ and re-run"
        error. Catching that and returning the batch's answers hands them to a write
        that replaces the file, so every row the batch did not answer for is deleted,
        reported at debug. The error has to reach the caller."""
        backend = MagicMock()
        backend.read_target_for_rewrite.side_effect = ConfigurationError("corrupt store")
        service = _make_service(storage_backend=backend)

        with pytest.raises(ConfigurationError):
            service._merge_carry_forward("test_action", [{"source_guid": "a0"}], "a.json")

    def test_no_storage_backend_returns_unchanged(self):
        """No storage backend -> output unchanged."""
        service = _make_service(storage_backend=None)

        batch_output = [{"source_guid": "r1"}]
        result = service._merge_carry_forward("test_action", batch_output, "data.json")
        assert result == batch_output


class TestAStoredRowIsNotResurrectedBesideItsReplacement:
    """An expansion mints ``uuid4`` per child, so a re-run's rows never carry the
    identities the last run's did, and subtraction by identity hands the replaced
    rows to a write already given their replacements.

    Reachable without an interrupted write: a prompt, schema, guard, model or limit
    change clears the action's dispositions (``executor.py``'s reset-to-pending), so
    every input is submitted again with its previous rows still stored. Online drops
    them — a producer being reprocessed carries nothing (1083).
    """

    @staticmethod
    def _backend(stored: list[dict]) -> MagicMock:
        return _mock_backend(target_files=["data.json"], prior_output={"data.json": stored})

    def test_a_replaced_expansion_row_is_not_carried(self):
        service = _make_service(
            storage_backend=self._backend(
                [
                    {"source_guid": "m0", "producer_source_guids": ["i0"], "gen": "old"},
                    {"source_guid": "m1", "producer_source_guids": ["i0"], "gen": "old"},
                ]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                },
                {
                    "source_guid": "n1",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                },
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["n0", "n1"], (
            f"the previous generation was merged back beside its replacement: {result}"
        )
        assert {r["gen"] for r in result} == {"new"}

    def test_a_row_whose_producer_this_run_did_not_touch_is_still_carried(self):
        """The other half, and the reason this is a subtraction and not a purge: a
        run narrowed to one input still holds rows for every other."""
        service = _make_service(
            storage_backend=self._backend(
                [
                    {"source_guid": "m0", "producer_source_guids": ["i0"], "gen": "old"},
                    {"source_guid": "m1", "producer_source_guids": ["i1"], "gen": "old"},
                ]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                }
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["n0", "m1"]

    def test_a_row_naming_no_producer_is_still_carried(self):
        """A row that carries its input's own identity, or one a tool invented, names
        no producer. Nothing about this run answers for it, so it stays."""
        service = _make_service(
            storage_backend=self._backend(
                [{"source_guid": "m0", "gen": "old"}, {"source_guid": "invented", "gen": "old"}]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                }
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["m0", "invented", "n0"]

    def test_a_row_only_partly_reprocessed_is_still_carried(self):
        """A collapse names every input it consumed. With one of them reprocessed and
        the other not, the row is neither answered for nor reproducible — dropping it
        loses the untouched input's content, so it is carried and the duplicate is
        accepted. Same refusal to guess as ``build_carry_forward``'s straddle rule."""
        service = _make_service(
            storage_backend=self._backend(
                [{"source_guid": "m0", "producer_source_guids": ["i0", "i1"], "gen": "old"}]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                }
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["m0", "n0"]

    def test_an_expansion_that_returns_one_row_this_run_replaces_the_pair(self):
        """Which field names the input turns on the row count: one row out keeps the
        input's own guid and names no producer. An action that expanded last run and
        did not this one is the same resurrection, reached from the other side."""
        service = _make_service(
            storage_backend=self._backend(
                [
                    {"source_guid": "m0", "producer_source_guids": ["i0"], "gen": "old"},
                    {"source_guid": "m1", "producer_source_guids": ["i0"], "gen": "old"},
                ]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [{"source_guid": "i0", "gen": "new", "_state": "processed"}],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["i0"]

    def test_a_row_the_batch_expanded_this_run_is_replaced_by_its_children(self):
        """And the crossing in the other direction: the stored row carries the input's
        own identity, which the output now names only as a producer."""
        service = _make_service(
            storage_backend=self._backend([{"source_guid": "i0", "gen": "old"}])
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                },
                {
                    "source_guid": "n1",
                    "producer_source_guids": ["i0"],
                    "gen": "new",
                    "_state": "processed",
                },
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["n0", "n1"]

    def test_an_identity_with_a_row_this_run_cannot_account_for_is_kept(self):
        """Byte-identical records share a source_guid, so an action can hold several
        rows under one and they need not share producers. Answering for the identity
        on one row's account deletes the others' content.

        Only the identity's survival is pinned. Which of its rows comes back is
        ``build_carry_forward``'s last-wins rule and 615's question, not this one —
        see the test below, which pins that rather than leaving it to fixture order.
        """
        stale = {"source_guid": "t0", "producer_source_guids": ["i0"], "gen": "stale"}
        kept = {"source_guid": "t0", "gen": "kept"}
        batch = [
            {
                "source_guid": "n0",
                "producer_source_guids": ["i0"],
                "gen": "new",
                "_state": "processed",
            }
        ]

        for order in ([stale, kept], [kept, stale]):
            service = _make_service(storage_backend=self._backend(list(order)))

            result = service._merge_carry_forward("test_action", batch, "data.json")

            assert [r["source_guid"] for r in result] == ["t0", "n0"], (
                f"the identity was dropped on one row's account: {order}"
            )

    def test_which_row_of_a_shared_identity_survives_is_the_stored_order(self):
        """Pinned so the rule above is read as scoped, not as luck. ``build_carry_forward``
        keeps the last row per identity; this method does not change that."""
        rows = [
            {"source_guid": "t0", "producer_source_guids": ["i0"], "gen": "first"},
            {"source_guid": "t0", "gen": "second"},
        ]
        batch = [{"source_guid": "n0", "producer_source_guids": ["i0"]}]

        forward = _make_service(storage_backend=self._backend(list(rows)))
        backward = _make_service(storage_backend=self._backend(list(reversed(rows))))

        assert (
            forward._merge_carry_forward("test_action", batch, "data.json")[0]["gen"] == "second"
        )
        assert (
            backward._merge_carry_forward("test_action", batch, "data.json")[0]["gen"] == "first"
        )

    def test_an_input_the_batch_carried_but_did_not_answer_for_keeps_its_row(self):
        """`producer_source_guids` is the consumed set MINUS the row's own guid, so a
        row that kept an input's identity does not name it. Reading only the producers
        calls such a row answered for when this run replaced its other inputs and not
        it — and deletes the content its own identity accounts for."""
        service = _make_service(
            storage_backend=self._backend(
                [{"source_guid": "in0", "producer_source_guids": ["in1", "in2"], "gen": "TOTAL"}]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {"source_guid": "in1", "gen": "new", "_state": "processed"},
                {"source_guid": "in2", "gen": "new", "_state": "processed"},
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["in0", "in1", "in2"]
        assert result[0]["gen"] == "TOTAL", "the row's own content was deleted"

    def test_a_row_naming_a_producer_this_run_left_alone_keeps_both(self):
        """The identity being named is not enough on its own: the row also holds what
        its other producers gave it, and this run answered for only one of them."""
        service = _make_service(
            storage_backend=self._backend(
                [{"source_guid": "p0", "producer_source_guids": ["i0", "i9"], "gen": "old"}]
            )
        )

        result = service._merge_carry_forward(
            "test_action",
            [
                {
                    "source_guid": "n0",
                    "producer_source_guids": ["p0", "i0"],
                    "gen": "new",
                    "_state": "processed",
                }
            ],
            "data.json",
        )

        assert [r["source_guid"] for r in result] == ["p0", "n0"], "i9's content was deleted"


class TestRowsWithNoSourceGuid:
    """A record refused for arriving without a source_guid leaves a failed row no identity
    matches (1299). A repair records no inputs and cannot name that record."""

    REFUSED = {"source_guid": None, "target_id": "t-n1", "_state": "failed"}

    def _merge(self, produced: list[dict], *, batch_inputs: tuple[str, ...] = ()) -> list[dict]:
        stored = [
            {"source_guid": "r1", "_state": "processed"},
            dict(self.REFUSED),
            {"source_guid": "r2", "_state": "processed"},
        ]
        backend = _mock_backend(target_files=["data.json"], prior_output={"data.json": stored})
        return _make_service(storage_backend=backend)._merge_carry_forward(
            "test_action", produced, "data.json", batch_inputs=batch_inputs
        )

    def test_a_repair_of_another_record_keeps_it(self):
        result = self._merge([{"source_guid": "r1", "_state": "processed", "new": True}])

        assert [row.get("source_guid") for row in result] == ["r1", "r2", None]
        assert result[-1] == self.REFUSED

    def test_a_repair_that_answers_every_other_record_keeps_it(self):
        produced = [{"source_guid": g, "_state": "processed"} for g in ("r1", "r2")]

        assert [row.get("source_guid") for row in self._merge(produced)] == ["r1", "r2", None]

    def test_a_run_that_refuses_such_a_record_itself_keeps_only_its_own_row(self):
        own = {"source_guid": None, "target_id": "t-n1", "_state": "failed", "run": 2}
        result = self._merge([own, {"source_guid": "r1", "_state": "processed"}])

        assert [row for row in result if not row.get("source_guid")] == [own]

    def test_a_run_with_inputs_recorded_keeps_only_what_it_wrote(self):
        produced = [{"source_guid": g, "_state": "processed"} for g in ("r1", "r2")]

        result = self._merge(produced, batch_inputs=("r1", "r2"))

        assert [row.get("source_guid") for row in result] == ["r1", "r2"]
