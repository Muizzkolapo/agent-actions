"""Path safety utilities for output containment and filesystem name sanitization."""

from __future__ import annotations

from pathlib import Path


def assert_path_contained(child: Path, parent: Path) -> Path:
    """Resolve both paths and raise ValueError if child escapes parent.

    Resolves symlinks before comparison to prevent symlink traversal.

    Args:
        child: The path to validate.
        parent: The containment boundary.

    Returns:
        The resolved child path.

    Raises:
        ValueError: If the resolved child is not under the resolved parent.
    """
    resolved_child = child.resolve()
    resolved_parent = parent.resolve()
    if not resolved_child.is_relative_to(resolved_parent):
        raise ValueError(
            f"Path escapes containment: {resolved_child} is not under {resolved_parent}"
        )
    return resolved_child
