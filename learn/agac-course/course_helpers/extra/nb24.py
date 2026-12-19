"""Helpers of notebook 24: copy the starter project, map its actions to the course, draw it.

The break-and-fix cells edit one line at a time with ``edit`` (from notebook 23's helpers)
and read the verdict of ``agac sandbox check`` with ``sandbox_check``.
"""

from __future__ import annotations

import shutil
import time
from collections import Counter
from pathlib import Path

import yaml

from course_helpers import store
from course_helpers.diagrams import Edge, Node, flow
from course_helpers.extra.nb23 import design_facts, edit, sandbox_check  # noqa: F401  (used by the notebook)

WORKFLOW = "agent_workflow/support_desk/agent_config/support_desk.yml"
BRANCH = "branches/reply_round.yml"
TOOLS = "tools/support_desk/support_tools.py"

# For each action of support_desk: the feature it shows, and the notebook that teaches it.
FEATURES = {
    "read_ticket": ("a record tool (`@udf_tool`), plain Python", "06"),
    "ticket_facts": ("guard `filter`; `expect:` repair; `llm_judge` warn; retrieve from `read_ticket`", "05, 07, 08, 17"),
    "check_facts": ("a tool checks the quote; seed data picks the desk", "04, 06"),
    "score": ("versions: `score_1` and `score_2` in parallel", "14"),
    "merge_scores": ("`version_consumption: merge`", "14"),
    "answer_card": ("retrieve from the knowledge base `help_center`; `expect:`", "07, 17"),
    "check_card": ("a tool: each fact must be in its article", "06"),
    "reply_round": ("`- loop:` of the branch file `reply_round.yml`", "15"),
    "draft_reply": ("LLM in the loop, `expect:` with repair", "07, 15"),
    "check_reply": ("a tool in the loop: numbers and length", "06, 15"),
    "by_desk": ("`- route:` with a `default:`", "05"),
    "billing_team": ("one branch of the router (tool)", "05, 06"),
    "engineering_team": ("one branch of the router (tool)", "05, 06"),
    "support_team": ("the default branch (tool)", "05, 06"),
    "assigned": ("`- join:` of the three desks", "05"),
    "decide": ("a tool sets the status from every check", "06"),
    "tag_reply": ("an LLM action with a `not_null` rule", "02, 07"),
    "golden_check": ("golden records that no prompt sees", "08"),
    "approve_reply": ("`kind: hitl`; a sandbox run approves each record", "19"),
}


def entries(project: Path) -> list[tuple[str, str, str]]:
    """(name, kind, intent) of each entry of the workflow file and of the loop's branch file."""
    rows = []
    for entry in yaml.safe_load((project / WORKFLOW).read_text(encoding="utf-8"))["actions"]:
        if "route" in entry:
            on = entry.get("on", entry.get(True))   # plain YAML 1.1 reads the key `on` as true
            rows.append((entry["route"], "router", f"by {on}"))
        elif "join" in entry:
            rows.append((entry["join"], "join", "of " + ", ".join(entry["of"])))
        elif "loop" in entry:
            rows.append((entry["loop"], "loop", f"until {entry['until']}, at most {entry['max_iterations']}"))
            for inner in yaml.safe_load((project / BRANCH).read_text(encoding="utf-8"))["actions"]:
                rows.append((inner["name"], inner.get("kind", "llm") + " (in the loop)", inner["intent"]))
        else:
            kind = entry.get("kind", "llm") + (" ×2 versions" if "versions" in entry else "")
            rows.append((entry["name"], kind, entry["intent"]))
    return rows


def action_table(project: Path) -> list[list[str]]:
    return [[name, kind, intent, *FEATURES[name]] for name, kind, intent in entries(project)]


def kinds(project: Path) -> Counter:
    """How many entries of each kind (llm, tool, hitl, router, join, loop) the design has."""
    return Counter(kind.split()[0] for _, kind, _ in entries(project))


def copy_clean(src: Path, dst: Path) -> Path:
    """A copy of the starter project without its run output, for one break."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "sandbox", "store", "artefact"))
    return dst


def timed_check(project: Path, *extra: str, expect: int, rows: str = "failed"):
    """``sandbox_check`` of support_desk, and the seconds it took."""
    start = time.perf_counter()
    result = sandbox_check(project, "support_desk", *extra, expect=expect, rows=rows)
    return result, time.perf_counter() - start


def held(result) -> tuple[int, int]:
    """(expectations that hold, expectations in all) from the verdict of a sandbox check."""
    rows = [line.strip() for line in result.out.splitlines() if line.strip().startswith(("✓", "✗"))]
    return sum(r.startswith("✓") for r in rows), len(rows)


def statuses(project: Path) -> Counter:
    """How many tickets `decide` gave each status, in the last sandbox run."""
    return Counter(r["content"]["decide"]["status"] for r in store.records(project, "decide", workflow="support_desk"))


def facts_diagram():
    nodes = [
        Node("read", "read_ticket\nmask, mark spam", "tool"),
        Node("facts", "ticket_facts\ncategory, ask, quote", "llm"),
        Node("cf", "check_facts\nquote in ticket?", "tool"),
        Node("score", "score_1, score_2\ntwo raters", "llm"),
        Node("merge", "merge_scores\nhigher urgency", "tool"),
        Node("card", "answer_card\ncopy from article", "llm"),
        Node("cc", "check_card\nfacts in article?", "tool"),
    ]
    edges = [Edge("read", "facts", "guard: not spam"), Edge("facts", "cf"), Edge("facts", "score"),
             Edge("score", "merge"), Edge("facts", "card"), Edge("card", "cc")]
    return flow(nodes, edges, title="support_desk, part 1: from a ticket to checked facts",
                note="Each blue box writes; the green box after it checks it against a source, or combines the two ratings.")


def decide_diagram():
    nodes = [
        Node("checks", "the checks of part 1", "data"),
        Node("loop", "reply_round loop\ndraft_reply, check_reply", "llm"),
        Node("route", "by_desk router,\n3 desks, join assigned", "gate"),
        Node("decide", "decide\nready_to_send or\nneeds_person", "tool"),
        Node("tag", "tag_reply", "llm"),
        Node("gold", "golden_check", "check"),
        Node("hitl", "approve_reply\na person", "hitl"),
    ]
    edges = [Edge("checks", "loop"), Edge("checks", "route"), Edge("loop", "decide"),
             Edge("route", "decide"), Edge("checks", "decide"), Edge("decide", "tag"),
             Edge("decide", "gold"), Edge("tag", "hitl"), Edge("gold", "hitl")]
    return flow(nodes, edges, title="support_desk, part 2: from checked facts to a person",
                note="A tool, not a model, sets the status. The golden records reach only golden_check.")


def row_value(result, label: str) -> str:
    """The value that a row of the check's verdict got, for example row_value(r, "decide success")."""
    import re

    for line in result.out.splitlines():
        text = line.strip()
        if text[:1] in "✓✗" and text[1:].strip().startswith(label + " "):
            rest = text[1:].strip()[len(label):].strip()
            got = re.search(r"got (\S+)$", rest)
            return got.group(1) if got else rest
    return "(no row)"


def before_after(results: list[tuple[str, object]], labels: list[str]) -> list[list]:
    """One row per (name, check result): the run's exit code, the check's, the rows that hold, and *labels*."""
    rows = []
    for name, result in results:
        ok, total = held(result)
        rows.append([name, row_value(result, "exit code"), result.code, f"{ok} of {total}",
                     *[row_value(result, label) for label in labels]])
    return rows
