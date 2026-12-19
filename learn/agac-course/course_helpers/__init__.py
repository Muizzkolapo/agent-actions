"""Helpers for the agac course notebooks.

Each notebook starts with ``%run ../course_helpers/setup.py``, which puts the course on
the import path and brings these names into the notebook. The helpers run commands,
write files and draw pictures; they never hide the agac feature a notebook teaches.
"""

from course_helpers.checks import check, check_answer
from course_helpers.diagrams import Edge, Node, flow, timeline
from course_helpers.paths import AGAC, COURSE, DATA, WORK
from course_helpers.shell import Result, agac, run
from course_helpers.show import md, show_file, show_json, table, tree
from course_helpers import store
from course_helpers.stub_model import StubError, StubModel
from course_helpers.workspace import fresh_workspace, write_files, write_yaml

__all__ = [
    "AGAC",
    "COURSE",
    "DATA",
    "WORK",
    "Edge",
    "Node",
    "Result",
    "StubError",
    "StubModel",
    "agac",
    "check",
    "check_answer",
    "flow",
    "fresh_workspace",
    "md",
    "run",
    "show_file",
    "show_json",
    "store",
    "table",
    "timeline",
    "tree",
    "write_files",
    "write_yaml",
]
