"""Tests for path safety utilities."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_actions.utils.path_safety import assert_path_contained


class TestAssertPathContained:
    """Tests for assert_path_contained."""

    def test_valid_child_path(self, tmp_path: Path) -> None:
        child = tmp_path / "subdir" / "file.json"
        child.parent.mkdir(parents=True, exist_ok=True)
        child.touch()
        result = assert_path_contained(child, tmp_path)
        assert result == child.resolve()

    def test_rejects_parent_traversal(self, tmp_path: Path) -> None:
        child = tmp_path / ".." / ".." / "etc" / "passwd"
        with pytest.raises(ValueError, match="Path escapes containment"):
            assert_path_contained(child, tmp_path)

    def test_rejects_dot_slash_traversal(self, tmp_path: Path) -> None:
        child = tmp_path / "foo" / "." / ".." / ".." / "bar"
        with pytest.raises(ValueError, match="Path escapes containment"):
            assert_path_contained(child, tmp_path)

    def test_accepts_nested_subdirectory(self, tmp_path: Path) -> None:
        child = tmp_path / "a" / "b" / "c" / "file.json"
        child.parent.mkdir(parents=True, exist_ok=True)
        child.touch()
        result = assert_path_contained(child, tmp_path)
        assert result.is_relative_to(tmp_path.resolve())

    def test_rejects_symlink_traversal(self, tmp_path: Path) -> None:
        """Symlink pointing outside parent must be rejected."""
        outside = tmp_path / "outside"
        outside.mkdir()
        secret = outside / "secret.txt"
        secret.touch()

        inside = tmp_path / "safe"
        inside.mkdir()
        link = inside / "escape"
        link.symlink_to(outside)

        child = link / "secret.txt"
        with pytest.raises(ValueError, match="Path escapes containment"):
            assert_path_contained(child, inside)

    def test_same_directory(self, tmp_path: Path) -> None:
        """Child equal to parent should be accepted."""
        result = assert_path_contained(tmp_path, tmp_path)
        assert result == tmp_path.resolve()
