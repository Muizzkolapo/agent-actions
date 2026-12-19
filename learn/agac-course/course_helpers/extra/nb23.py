"""Helpers of notebook 23: read the design skill, copy and edit the release_notes example, draw.

The skill tables are read from the installed agac package, so the counts in the notebook
are the counts of the skill that ships with v5.1.0.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import agent_actions
import yaml

from course_helpers.diagrams import Edge, Node, flow, timeline
from course_helpers.paths import COURSE
from course_helpers.shell import agac

SKILLS = Path(agent_actions.__file__).parent / "skills"
DESIGN = SKILLS / "agac-workflow-design" / "SKILL.md"
WORKED = SKILLS / "agac-workflow-design" / "references" / "worked-example.md"
EXAMPLE = COURSE.parent.parent / "examples" / "release_notes"
WORKFLOW = "agent_workflow/release_notes/agent_config/release_notes.yml"
TOOL = "tools/release_notes/publish.py"
NOTES = "release/RELEASE_NOTES.md"


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    rest = text[start + len(heading):]
    end = re.search(r"^## ", rest, flags=re.M)
    return rest[: end.start()] if end else rest


def _table(block: str) -> list[list[str]]:
    rows = [line.strip().strip("|").split(" | ") for line in block.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row] for row in rows[2:]]   # skip the header and the --- line


def method_steps() -> list[list[str]]:
    """The design method of the skill: [step, question, write down], one row per step."""
    return _table(_section(DESIGN.read_text(encoding="utf-8"), "## The design method"))


def anti_patterns() -> list[list[str]]:
    """The anti-patterns of the skill: [you see, why it is bad, do this instead]."""
    return _table(_section(DESIGN.read_text(encoding="utf-8"), "## Anti-patterns"))


def review_lines() -> list[str]:
    """The numbered lines of the skill's design review."""
    block = _section(DESIGN.read_text(encoding="utf-8"), "## Review a design")
    return [m.group(1) for m in re.finditer(r"^\d+\. (.+)$", block, flags=re.M)]


def worked_decisions() -> list[list[str]]:
    """The worked example's table: [step, decision, why]."""
    return _table(_section(WORKED.read_text(encoding="utf-8"), "## The decisions, step by step"))


def skill_lines(pattern: str) -> list[list[str]]:
    """[file, line number, text] for each line of the installed skills that matches *pattern*."""
    found = []
    for path in sorted(SKILLS.rglob("*.md")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(pattern, line):
                found.append([str(path.relative_to(SKILLS)), number, line.strip()[:110]])
    return found


def copy_example(root: Path) -> Path:
    """A fresh copy of examples/release_notes at *root* (never run the example in place)."""
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("__pycache__"))
    return root


def copy_project(src: Path, root: Path) -> Path:
    """A copy of one version of the project, without its run output, to grow the next version."""
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(src, root, ignore=shutil.ignore_patterns("__pycache__", "agent_io", "release", "artefact"))
    staging = src / "agent_workflow/release_notes/agent_io/staging"
    shutil.copytree(staging, root / "agent_workflow/release_notes/agent_io/staging")
    return root


def edit(project: Path, relative: str, old: str, new: str) -> None:
    """Replace the text *old* by *new* in one file of the project, and print the change."""
    path = project / relative
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise ValueError(f"{relative} must contain this text exactly once: {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")
    print(f"{relative}:")
    for line in old.splitlines():
        print("  -", line)
    for line in new.splitlines():
        print("  +", line)


def actions(project: Path, workflow: str = "release_notes") -> list[dict]:
    """The entries of the workflow's actions: list, as YAML gives them."""
    path = project / "agent_workflow" / workflow / "agent_config" / f"{workflow}.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["actions"]


def design_facts(project: Path, workflow: str = "release_notes") -> dict:
    """Counts read from the workflow file, for the review: kinds, guards, routes, source readers."""
    path = project / "agent_workflow" / workflow / "agent_config" / f"{workflow}.yml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = config["actions"]
    named = [a for a in entries if "name" in a]
    observes = {a["name"]: (a.get("context_scope") or {}).get("observe") or [] for a in named}
    return {
        "named actions": len(named),
        "LLM actions": [a["name"] for a in named if a.get("kind", "llm") == "llm"],
        "tool actions": [a["name"] for a in named if a.get("kind") == "tool"],
        "routers": [a["route"] for a in entries if "route" in a],
        "joins": [a["join"] for a in entries if "join" in a],
        "guards": [a["name"] for a in named if "guard" in a],
        "actions that observe source.*": [n for n, obs in observes.items()
                                          if any(str(f).startswith("source.") for f in obs)],
        "actions with expect:": [a["name"] for a in named if "expect" in a],
        "retry: set": "retry" in (config.get("defaults") or {}) or any("retry" in a for a in named),
    }


def graph_diagram():
    nodes = [
        Node("sum", "summarize_change\n(type, impact, summary)", "llm"),
        Node("route", "by_type\nrouter", "gate"),
        Node("feat", "write_feature_note", "llm"),
        Node("fix", "write_fix_note", "llm"),
        Node("join", "notes\njoin", "gate"),
        Node("check", "headlines_vary\ncheck tool", "check"),
        Node("sink", "publish\nsink", "tool"),
    ]
    edges = [Edge("sum", "route"), Edge("route", "feat", "feature"),
             Edge("route", "fix", "fix"), Edge("feat", "join"), Edge("fix", "join"),
             Edge("join", "check"), Edge("check", "sink")]
    return flow(nodes, edges, title="release_notes: the skill's worked example",
                note="Each pull request enters summarize_change. by_type filters 'internal'. publish writes RELEASE_NOTES.md.")


def versions_timeline(rows: list[list]):
    """*rows*: [version number, label] for each version of the case study."""
    events = [(float(v), label, "good" if v else "data") for v, label in rows]
    return timeline(events, title="The case study, one gap per version",
                    note="Each version fixes the gap that the version before it showed.")


def fingerprint(path: Path) -> str:
    """The first 12 characters of the MD5 hash of a file: equal files give equal fingerprints."""
    import hashlib

    return hashlib.md5(Path(path).read_bytes()).hexdigest()[:12]


def required_fields(project: Path, workflow: str = "release_notes") -> dict[str, str]:
    """{schema file: 'required of all'} for each schema of the workflow, read from the files."""
    out = {}
    for path in sorted((project / "schema" / workflow).glob("*.yml")):
        fields = yaml.safe_load(path.read_text(encoding="utf-8")).get("fields") or []
        out[path.name] = f"{sum(bool(f.get('required')) for f in fields)} of {len(fields)}"
    return out


def sandbox_check(project: Path, workflow: str, *extra: str, expect: int, rows: str = "all", limit: int = 16):
    """Run ``agac sandbox check`` and show the command, the scenario line and the verdict.

    The run's own log (the progress lines) is left out: the verdict table is what the
    check adds. *rows* is "all", "failed" (at most *limit* rows that do not hold, then the
    FAIL line) or "none" (only the PASS or FAIL line).
    """
    result = agac("sandbox", "check", "-w", workflow, *extra, cwd=project, expect=expect, show=False)
    print(f"$ {result.command}")
    lines = result.out.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("Sandbox check of")), None)
    if start is None:
        print(result.text)
    else:
        print("... (the run's progress lines are not shown)")
        for line in lines[:start]:
            if line.startswith("SANDBOX scenario"):
                print(line)
        table_rows = lines[start:]
        if rows == "none":
            table_rows = [r for r in table_rows if r.startswith(("PASS", "FAIL"))]
        elif rows == "failed":
            held = [r for r in table_rows if r.lstrip().startswith("✓")]
            bad = [r for r in table_rows if r.lstrip().startswith("✗")]
            verdict = [r for r in table_rows if r.startswith(("PASS", "FAIL"))]
            more = [f"  ... ({len(bad) - limit} more rows that do not hold)"] if len(bad) > limit else []
            table_rows = [table_rows[0], f"  ({len(held)} rows that hold are not shown)", *bad[:limit], *more, *verdict]
        print("\n".join(table_rows))
    print(f"[exit code {result.code}]")
    return result


def chaos_counts(project: Path) -> tuple[int, int]:
    """(failed records at summarize_change, feature notes written) of the last sandbox run."""
    from course_helpers import store

    done = store.dispositions(project, workflow="release_notes")
    return done["summarize_change"]["failed"], done["write_feature_note"]["success"]


def note_count(path: Path) -> int:
    """The number of notes (lines that start with '## ') in a published RELEASE_NOTES.md."""
    return sum(line.startswith("## ") for line in Path(path).read_text(encoding="utf-8").splitlines())
