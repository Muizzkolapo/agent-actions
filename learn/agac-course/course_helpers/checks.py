"""Checks for exercises and for the notebook's own claims.

``check`` tests a value the notebook depends on and stops the notebook when it is wrong,
so the text never describes a result the code did not produce. ``check_answer`` grades
your answer to an exercise: it never stops the notebook, it says what is wrong.
"""

from __future__ import annotations

from typing import Any


def check(label: str, actual: Any, expected: Any) -> None:
    """Stop the notebook when *actual* is not *expected*; print one line when it is."""
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")
    print(f"✔ {label}: {actual!r}")


def check_answer(question: str, answer: Any, correct: Any, why: str = "") -> bool:
    """Grade *answer*. ``None`` means "not answered yet"; the notebook goes on either way."""
    if answer is None:
        print(f"… {question}: not answered yet. Set the answer in the cell above, or read the solution below.")
        return False
    if _norm(answer) == _norm(correct):
        print(f"✔ {question}: correct ({answer!r}).")
        return True
    print(f"✘ {question}: you answered {answer!r}; the answer is {correct!r}." + (f" {why}" if why else ""))
    return False


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.lower().split())
    if isinstance(value, (list, tuple, set)):
        return sorted(_norm(v) for v in value)
    return value
