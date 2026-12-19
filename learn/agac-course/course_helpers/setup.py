# Run by the first cell of every notebook: `%run ../course_helpers/setup.py`.
# It puts the course on the import path, fixes the random seeds, brings the helper
# names into the notebook, and checks that the right agac is installed.
import random as _random
import sys as _sys
from pathlib import Path as _Path

_course = _Path.cwd().resolve().parent
if str(_course) not in _sys.path:
    _sys.path.insert(0, str(_course))

_random.seed(7)

import matplotlib as _mpl  # noqa: E402

_mpl.rcParams.update({"figure.dpi": 110, "savefig.dpi": 110, "font.size": 10})

from course_helpers import *  # noqa: E402,F401,F403
from course_helpers import running_example  # noqa: E402,F401
from course_helpers.paths import AGAC as _AGAC  # noqa: E402
from course_helpers.shell import run as _run  # noqa: E402

_version = _run(_AGAC, "--version", show=False).text.strip()
if not _version.endswith("v5.1.0"):
    raise RuntimeError(f"This course is written for agac v5.1.0, but the kernel has: {_version}")
print(f"Course ready. {_version}. Projects are written under {WORK}.")  # noqa: F405
