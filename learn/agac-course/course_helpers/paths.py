"""Where the course lives, and which agac the notebooks call."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

COURSE = Path(__file__).resolve().parent.parent
DATA = COURSE / "course_data"
# Each notebook writes its projects under work/<notebook>/; nothing in the repo changes.
WORK = COURSE / "work"


def _agac_path() -> str:
    # The agac of the kernel's own environment, also when its bin folder is not on PATH.
    beside = Path(sys.executable).with_name("agac")
    if beside.exists():
        return str(beside)
    found = shutil.which("agac")
    if found is None:
        raise RuntimeError(
            "agac is not installed in this kernel's environment. "
            "Run: pip install -r requirements.txt (see README.md)."
        )
    return found


AGAC = _agac_path()
