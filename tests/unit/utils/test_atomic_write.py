"""Tests for atomic_json_write utility."""

import json
import os
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from agent_actions.utils.atomic_write import (
    atomic_file,
    atomic_json_write,
    atomic_text_write,
    remove_left_over_writes,
)


class TestAtomicJsonWrite:
    """Core behavior of atomic_json_write."""

    def test_writes_valid_json(self, tmp_path):
        """Happy path: data is written and readable."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"key": "value"}, ensure_ascii=False)

        assert target.exists()
        assert json.loads(target.read_text()) == {"key": "value"}

    def test_no_leftover_temp_file(self, tmp_path):
        """Temp file is removed after successful write."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"a": 1})
        assert list(tmp_path.glob("*.tmp")) == []

    def test_json_kwargs_forwarded(self, tmp_path):
        """indent and other json.dump kwargs are respected."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"a": 1}, indent=2, ensure_ascii=False)
        content = target.read_text()
        assert "  " in content  # indented

    def test_overwrite_replaces_content(self, tmp_path):
        """Second write replaces first."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"v": 1})
        atomic_json_write(target, {"v": 2})
        assert json.loads(target.read_text()) == {"v": 2}

    def test_first_write_creates_file(self, tmp_path):
        """Works when target doesn't exist yet (Path.replace handles this)."""
        target = tmp_path / "subdir" / "out.json"
        target.parent.mkdir(parents=True)
        atomic_json_write(target, {"new": True})
        assert json.loads(target.read_text()) == {"new": True}


class TestAtomicJsonWriteAtomicity:
    """Verify the temp-then-rename mechanism."""

    def test_temp_file_observed_before_rename(self, tmp_path):
        """Spy on Path.replace to confirm temp file has valid data before rename."""
        target = tmp_path / "out.json"
        captured = {}
        original_replace = Path.replace

        def spy(self_path, dest):
            captured["tmp_path"] = self_path
            captured["tmp_content"] = json.loads(self_path.read_text())
            return original_replace(self_path, dest)

        with patch.object(Path, "replace", spy):
            atomic_json_write(target, {"spied": True}, ensure_ascii=False)

        assert str(captured["tmp_path"]).endswith(".tmp")
        assert captured["tmp_content"] == {"spied": True}

    def test_original_survives_write_failure(self, tmp_path):
        """If json.dump fails, the original file is untouched."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"v": 1})
        original = target.read_text()

        with patch(
            "agent_actions.utils.atomic_write.json.dump",
            side_effect=OSError("disk full"),
        ):
            with pytest.raises(OSError):
                atomic_json_write(target, {"v": 2})

        assert target.read_text() == original

    def test_original_survives_rename_failure(self, tmp_path):
        """If rename fails after successful write, original is untouched."""
        target = tmp_path / "out.json"
        atomic_json_write(target, {"v": 1})
        original = target.read_text()

        with (
            patch.object(Path, "replace", side_effect=OSError("cross-device")),
            pytest.raises(OSError),
        ):
            atomic_json_write(target, {"v": 2})

        assert target.read_text() == original
        assert list(tmp_path.glob("*.tmp")) == []


class TestAtomicJsonWriteErrorHandling:
    """Error wrapping and cleanup."""

    def test_raises_oserror_on_failure(self, tmp_path):
        """Write failures are wrapped in OSError with path context."""
        target = tmp_path / "out.json"
        with patch(
            "agent_actions.utils.atomic_write.json.dump",
            side_effect=ValueError("bad"),
        ):
            with pytest.raises(OSError, match="Failed to write"):
                atomic_json_write(target, {})

    def test_exception_chain_preserved(self, tmp_path):
        """Original exception is chained via 'from'."""
        target = tmp_path / "out.json"
        with patch(
            "agent_actions.utils.atomic_write.json.dump",
            side_effect=ValueError("root cause"),
        ):
            with pytest.raises(OSError) as exc_info:
                atomic_json_write(target, {})
            assert isinstance(exc_info.value.__cause__, ValueError)
            assert "root cause" in str(exc_info.value.__cause__)

    def test_temp_file_cleaned_on_error(self, tmp_path):
        """No .tmp litter after failure."""
        target = tmp_path / "out.json"
        with patch(
            "agent_actions.utils.atomic_write.json.dump",
            side_effect=OSError("fail"),
        ):
            with pytest.raises(OSError):
                atomic_json_write(target, {})

        assert list(tmp_path.glob("*.tmp")) == []

    def test_fsync_disabled(self, tmp_path):
        """fsync=False skips the fsync call (for non-critical data)."""
        target = tmp_path / "out.json"
        with patch("agent_actions.utils.atomic_write.os.fsync") as mock_fsync:
            atomic_json_write(target, {"fast": True}, fsync=False)
        mock_fsync.assert_not_called()
        assert json.loads(target.read_text()) == {"fast": True}


class TestAtomicJsonWriteConcurrency:
    """Verify concurrent writes to the same file don't corrupt data."""

    def test_concurrent_writes_no_corruption(self, tmp_path):
        """N threads writing to the same file never produce corrupt JSON."""
        target = tmp_path / "shared.json"
        atomic_json_write(target, {"init": True})

        num_threads = 20
        errors: list[Exception] = []
        barrier = threading.Barrier(num_threads)

        def writer(i: int):
            try:
                barrier.wait(timeout=5)
                atomic_json_write(target, {"thread": i, "data": list(range(100))})
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert errors == [], f"Errors during concurrent writes: {errors}"
        # File must contain valid JSON from one of the writers
        result = json.loads(target.read_text())
        assert "thread" in result
        assert "data" in result

    def test_unique_temp_paths_per_call(self, tmp_path):
        """Each call to atomic_json_write uses a unique temp path."""
        target = tmp_path / "out.json"
        observed_temps: list[Path] = []
        original_replace = Path.replace

        def spy(self_path, dest):
            observed_temps.append(self_path)
            return original_replace(self_path, dest)

        with patch.object(Path, "replace", spy):
            for i in range(5):
                atomic_json_write(target, {"i": i})

        # All temp paths must be unique (mkstemp guarantees this)
        assert len(observed_temps) == 5
        assert len(set(observed_temps)) == 5


class TestAtomicFile:
    def test_a_write_that_ends_early_leaves_the_old_text_and_nothing_else(self, tmp_path):
        target = tmp_path / "prompts.md"
        target.write_text("old")
        with pytest.raises(KeyboardInterrupt), atomic_file(target) as file:
            file.write("half")
            raise KeyboardInterrupt
        assert (target.read_text(), os.listdir(tmp_path)) == ("old", ["prompts.md"])

    def test_the_permissions_and_a_link_are_kept(self, tmp_path):
        target, link = tmp_path / "real", tmp_path / "link"
        target.write_text("old")
        target.chmod(0o640)
        link.symlink_to(target)
        atomic_text_write(link, "new")
        assert link.is_symlink() and target.read_text() == "new"
        assert target.stat().st_mode & 0o777 == 0o640

    def test_a_pipe_is_written_and_not_replaced(self, tmp_path):
        pipe = tmp_path / "pipe"
        os.mkfifo(pipe)
        said: list[str] = []
        reader = threading.Thread(target=lambda: said.append(pipe.read_text()))
        reader.start()
        atomic_text_write(pipe, "text")
        reader.join(timeout=10)
        assert said == ["text"] and pipe.is_fifo()

    def test_what_a_dead_process_left_is_removed_and_a_write_in_progress_is_not(self, tmp_path):
        names = ("a_1234abcd.tmp", "a_5678abcd.tmp", "a.json", "notes.tmp")
        left, now, own, users = (tmp_path / name for name in names)
        for path in (left, now, own, users):
            path.write_text("{")
        folder = tmp_path / "a_folder12.tmp"
        folder.mkdir()
        for path in (left, own, users, folder):
            os.utime(path, (1700000000, 1700000000))
        remove_left_over_writes(own)
        kept = ["a.json", "a_5678abcd.tmp", "a_folder12.tmp", "notes.tmp"]
        assert sorted(os.listdir(tmp_path)) == kept


def test_a_file_that_another_process_reads_is_replaced_once_it_is_closed(tmp_path, monkeypatch):
    target, refused = tmp_path / "runs.json", [1, 2]
    replace = Path.replace

    def held_open(self, other):
        if refused:
            refused.pop()
            raise PermissionError("[WinError 5] Access is denied")
        return replace(self, other)

    monkeypatch.setattr(Path, "replace", held_open)
    atomic_text_write(target, "{}")
    assert (target.read_text(), list(tmp_path.iterdir())) == ("{}", [target])


@pytest.mark.parametrize("write", [atomic_text_write, atomic_json_write])
def test_a_file_that_a_reader_holds_open_is_written(tmp_path, write):
    """Windows refuses the replace until the reader closes the file."""
    target = tmp_path / "runs.json"
    target.write_text("1")
    reader = target.open()
    closing_later = threading.Timer(0.5, reader.close)
    closing_later.start()
    write(target, "2")
    closing_later.join()
    assert "2" in target.read_text()
