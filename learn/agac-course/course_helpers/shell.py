"""Run agac (or another command) and show the command, its output and its exit code."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from course_helpers.paths import AGAC

# A log line starts with a clock time ("12:11:11 | ..."); the time changes on every run.
_CLOCK = re.compile(r"^\d\d:\d\d:\d\d \| ", re.M)


@dataclass
class Result:
    """What one command did. ``text`` is stdout and stderr together, as a terminal shows."""

    command: str
    code: int
    out: str
    err: str

    @property
    def text(self) -> str:
        return (self.out + ("\n" if self.out and self.err else "") + self.err).strip()

    def lines(self, containing: str) -> list[str]:
        """The output lines that hold *containing*."""
        return [line for line in self.text.splitlines() if containing in line]

    def find(self, pattern: str) -> list[str]:
        """Every match of the regex *pattern* in the output, with wrapped lines joined again.

        agac wraps long messages to the terminal width, so one message can span two lines.
        """
        return re.findall(pattern, " ".join(self.text.split()))

    def _ipython_display_(self) -> None:
        # The output was printed when the command ran; a notebook shows nothing more.
        pass


def _environment(extra: dict[str, str] | None) -> dict[str, str]:
    env = dict(os.environ)
    # Plain output with no colour codes, the same width on every machine.
    env.update({"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "110", "PYTHONHASHSEED": "0"})
    env.update(extra or {})
    return env


def _quote(part: str) -> str:
    return part if re.fullmatch(r"[\w@%+=:,./*-]+", part) else "'" + part.replace("'", "'\\''") + "'"


def run(
    *command: str,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    expect: int | None = None,
    show: bool = True,
    tail: int | None = None,
    head: int | None = None,
    timeout: int = 600,
    label: str | None = None,
) -> Result:
    """Run *command* in *cwd* and print it as a terminal would.

    *expect* is the exit code the notebook's text depends on: another code stops the
    notebook with the full output, so a changed behavior cannot pass unseen.
    *head* or *tail* shows only the first or the last lines of a long output. *label* is
    the command as shown.
    """
    shown = label or " ".join(_quote(part) for part in command)
    completed = subprocess.run(
        list(command),
        cwd=str(cwd) if cwd else None,
        env=_environment(env),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    result = Result(shown, completed.returncode, completed.stdout, completed.stderr)
    if show:
        body = _CLOCK.sub("", result.text)
        lines = body.splitlines()
        if head is not None and len(lines) > head:
            body = "\n".join(lines[:head]) + f"\n... ({len(lines) - head} later lines not shown)"
        elif tail is not None and len(lines) > tail:
            body = f"... ({len(lines) - tail} earlier lines not shown)\n" + "\n".join(lines[-tail:])
        print(f"$ {shown}")
        if body:
            print(body)
        print(f"[exit code {result.code}]")
    if expect is not None and result.code != expect:
        raise AssertionError(
            f"`{shown}` ended with exit code {result.code}, but the notebook expects {expect}."
            f"\n--- output ---\n{result.text}"
        )
    return result


def agac(*args: str, cwd: Path | str | None = None, **kwargs) -> Result:
    """Run ``agac <args>`` in the project folder *cwd*. Same options as :func:`run`."""
    label = "agac " + " ".join(_quote(a) for a in args)
    return run(AGAC, *args, cwd=cwd, label=label, **kwargs)
